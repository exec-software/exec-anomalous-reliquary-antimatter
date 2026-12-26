#!/usr/bin/env python3
"""Compare v55 Bot Chat history retention at the 5,000-message boundary."""

from argparse import ArgumentParser
from copy import deepcopy
from hashlib import sha256
from pathlib import Path
from tempfile import TemporaryDirectory
import json
import subprocess

ROOT = Path(__file__).resolve().parents[1]
MAXIMUM = 5000


def human_row(id, sequence, body="History"):
    return {"id": id, "channelId": "general", "sequence": sequence, "createdAt": 1700000000000,
            "body": body, "clientMessageId": id, "mentionThreadIds": [], "mentions": [],
            "sender": {"kind": "human", "name": "You"}, "requestHash": "0" * 64}


def agent_row(id, sequence, thread, run, body):
    payload = json.dumps(["general", body, None, []], separators=(",", ":")).encode()
    return human_row(id, sequence, body) | {
        "sender": {"kind": "agent", "threadId": thread, "runId": run, "title": "Agent", "workspace": None},
        "sourceWorkspace": None, "requestHash": sha256(payload).hexdigest(),
    }


def verify(interpreter, artifact, directory):
    pending = human_row("pending", 1)
    pending["mentions"] = [{"threadId": "recipient", "participantId": "enrolled", "status": "queued"}]
    pending["mentionThreadIds"] = ["recipient"]
    active = agent_row("active", 2, "running-thread", "current-run", "Synthetic original active post")
    active["clientMessageId"] = "active-occurrence"
    ended = agent_row("ended", 3, "running-thread", "previous-run", "Prior occurrence in the same conversation")
    unrelated = agent_row("unrelated", 4, "another-thread", "current-run", "Run ID without the matching thread")
    channel = {"id": "general", "name": "general", "description": "", "createdAt": 1, "revision": 1,
               "archived": False, "postingPaused": False}
    base = {"version": 1, "enabled": True, "generation": 1, "channels": [channel], "participants": [],
            "nextSequence": MAXIMUM + 1,
            "messages": [pending, active, ended, unrelated] + [human_row(f"old-{i}", i) for i in range(5, MAXIMUM + 1)]}

    def invoke(profile, mode, sender):
        reply = subprocess.run([interpreter, "--no-ai", "--memory-mode=safe", artifact, profile, mode, sender],
                               capture_output=True, text=True, timeout=30)
        assert reply.returncode == 0, (mode, sender, reply.stdout, reply.stderr[:700])
        return json.loads(reply.stdout)

    for name, mode, sender, expected in (("human-active", "active", "human", "ended"),
                                         ("external-active", "active", "outside", "unrelated"),
                                         ("external-idle", "idle", "outside", "active"),
                                         ("human-idle", "idle", "human", "active")):
        profile = directory / name
        profile.mkdir(mode=0o700)
        journal = profile / "bot-chat.json"
        fixture = deepcopy(base)
        if name == "external-active":
            fixture["messages"].pop(2)
            fixture["messages"].append(human_row("old-newest", MAXIMUM + 1))
            fixture["nextSequence"] += 1
        journal.write_text(json.dumps(fixture), encoding="utf-8")
        journal.chmod(0o600)
        invoke(profile, mode, sender)
        durable = json.loads(journal.read_bytes())
        ids = {message["id"] for message in durable["messages"]}
        assert len(ids) == MAXIMUM and "pending" in ids and expected not in ids
        assert ("active" in ids) == (mode == "active")
        assert "active-runs" not in durable and "activeRuns" not in durable
        if mode == "active":
            stored = journal.read_bytes()
            duplicate = invoke(profile, "active", "replay")
            assert duplicate["messageId"] == "active" and duplicate["sequence"] == 2
            assert journal.read_bytes() == stored


if __name__ == "__main__":
    parser = ArgumentParser(description=__doc__)
    for name in ("compiler", "interpreter", "stdlib", "web"):
        parser.add_argument(f"--{name}", required=True, type=lambda path: Path(path).resolve(strict=True))
    opts = parser.parse_args()
    for encoding in ([], ["--emit-binary-nil"]):
        with TemporaryDirectory(prefix="antimatter-bot-retention-") as folder:
            scratch = Path(folder)
            artifact = scratch / "retention.nil"
            subprocess.run([opts.compiler, "--quiet", "--no-bundle", *encoding, "-I", opts.stdlib,
                            "-I", opts.web / "src", "-I", ROOT / "backend", "-o", artifact,
                            ROOT / "tests" / "bot_chat_retention.matrix"], check=True, timeout=40)
            verify(opts.interpreter, artifact, scratch)
    print("Both NIL encodings preserved pending mentions and current agent replay at retention for human and Inbox posts.")
