#!/usr/bin/env python3
"""Promote an ordinary native renderer checkpoint amid real synthetic profile edits."""

from argparse import ArgumentParser
import json
from pathlib import Path
import subprocess
from tempfile import TemporaryDirectory

from agent_tasks import application
from chat_attachment_capacity import provider
from chat_imports import prepare
from desktop_window_actions import until
from historical_tool_text import ACTIVITY, ARGS, OWNER, RESULT, THREAD, bridge, fixture
from local_chat import MODEL, add_source
from movie_media import private_dir, put_private
from remote_desktop_view import chromium


SECOND = "other-workspace-read"
DRAFT = "Draft from a competing saved checkpoint."


def verify(package, room, browser):
    profile = private_dir(room / "profile")
    checkpoint = room / "archival"
    snapshot = profile / "conversations.json"

    def mark(step):
        return checkpoint.with_suffix(f".{step}")

    def saved_tool_records():
        state = json.loads(snapshot.read_bytes())
        thread = next(entry for entry in state["threads"] if entry["id"] == THREAD)
        return thread, thread["messages"][1]["meta"]["tools"]

    initial = fixture()
    primary = initial["threads"][0]["messages"][1]["meta"]["tools"][0]
    other = primary | {"activityId": SECOND, "callId": "second-call", "result": "Second saved workspace output. " * 2000}
    initial["threads"][0]["messages"][1]["meta"]["tools"] = [primary, other]
    with provider() as (endpoint, _), application(package, room / "renderer", profile) as (port, _), chromium(room, browser) as debug:
        bridge(port, "setup:complete")
        source = add_source(port, endpoint, MODEL)
        initial["threads"][0].update({"providerId": source["id"], "modelId": MODEL})
        bridge(port, "conversations:save", initial, path="/api/chat-payload")
        command = [package / "vendor/nodejs/bin/node", Path(__file__).with_name("historical_tool_text.mjs"),
                   debug, f"http://127.0.0.1:{port}/", OWNER, ARGS, RESULT[:40], checkpoint]
        with subprocess.Popen(command) as renderer:
            def wait_for_mark(step):
                def observe():
                    assert renderer.poll() in (None, 0), f"Renderer exited before {step}"
                    return mark(step).is_file()
                until(observe, f"the native archive fixture reached {step}", timeout=24)

            try:
                wait_for_mark("prepared")
                thread, tools = saved_tool_records()
                assert "historicalToolArchive" not in thread and tools[0]["result"] == RESULT
                assert json.loads(mark("prepared").read_text())[3] == ACTIVITY
                archive, = (profile / "tool-text-durable").glob("*/*.json")

                export = [{"uuid": "archive-import", "name": "Imported while archival was pending",
                           "chat_messages": [{"uuid": "hello", "sender": "human", "text": "Concurrent imported text"}]}]
                picked = prepare(port, "claude", [("saved.json", json.dumps(export))])
                options = {"batchId": picked["batchId"], "ids": [picked["candidates"][0]["id"]], "projectId": "inbox"}
                put_private(mark("import-options"), json.dumps(options).encode())

                wait_for_mark("stale")
                imported = mark("imported").read_text()
                thread, tools = saved_tool_records()
                assert "historicalToolArchive" not in thread and tools[0]["result"] == RESULT
                put_private(mark("resume"), b"")

                wait_for_mark("stale-checkpoint")
                thread, tools = saved_tool_records()
                revision = json.loads(snapshot.read_bytes())["revision"]
                assert "historicalToolArchive" not in thread and tools[0]["result"] == RESULT
                put_private(mark("resume-checkpoint"), b"")

                wait_for_mark("archived")
                thread, tools = saved_tool_records()
                assert thread["historicalToolArchive"]["digest"] == archive.stem
                assert "result" not in tools[0] and tools[1]["result"] == other["result"]
                visible = bridge(port, "conversations:load")
                original = next(entry for entry in visible["threads"] if entry["id"] == THREAD)
                added = next(entry for entry in visible["threads"] if entry["id"] == imported)
                assert original["messages"][1]["meta"]["tools"][0]["result"] == RESULT
                assert added["messages"][0]["content"] == "Concurrent imported text"
                assert visible["drafts"][THREAD]["text"] == DRAFT
                assert visible["revision"] == revision
                put_private(mark("delete"), b"")
                until(lambda: not archive.exists(), "ordinary desktop deletion removed the owned archive", timeout=16)
                assert renderer.wait(timeout=8) == 0
            finally:
                if renderer.poll() is None:
                    renderer.terminate()
                    renderer.wait(timeout=8)

    with application(package, room / "restart", profile) as (port, _):
        loaded = bridge(port, "conversations:load")
        assert THREAD not in loaded["drafts"]
        assert all(entry["id"] != THREAD for entry in loaded["threads"])
        added = next(entry for entry in loaded["threads"] if entry["id"] == imported)
        assert added["messages"][0]["content"] == "Concurrent imported text"
    print("The ELF stored the exact completed read, retained concurrent imports and drafts, and removed only the deleted conversation's archive.")


if __name__ == "__main__":
    parser = ArgumentParser(description=__doc__)
    parser.add_argument("--package", type=Path, required=True)
    parser.add_argument("--browser", required=True)
    args = parser.parse_args()
    with TemporaryDirectory(prefix="am-desktop-read-archive-") as temporary:
        verify(args.package.resolve(strict=True), Path(temporary), args.browser)
