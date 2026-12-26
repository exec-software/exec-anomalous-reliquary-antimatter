#!/usr/bin/env python3
"""Exercise human Bot Chat through a private packaged ELF profile."""

from argparse import ArgumentParser
from hashlib import sha256
from pathlib import Path
from tempfile import TemporaryDirectory
import json
import stat

from agent_tasks import application
from elf_package import bridge
from movie_media import private_dir, put_private
from movie_workbench import OWNER

OTHER_OWNER = "f" * 48
STAMP = 1700000000000


def project(port, operation, *arguments, status=200):
    return bridge(port, f"bot-chat:{operation}", OWNER, *arguments, status=status)


def channel(identity, *, archived=False):
    return {"id": identity, "name": identity, "description": "", "archived": archived, "postingPaused": False,
            "createdAt": STAMP, "revision": 1}


def blank_state(*channels):
    return {"version": 1, "enabled": False, "generation": 0, "nextSequence": 1, "channels": channels,
            "participants": [], "messages": []}


def hash_request(identity, body, reply=None):
    return sha256(json.dumps([identity, body, reply, []], ensure_ascii=False,
                             separators=(",", ":")).encode()).hexdigest()


def stored_message(identity, area, sequence, body, *, sender=None, **private):
    return {"id": identity, "channelId": area, "sequence": sequence, "createdAt": STAMP, "body": body,
            "sender": sender or {"kind": "human", "name": "You"}, "mentionThreadIds": [], "mentions": [],
            "clientMessageId": f"fixture-{identity}", "requestHash": hash_request(area, body), **private}


def verify_human(package, room):
    profile = private_dir(room / "profile")
    state = profile / "bot-chat.json"
    body = '  λ🧪日\n\tA\r"\\/  '
    post = {"body": body, "clientMessageId": "synthetic-occurrence"}
    with application(package, room / "initial", profile) as (port, _):
        bridge(port, "bot-chat:read", OTHER_OWNER, "forbidden", status=403)
        bridge(port, "bot-chat:post-human", OTHER_OWNER, "forbidden", post, status=403)
        bridge(port, "bot-chat:moderate", OTHER_OWNER, "forbidden", {"messageId": "forbidden"}, status=403)
        assert not state.exists()
        configured = project(port, "configure", {"enabled": True})
        general = configured["channels"][0]["id"]
        other = project(port, "create-channel", {"name": "other"})["channels"][1]["id"]
        assert project(port, "read", general, {})["messages"] == []
        for invalid in (post | {"body": ""}, post | {"body": "\u00a0\u3000"}, post | {"body": "🧪" * 2049},
                        post | {"clientMessageId": ""}, post | {"mentionThreadIds": ["public-participant"]},
                        post | {"sender": {"kind": "agent"}}, post | {"replyTo": None}):
            project(port, "post-human", general, invalid, status=422)
        assert project(port, "read", general, {})["messages"] == []

        posted = project(port, "post-human", general, post)["messages"][0]
        assert posted["body"] == body and posted["sender"] == {"kind": "human", "name": "You"}
        assert "clientMessageId" not in posted and "requestHash" not in posted
        assert stat.S_IMODE(state.stat().st_mode) == 0o600
        saved = json.loads(state.read_bytes())
        assert saved["nextSequence"] == 2 and saved["messages"][0]["requestHash"] == hash_request(general, body)
        assert project(port, "post-human", general, post | {"mentionThreadIds": []})["messages"] == [posted]
        project(port, "post-human", general, post | {"body": "Changed content"}, status=422)
        project(port, "post-human", other, post, status=422)
        project(port, "post-human", other, {"body": "Wrong channel", "clientMessageId": "wrong", "replyTo": posted["id"]}, status=422)

        reply = {"body": "Explicit reply", "clientMessageId": "reply-occurrence", "replyTo": posted["id"]}
        messages = project(port, "post-human", general, reply)["messages"]
        assert [message["sequence"] for message in messages] == [1, 2] and messages[1]["replyTo"] == posted["id"]
        assert project(port, "read", general, {"limit": 1})["nextBefore"] == 2
        older = project(port, "read", general, {"before": 2, "maxChars": 4})
        assert older["messages"][0]["body"] == "  λ" and older["messages"][0]["truncated"]
        assert older["truncated"] and older["nextBefore"] is None
        for options in ({"before": 0}, {"before": -1}, {"limit": 0}, {"maxChars": None}, {"limit": "1"}):
            project(port, "read", general, options, status=422)

        assert project(port, "update-channel", general, {"postingPaused": True})["channels"][0]["postingPaused"]
        project(port, "post-human", general, reply, status=422)
        assert project(port, "update-channel", general, {"archived": True})["channels"][0]["archived"]
        assert len(project(port, "read", general, {})["messages"]) == 2
        project(port, "configure", {"enabled": False})
        project(port, "moderate", other, {"messageId": posted["id"]}, status=422)
        removed = project(port, "moderate", general, {"messageId": posted["id"], "reason": "Reason\u202e"})["messages"][0]
        assert removed["body"] == "" and removed["moderationReason"] == "Reason"
        snapshot = state.read_bytes()
        disk_row = json.loads(snapshot)["messages"][0]
        assert disk_row["body"] == "" and disk_row["requestHash"] == hash_request(general, body)
        assert project(port, "moderate", general, {"messageId": posted["id"], "reason": "Different"})["messages"][0] == removed
        assert state.read_bytes() == snapshot

    with application(package, room / "restart", profile) as (port, _):
        assert project(port, "read", general, {})["messages"][0] == removed
        project(port, "configure", {"enabled": True})
        project(port, "update-channel", general, {"archived": False, "postingPaused": False})
        assert project(port, "post-human", general, post)["messages"][0] == removed
        assert project(port, "post-human", general, reply)["messages"][1]["id"] == messages[1]["id"]
        project(port, "post-human", general, reply | {"clientMessageId": "fresh-reply"}, status=422)


