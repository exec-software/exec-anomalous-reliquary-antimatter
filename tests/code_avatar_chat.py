#!/usr/bin/env python3
"""Verify the native Code assistant uses an independent turn and confirmed editor scope."""

from argparse import ArgumentParser
from pathlib import Path
from tempfile import TemporaryDirectory

from agent_tasks import application
from assistant_setup import DEFAULT_IDENTITY
from elf_package import bridge
from image_preview import choose
from local_chat import MODEL, add_source, start_payload
from memory_tools import Turn, call, names, provider, tool_results
from movie_workbench import OWNER
from workspace_bridge import create_threads


def verify(package, room):
    profile = room / "profile"
    profile.mkdir(mode=0o700)
    workspace = room / "workspace"
    workspace.mkdir()
    (workspace / "fixture.txt").write_text("Private editor fixture text.", encoding="utf-8")
    server = room / "server"
    scenarios = {
        "read-the-fixture": [[call("read", "read_file", path="fixture.txt"),
                              call("read-write-denied", "write_file", path="denied.txt", content="Do not write.")]],
        "write-the-fixture": [[call("write", "write_file", path="new.txt", content="Approved from Code.")]],
        "waiting-on-approval": [[call("retired", "write_file", path="retired.txt", content="This stays unwritten.")]],
    }
    thread = "code-avatar-private"
    page = "code-avatar-page"

    with provider(scenarios) as (url, received), application(package, server, profile) as (port, _):
        model = add_source(port, url, MODEL)
        create_threads(port, "editor-chat")
        choose(port, server / "exchange", "editor-chat", workspace)
        opened = bridge(port, "env:open", None, "editor-chat")
        editor_args = [str(workspace), opened["identity"], "editor-chat"]
        assert bridge(port, "chat:renderer-ready", OWNER, page)
        visible = bridge(port, "conversations:load")

        rejected = start_payload(model, "avatar-rejected", "read-the-fixture") | {"threadId": thread}
        bridge(port, "chat:stream-avatar", rejected, status=403)
        bridge(port, "chat:stream-avatar", rejected, OWNER, "other-page", *editor_args, status=403)
        bridge(port, "chat:stream-avatar", rejected, OWNER, page, str(workspace), "foreign-identity", "editor-chat", status=422)
        bridge(port, "chat:stream-avatar", rejected | {"threadId": "editor-chat"}, OWNER, page, *editor_args, status=422)
        assert not received

        def avatar_bridge(target, channel, *args):
            if channel == "chat:stream":
                [payload, *rest] = args
                assert not rest
                request = payload | {"responseMessageId": payload["requestId"] + "-answer"}
                request["messages"] = [{"id": "editor-style", "role": "system", "content": "Be brief beside code."},
                                       *request["messages"]]
                return bridge(target, "chat:stream-avatar", request, OWNER, page, *editor_args)
            return bridge(target, channel, *args)

        read = Turn(port, model, "read-the-fixture", thread=thread, mode="read", invoke_bridge=avatar_bridge)
        read.finish()
        assert "read_file" in names(received["read-the-fixture"][0])
        for request in received["read-the-fixture"]:
            system, = [item["content"] for item in request["messages"] if item["role"] == "system"]
            assert system.startswith(DEFAULT_IDENTITY + "\n\nBe brief beside code.")
            assert system.count(DEFAULT_IDENTITY) == 1
        assert any("Private editor fixture text." in result["content"]
                   for result in tool_results(received["read-the-fixture"][-1]))
        assert any(activity["toolName"] == "write_file" and activity["status"] == "denied" for activity in read.activities())
        assert not (workspace / "denied.txt").exists()
        assert next(event["content"] for event in read.events if event["kind"] == "content") == "Fixture finished."

        write = Turn(port, model, "write-the-fixture", thread=thread, invoke_bridge=avatar_bridge)
        approval = write.approval("write_file")
        path = workspace / "new.txt"
        assert not path.exists()
        assert write.invoke("tools:approve", approval["approvalId"], True, OWNER, "other-page") is False
        assert write.invoke("tools:approve", approval["approvalId"], True, OWNER, page)
        write.finish()
        assert path.read_bytes() == b"Approved from Code."

        stopped = Turn(port, model, "waiting-on-approval", thread=thread, invoke_bridge=avatar_bridge)
        stopped.approval("write_file")
        assert bridge(port, "chat:renderer-close", OWNER, page)
        stopped.finish("cancelled")
        assert not (workspace / "retired.txt").exists()
        assert bridge(port, "conversations:load") == visible


if __name__ == "__main__":
    parser = ArgumentParser(description=__doc__)
    parser.add_argument("--package", type=Path, required=True)
    args = parser.parse_args()
    with TemporaryDirectory(prefix="am-code-avatar-") as temporary:
        verify(args.package.resolve(), Path(temporary))
    print("Verified private Code Avatar streaming, confirmed reads, approval, and page revocation.")
