#!/usr/bin/env python3
"""Exercise durable retirement of one completed workspace read's output."""

from argparse import ArgumentParser
from hashlib import sha256
import json
from pathlib import Path
import signal
import stat
from tempfile import TemporaryDirectory

from agent_tasks import application
from historical_tool_text import ACTIVITY, ARGS, MESSAGE, OWNER, PAGE, RESULT, THREAD, bridge, fixture, read_text
from movie_media import private_dir, put_private


def archive(port, action, *extra, revision=1, activity=ACTIVITY, code=200):
    return bridge(port, f"conversation:{action}-historical-tool-archive", OWNER, PAGE, THREAD,
                  revision, MESSAGE, activity, *extra, code=code)


def canonical(path):
    thread, = json.loads(path.read_bytes())["threads"]
    tool = thread["messages"][1]["meta"]["tools"][0]
    return thread, tool


def verify(package, root):
    profile = private_dir(root / "profile")
    snapshot = profile / "conversations.json"
    sidecars = profile / "tool-text-durable"
    with application(package, root / "prepare", profile) as (port, host):
        old = bridge(port, "conversations:save", fixture(), path="/api/chat-payload")
        original = snapshot.read_bytes()
        assert bridge(port, "chat:renderer-ready", OWNER, PAGE)
        archive(port, "commit", "0" * 64, code=422)
        archive(port, "prepare", activity="pending-activity", code=422)
        receipt = archive(port, "prepare")
        assert len(receipt) == 64
        file, = sidecars.glob("*/*.json")
        original_sidecar = file.read_bytes()
        assert file.stem == sha256(original_sidecar).hexdigest()
        assert json.loads(original_sidecar) == {
            "threadId": THREAD, "messageId": MESSAGE, "activityId": ACTIVITY, "args": ARGS, "result": RESULT,
        }
        assert stat.S_IMODE(file.stat().st_mode) == 0o600
        assert stat.S_IMODE(file.parent.stat().st_mode) == stat.S_IMODE(sidecars.stat().st_mode) == 0o700
        assert snapshot.read_bytes() == original
        assert canonical(snapshot)[1]["result"] == RESULT

        abandoned = json.dumps(json.loads(original_sidecar) | {"result": "Abandoned preparation"}, ensure_ascii=False).encode()
        orphan = file.with_name(sha256(abandoned).hexdigest() + ".json")
        put_private(orphan, abandoned)
        unrelated = json.dumps(json.loads(original_sidecar) | {"threadId": "different-conversation"}, ensure_ascii=False).encode()
        foreign = file.with_name(sha256(unrelated).hexdigest() + ".json")
        put_private(foreign, unrelated)
        put_private(file, b'{"result":"Foreign replacement"}')
        archive(port, "commit", receipt, code=422)
        assert snapshot.read_bytes() == original
        put_private(file, original_sidecar)

        replacement = profile / "same-bytes"
        put_private(replacement, original)
        replacement.replace(snapshot)
        archive(port, "commit", receipt, code=422)
        refreshed = archive(port, "prepare")
        assert refreshed != receipt
        before_interrupt = file.stat().st_ino
        host.kill()
        assert host.wait(timeout=5) == -signal.SIGKILL

    with application(package, root / "recover", profile) as (port, _):
        assert bridge(port, "chat:renderer-ready", OWNER, PAGE)
        assert snapshot.read_bytes() == original
        assert bridge(port, "conversations:load") == old
        assert archive(port, "prepare") == refreshed
        assert file.stat().st_ino == before_interrupt
        assert archive(port, "commit", refreshed) is True
        assert not orphan.exists() and foreign.read_bytes() == unrelated and file.read_bytes() == original_sidecar
        thread, tool = canonical(snapshot)
        assert "result" not in tool and tool["args"] == ARGS
        assert len(original) - snapshot.stat().st_size > len(RESULT.encode()) - 1024
        assert thread["historicalToolArchive"]["digest"] == file.stem and thread["revision"] == 1
        assert read_text(port) == {"args": ARGS, "result": RESULT}
        visible = bridge(port, "conversations:load")
        assert visible == old
        assert archive(port, "commit", refreshed) is True

        visible["threads"][0]["title"] = "Rename from the old inline renderer"
        changed = bridge(port, "conversations:save", visible, path="/api/chat-payload")
        assert changed["threads"][0]["revision"] == 2
        assert "result" not in canonical(snapshot)[1]
        assert canonical(snapshot)[0]["historicalToolArchive"]["digest"] == file.stem
        read_text(port, code=422)
        assert read_text(port, 2) == {"args": ARGS, "result": RESULT}

        changed["threads"].append({"id": "foreign", "title": "Untrusted", "createdAt": 1, "messages": [],
                                   "historicalToolArchive": canonical(snapshot)[0]["historicalToolArchive"]})
        bridge(port, "conversations:save", changed, path="/api/chat-payload")
        persisted = json.loads(snapshot.read_bytes())["threads"]
        assert "historicalToolArchive" not in persisted[1]
        assert set(sidecars.glob("*/*.json")) == {file, foreign}

    with application(package, root / "reopen", profile) as (port, _):
        assert bridge(port, "chat:renderer-ready", OWNER, PAGE)
        assert read_text(port, 2) == {"args": ARGS, "result": RESULT}
        put_private(file, b'{"args":"FORGED","result":"FOREIGN TOOL TEXT"}')
        assert "FOREIGN TOOL TEXT" not in json.dumps(read_text(port, 2))
        assert "FOREIGN TOOL TEXT" not in json.dumps(bridge(port, "conversations:load"))
        put_private(file, original_sidecar)
        assert read_text(port, 2)["result"] == RESULT
        visible = bridge(port, "conversations:load")
        visible["threads"] = [entry for entry in visible["threads"] if entry["id"] != THREAD]
        bridge(port, "conversations:save", visible)
        assert not file.exists() and foreign.read_bytes() == unrelated
    print("The ELF archive preserved output across an interrupted publication, rejected changed generations, and reopened exact durable tool history.")


if __name__ == "__main__":
    parser = ArgumentParser(description=__doc__)
    parser.add_argument("--package", type=Path, required=True)
    args = parser.parse_args()
    with TemporaryDirectory(prefix="am-durable-tool-text-") as directory:
        verify(args.package.resolve(strict=True), Path(directory))