def verify_legacy(package, room):
    profile = private_dir(room / "legacy-profile")
    state = profile / "bot-chat.json"
    prior = stored_message("agent-message", "general", 1, "Synthetic legacy agent body",
                           sender={"kind": "agent", "title": "Legacy agent", "threadId": "thread-id",
                                   "runId": "run-id", "workspace": "Example", "unknown": "PRIVATE-SENDER"},
                           sourceWorkspace="/synthetic/private/Example", privatePayload="PRIVATE-PAYLOAD")
    prior["mentionThreadIds"] = ["thread-id"]
    prior["mentions"] = [{"threadId": "thread-id", "participantId": "participant-id", "status": "queued",
                          "leaseRunId": "PRIVATE-LEASE"}]
    outsider = stored_message("external-message", "general", 2, "Synthetic legacy outside body",
                              sender={"kind": "external", "name": "Outside fixture"})
    document = blank_state(channel("general", archived=True)) | {"nextSequence": 3, "messages": [outsider, prior]}
    raw = json.dumps(document).encode()
    put_private(state, raw)

    with application(package, room / "legacy", profile) as (port, _):
        visible = project(port, "read", "general", {"limit": 2})
        first, second = visible["messages"]
        assert first["sender"] == {"kind": "agent", "title": "Legacy agent", "threadId": "thread-id",
                                   "runId": "run-id", "workspace": "Example"}
        assert second["sender"] == {"kind": "external", "name": "Outside fixture"}
        assert first["mentionThreadIds"] == ["thread-id"]
        assert "PRIVATE" not in json.dumps(visible) and "synthetic/private" not in json.dumps(visible)
        assert not visible["nextBefore"] and state.read_bytes() == raw
        project(port, "moderate", "general", {"messageId": "agent-message"})
        revised = json.loads(state.read_bytes())["messages"][1]
        assert revised["id"] == "agent-message" and revised["body"] == ""
        assert revised["mentions"] == [{"threadId": "thread-id", "participantId": "participant-id", "status": "dismissed"}]


if __name__ == "__main__":
    options = ArgumentParser(description=__doc__)
    options.add_argument("--package", type=Path, required=True)
    package = options.parse_args().package.resolve(strict=True)
    with TemporaryDirectory(prefix="antimatter-human-bot-chat-") as temp:
        directory = Path(temp)
        verify_human(package, directory)
        verify_legacy(package, directory)
    print("Trusted human Bot Chat verified v55 history, durable posting and redaction, restart replay, and private scope.")
