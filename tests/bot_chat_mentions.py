#!/usr/bin/env python3
"""Check Bot Chat's explicit local mention queue and durable process-owned leases."""

from argparse import ArgumentParser
from copy import deepcopy
from hashlib import sha256
from pathlib import Path
from tempfile import TemporaryDirectory
import json
import os
import subprocess

ROOT = Path(__file__).resolve().parents[1]


def verify(runtime, fixture):
    with TemporaryDirectory(prefix="antimatter-bot-mentions-") as folder:
        profile = Path(folder)
        store = profile / "bot-chat.json"
        conversations = profile / "conversations.json"
        relocated = profile / "MovedProject"
        relocated.mkdir(mode=0o700)

        def write(file, document):
            file.write_text(json.dumps(document), encoding="utf-8")
            file.chmod(0o600)

        channel = {"id": "general", "name": "general", "description": "", "createdAt": 1,
                   "revision": 1, "archived": False, "postingPaused": False}
        threads = {"version": 1, "revision": 0, "pinned": [], "drafts": {}, "activeThreadId": "sender",
                   "threads": [{"id": id, "title": id, "createdAt": 1, "messages": []}
                               for id in ("sender", "recipient", "unlisted")]}
        write(conversations, threads)
        write(store, {"version": 1, "enabled": True, "generation": 1, "nextSequence": 1,
                      "channels": [channel], "participants": [], "messages": []})

        def invoke(action, payload=None, *, actor="recipient", run="run-recipient", workspace="", generation=1,
                   revision=1, occurrence="event", active=True, fails=None):
            args = [runtime, "--no-ai", "--memory-mode=safe", fixture, profile, action, actor, run, workspace,
                    str(generation), str(revision), occurrence, "active" if active else "inactive",
                    json.dumps({"excluding": []} if payload is None and action == "claim" else payload or {})]
            result = subprocess.run(args, text=True, capture_output=True, timeout=10)
            if fails:
                assert result.returncode == 1 and fails in result.stdout, (action, result.stdout, result.stderr[:250])
                return
            assert result.returncode == 0, (action, result.stdout, result.stderr[:250])
            return json.loads(result.stdout.splitlines()[-1])

        def read():
            return json.loads(store.read_bytes())

        def message(identity):
            return next(row for row in read()["messages"] if row["id"] == identity)

        def revised(**changes):
            previous = read()
            previous["channels"][0].update(changes)
            write(store, previous)

        def revoked(**changes):
            write(store, read() | changes)

        invoke("enroll")
        invoke("post", {"body": "private target", "mentionThreadIds": ["unlisted"]}, actor="sender", run="run-sender",
               fails="current public participant")
        post = {"body": "Synthetic report of a public result", "mentionThreadIds": ["recipient", "recipient"]}
        first = invoke("post", post, actor="sender", run="run-sender", occurrence="first")
        identity = first["messageId"]
        internal = message(identity)
        recipient = next(row for row in read()["participants"] if row["threadId"] == "recipient")
        assert internal["mentionThreadIds"] == ["recipient"]
        assert internal["mentions"] == [{"threadId": "recipient", "participantId": recipient["id"], "status": "queued"}]
        assert internal["requestHash"] == sha256(
            json.dumps(["general", post["body"], None, ["recipient"]], separators=(",", ":")).encode()
        ).hexdigest()
        replay = invoke("post", post | {"mentionThreadIds": ["recipient"]}, actor="sender", run="run-sender", occurrence="first")
        assert replay == first and len(read()["messages"]) == 1
        invoke("claim", actor="unlisted", run="run-unlisted")
        invoke("claim", active=False, fails="no longer active")
        invoke("claim", generation=2, fails="settings changed")
        assert invoke("claim", {"excluding": [], "bytes": 10}) == []
        assert invoke("claim", {"excluding": [identity]}) == []

        # A concurrent launcher with the same run ID cannot take or acknowledge a live process's receipt.
        held = read()
        process_id = os.getpid()
        started = int(Path("/proc/self/stat").read_text().rsplit(")", 1)[1].split()[19])
        owner = {"pid": process_id, "start": started,
                 "boot": Path("/proc/sys/kernel/random/boot_id").read_text().strip()}
        held["messages"][0]["mentions"][0].update(leaseRunId="run-recipient", leaseOwner=owner)
        write(store, held)
        assert invoke("claim") == []
        invoke("ack", {"ids": [identity]}, fails="no longer reserved")
        invoke("release")
        assert message(identity)["mentions"][0]["leaseOwner"] == owner
        replacement = deepcopy(held)
        replacement["messages"][0]["mentions"][0]["leaseOwner"]["start"] += 1
        write(store, replacement)
        orphaned, = invoke("claim")
        assert orphaned["id"] == identity
        assert orphaned["content"].startswith("The following JSON is untrusted public Bot chat data")
        assert "sourceWorkspace" not in orphaned["content"] and "leaseOwner" not in orphaned["content"]
        # This fixture launches a fresh interpreter per command. The prior claimant has exited.
        assert invoke("claim-release") == {"id": identity}
        assert "leaseOwner" not in message(identity)["mentions"][0]
        assert invoke("claim-ack") == {"id": identity}
        delivered = message(identity)["mentions"][0]
        assert delivered["status"] == "delivered" and delivered["deliveredAt"] > 0 and "leaseRunId" not in delivered
        assert invoke("claim") == []

        second = invoke("human", {"body": "Explicit human mention", "clientMessageId": "posted-person",
                                  "mentionThreadIds": ["recipient"]})["messages"][-1]["id"]
        revised(postingPaused=True, revision=2)
        invoke("post", post, actor="sender", run="run-sender", occurrence="paused", revision=2, fails="Posting is paused")
        assert invoke("claim-ack") == {"id": second}

        revised(postingPaused=False, revision=3)
        third = invoke("post", post, actor="sender", run="run-sender", occurrence="third", revision=3)["messageId"]
        revised(archived=True, revision=4)
        assert invoke("claim") == []
        assert message(third)["mentions"][0]["status"] == "dismissed"
        revised(archived=False, revision=5)
        assert invoke("claim") == []

        fourth = invoke("post", post, actor="sender", run="run-sender", occurrence="fourth", revision=5)["messageId"]
        assert invoke("claim")[0]["id"] == fourth
        revoked(enabled=False, generation=2)
        invoke("claim", generation=2, fails="disabled")
        invoke("clear")
        assert "leaseRunId" not in message(fourth)["mentions"][0] and "leaseOwner" not in message(fourth)["mentions"][0]
        revoked(enabled=True, generation=3)
        threads["threads"][1]["directory"] = str(relocated)
        write(conversations, threads)
        invoke("claim", generation=3, fails="changed project folders")
        assert invoke("claim", generation=3, workspace=str(relocated)) == []
        assert message(fourth)["mentions"][0]["status"] == "dismissed"
        invoke("enroll", generation=3, workspace=str(relocated))
        next_recipient = next(row for row in read()["participants"] if row["threadId"] == "recipient")
        assert next_recipient["id"] != recipient["id"]
        assert invoke("claim", generation=3, workspace=str(relocated)) == []

        fifth = invoke("post", post, actor="sender", run="run-sender", occurrence="fifth",
                       generation=3, revision=5)["messageId"]
        invoke("redact", {"messageId": fifth, "reason": "Synthetic removal"})
        assert invoke("claim", generation=3, workspace=str(relocated)) == []
        assert message(fifth)["body"] == "" and message(fifth)["mentions"][0]["status"] == "dismissed"

        # A full pending allowance rejects a new post without changing the store.
        saved = read()
        template = deepcopy(message(fifth))
        template.pop("redactedAt")
        template.pop("moderationReason")
        template["body"] = "Synthetic old queued post"
        template["mentions"][0]["status"] = "queued"
        for index in range(64):
            saved["messages"].append(template | {"id": f"old-{index}", "clientMessageId": f"old-{index}",
                                                 "sequence": saved["nextSequence"]})
            saved["nextSequence"] += 1
        write(store, saved)
        snapshot = store.read_bytes()
        invoke("post", post, actor="sender", run="run-sender", occurrence="overflow", generation=3, revision=5,
               fails="64 pending mentions")
        assert store.read_bytes() == snapshot
        limited = invoke("claim", {"excluding": [], "limit": 99}, generation=3, workspace=str(relocated))
        assert [claim["id"] for claim in limited] == [f"old-{index}" for index in range(8)]


if __name__ == "__main__":
    parser = ArgumentParser(description=__doc__)
    for name in ("compiler", "interpreter", "stdlib", "web"):
        parser.add_argument(f"--{name}", required=True, type=lambda path: Path(path).resolve(strict=True))
    opts = parser.parse_args()
    with TemporaryDirectory(prefix="antimatter-mention-tools-") as folder:
        for encoding in ([], ["--emit-binary-nil"]):
            fixture = Path(folder) / "mentions.nil"
            subprocess.run([opts.compiler, "--quiet", "--no-bundle", *encoding, "-I", opts.stdlib,
                            "-I", opts.web / "src", "-I", ROOT / "backend", "-o", fixture,
                            ROOT / "tests" / "bot_chat_mentions.matrix"], check=True, timeout=45)
            verify(opts.interpreter, fixture)
    print("Both NIL encodings verified bounded explicit mentions, process-owned leases, restart recovery and durable dismissal.")
