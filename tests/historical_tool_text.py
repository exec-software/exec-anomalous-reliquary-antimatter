#!/usr/bin/env python3
"""Exercise private historical tool details without replacing existing history."""

from argparse import ArgumentParser
from hashlib import sha256
import json
from pathlib import Path
import stat
import subprocess
from tempfile import TemporaryDirectory

from agent_tasks import application
from chat_attachment_capacity import bridge
from movie_media import private_dir, put_private
from movie_workbench import OWNER
from remote_desktop_view import chromium


THREAD = "synthetic-tool-thread"
MESSAGE = "completed-message"
ACTIVITY = "workspace-read-activity"
PAGE = "tool-history-page"
ARGS = '{"path":"héllo-🧪.txt"}'
RESULT = "Saved Unicode result 🧪\n" + ("long β🧪 archive " * 29000)


def fixture():
    primary_tool = {"activityId": ACTIVITY, "callId": "call", "requestId": MESSAGE,
                    "serverId": "antimatter.workspace", "serverName": "Workspace", "toolName": "read_file",
                    "tier": "read", "status": "done", "args": ARGS, "result": RESULT, "contentOffset": 0}
    private_tool = primary_tool | {"activityId": "pending-activity", "status": "running", "result": "Never expose this"}
    duplicate = primary_tool | {"activityId": "duplicate"}
    rows = [
        {"id": "user", "role": "user", "content": "Read the synthetic saved report."},
        {"id": MESSAGE, "role": "assistant", "content": "The archived tool ran and finished.",
         "meta": {"createdAt": 1, "finishedAt": 10, "tools": [primary_tool, private_tool, duplicate, duplicate]}},
    ]
    return {"version": 1, "revision": 0, "activeThreadId": THREAD, "pinned": [], "drafts": {},
            "threads": [{"id": THREAD, "title": "Historical tool test", "createdAt": 1, "messages": rows}]}


def read_text(port, revision=1, activity=ACTIVITY, *, thread=THREAD, message=MESSAGE, owner=OWNER, page=PAGE, code=200):
    return bridge(port, "conversation:historical-tool-text", owner, page, thread, revision, message, activity, code=code)


def verify(package, room):
    profile = private_dir(room / "profile")
    launch = room / "first"
    saved_file = profile / "conversations.json"
    name = "tool-text-" + sha256(THREAD.encode()).hexdigest() + ".json"
    cache = launch / "exchange" / name
    outside = room / "outside"
    put_private(outside, b"FOREIGN PRIVATE DATA")
    with application(package, launch, profile) as (port, _):
        initial = bridge(port, "conversations:save", fixture(), path="/api/chat-payload")
        assert initial["threads"][0]["revision"] == 1
        original = saved_file.read_bytes()
        read_text(port, code=403)
        assert bridge(port, "chat:renderer-ready", OWNER, PAGE)
        read_text(port, owner="a" * 48, code=403)
        read_text(port, page="foreign-page", code=403)
        read_text(port, activity="pending-activity", code=422)
        read_text(port, activity="duplicate", code=422)
        read_text(port, thread="different", code=422)
        read_text(port, message="user", code=422)
        assert bridge(port, "conversations:load") == initial and not cache.exists()

        details = {"args": ARGS, "result": RESULT}
        assert read_text(port) == details
        stored = json.loads(cache.read_bytes())
        assert stored["details"] == details
        assert "pending-activity" not in cache.read_text()
        first = cache.stat()
        assert stat.S_IMODE(first.st_mode) == 0o600
        assert read_text(port) == details
        assert (cache.stat().st_ino, cache.stat().st_mtime_ns) == (first.st_ino, first.st_mtime_ns)

        put_private(cache, b'{"scope":"forged","details":{"args":"FOREIGN"}}')
        assert read_text(port) == details and json.loads(cache.read_bytes())["details"] == details
        cache.unlink()
        cache.symlink_to(outside)
        assert read_text(port) == details and outside.read_bytes() == b"FOREIGN PRIVATE DATA"
        assert cache.is_symlink() and saved_file.read_bytes() == original
        cache.unlink()

        tool = initial["threads"][0]["messages"][1]["meta"]["tools"][0]
        tool["result"] += "Revised 🧪"
        updated = bridge(port, "conversations:save", initial, path="/api/chat-payload")
        revision = updated["threads"][0]["revision"]
        assert revision == 2
        read_text(port, code=422)
        assert read_text(port, revision)["result"] == RESULT + "Revised 🧪"
        assert bridge(port, "chat:renderer-ready", OWNER, "reloaded-tool-history")
        read_text(port, revision, code=403)
        assert read_text(port, revision, page="reloaded-tool-history")["args"] == ARGS

    with application(package, room / "restart", profile) as (port, _):
        assert bridge(port, "chat:renderer-ready", OWNER, PAGE)
        assert bridge(port, "conversations:load") == updated
        assert read_text(port, revision)["result"] == RESULT + "Revised 🧪"
    print("Private historical tool text preserved exact Unicode, revision ownership, and inline history across restart.")


def verify_renderer(package, room, browser):
    profile = private_dir(room / "renderer-profile")
    launch = room / "renderer"
    with application(package, launch, profile) as (port, _), chromium(room, browser) as debug:
        bridge(port, "setup:complete")
        initial = fixture()
        metadata = initial["threads"][0]["messages"][1]["meta"]
        primary = metadata["tools"][0]
        primary["result"] = primary["result"][:4000]
        metadata["tools"] = [primary]
        metadata["voiceGuidance"] = []
        bridge(port, "conversations:save", initial)
        subprocess.run([package / "vendor/nodejs/bin/node", Path(__file__).with_suffix(".mjs"),
                        debug, f"http://127.0.0.1:{port}/", OWNER, ARGS, RESULT[:40]], check=True, timeout=75)
        assert len(list((launch / "exchange").glob("tool-text-*.json"))) == 1


if __name__ == "__main__":
    parser = ArgumentParser(description=__doc__)
    parser.add_argument("--package", type=Path, required=True)
    parser.add_argument("--browser", help="Also drive the production renderer in this Chromium binary.")
    args = parser.parse_args()
    with TemporaryDirectory(prefix="am-historical-tool-text-") as temporary:
        root = Path(temporary)
        package = args.package.resolve(strict=True)
        verify(package, root)
        if args.browser:
            verify_renderer(package, root, args.browser)
