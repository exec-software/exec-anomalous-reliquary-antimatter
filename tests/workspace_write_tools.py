#!/usr/bin/env python3
"""Verify the packaged native Chat write_file tool with a private provider."""

from argparse import ArgumentParser
from pathlib import Path
import stat
from tempfile import TemporaryDirectory

from agent_tasks import application
from elf_package import bridge
from image_preview import choose
from local_chat import MODEL, add_source
from memory_tools import Turn, call, names, provider, tool_results
from movie_workbench import OWNER
from workspace_bridge import create_threads
from workspace_edit_tools import PLACEHOLDER, SOURCE


WRITE = "write_file"


def verify(bundle, room):
    workspace = room / "workspace"
    workspace.mkdir()
    profile = room / "profile"
    profile.mkdir(mode=0o700)
    outside = room / "outside"
    outside.mkdir()
    (workspace / "outside").symlink_to(outside, target_is_directory=True)
    (workspace / "binary.txt").write_bytes(b"\x00text")
    (workspace / "original.ts").write_text(SOURCE)
    (workspace / "owned").mkdir()
    scenarios = {}

    with provider(scenarios) as (url, sent), application(bundle, room / "server", profile) as (port, _):
        source = add_source(port, url, MODEL)
        create_threads(port, "primary", "full", "unconfirmed")
        for thread in ("primary", "full"):
            choose(port, room / "server/exchange", thread, workspace)
        stored = bridge(port, "conversations:load")
        next(thread for thread in stored["threads"] if thread["id"] == "full")["accessMode"] = "full"
        bridge(port, "conversations:save", stored)

        def start(case, path, content, *, append=None, owner=OWNER, thread="primary", mode="ask", response=None, **options):
            if append is not None:
                options["append"] = append
            scenarios[case] = [response if response is not None else [call(case, WRITE, path=path, content=content, **options)]]
            return Turn(port, source, case, owner=owner, thread=thread, mode=mode)

        def result(case):
            return tool_results(sent[case][-1])[-1]["content"]

        def decide(turn, allow=True):
            approval = turn.approval(WRITE)
            assert approval["tier"] == "write" and approval["serverId"] == "antimatter.workspace"
            assert turn.invoke("tools:approve", approval["approvalId"], allow)
            assert not turn.invoke("tools:approve", approval["approvalId"], allow)
            turn.finish()

        relative = "new/deep/file.txt"
        target = workspace / relative
        create = start("create", relative, "first λ\r\n", append=True)
        create.approval(WRITE)
        assert not (workspace / "new").exists()
        decide(create)
        assert WRITE in names(sent["create"][0]) and result("create") == f"Wrote 9 characters to {relative}."
        assert target.read_bytes() == "first λ\r\n".encode() and stat.S_IMODE(target.stat().st_mode) == 0o600
        target.chmod(0o640)
        decide(start("append", relative, "second 😀\n", append=True))
        assert target.read_bytes() == "first λ\r\nsecond 😀\n".encode()
        assert result("append") == f"Appended 10 characters to {relative}, which now holds 19."
        assert stat.S_IMODE(target.stat().st_mode) == 0o640
        decide(start("append-empty", relative, "", append=True))
        assert target.read_bytes() == "first λ\r\nsecond 😀\n".encode()
        decide(start("overwrite-empty", relative, "", append=False))
        assert target.read_bytes() == b"" and "Wrote 0 characters" in result("overwrite-empty")
        start("create-empty", "empty.txt", "", thread="full", mode="full").finish()
        assert (workspace / "empty.txt").read_bytes() == b""

        decide(start("declined", "declined/deep/file.txt", "rejected"), False)
        assert not (workspace / "declined").exists()
        for case, flags in (("unconfirmed", {"thread": "unconfirmed"}), ("untrusted", {"owner": None}),
                            ("read-only", {"mode": "read"})):
            turn = start(case, "forbidden/file.txt", "rejected", **flags)
            turn.finish()
            assert turn.activities()[-1]["status"] == "denied" and not (workspace / "forbidden").exists()
            if case != "read-only":
                assert WRITE not in names(sent[case][0])

        raced = start("no-clobber", "somebody.txt", "rejected")
        raced.approval(WRITE)
        (workspace / "somebody.txt").write_text("external")
        decide(raced)
        assert "reviewed file or its path changed" in result("no-clobber")
        assert (workspace / "somebody.txt").read_text() == "external"

        new_parent = start("parent-appeared", "unexpected/deep/file.txt", "rejected")
        new_parent.approval(WRITE)
        (workspace / "unexpected").mkdir()
        decide(new_parent)
        assert "reviewed file or its path changed" in result("parent-appeared")
        assert not list((workspace / "unexpected").iterdir())

        displaced = start("ancestor-displaced", "owned/missing/file.txt", "rejected")
        displaced.approval(WRITE)
        (workspace / "owned").rename(workspace / "moved")
        (workspace / "owned").mkdir()
        decide(displaced)
        assert "reviewed file or its path changed" in result("ancestor-displaced")
        assert not list((workspace / "owned").iterdir()) and not list((workspace / "moved").iterdir())

        # Two approved appends can review the same revision. The second must
        # refuse after the first commits, and a new complete call can retry.
        (workspace / "append.txt").write_text("before\n")
        first = start("append-first", "append.txt", "first\n", append=True)
        first.approval(WRITE)
        contender = start("append-contender", "append.txt", "next\n", append=True, thread="full", mode="ask")
        contender.approval(WRITE)
        decide(first)
        decide(contender)
        assert "reviewed file or its path changed" in result("append-contender")
        assert (workspace / "append.txt").read_text() == "before\nfirst\n"
        decide(start("append-retry", "append.txt", "next\n", append=True))
        assert (workspace / "append.txt").read_text() == "before\nfirst\nnext\n"

        siblings = start("siblings", "moved/safe.txt", "created")
        siblings.approval(WRITE)
        (workspace / "moved/external.txt").touch()
        decide(siblings)
        assert (workspace / "moved/safe.txt").read_text() == "created"

        omitted = start("omission", "original.ts", PLACEHOLDER)
        omitted.finish()
        assert "Refused a destructive source rewrite" in result("omission")
        assert (workspace / "original.ts").read_text() == SOURCE
        decide(start("replace-source", "original.ts", "export const complete = 1;\n"))
        assert (workspace / "original.ts").read_text() == "export const complete = 1;\n"

        for case, path, content, options in (
            ("traversal", "../outside/file.txt", "forbidden", {}),
            ("symlink", "outside/file.txt", "forbidden", {}),
            ("directory", "moved", "forbidden", {}),
            ("artifact", "new/program.nil", "forbidden", {}),
            ("non-text", "binary.txt", "forbidden", {}),
            ("nul", "invalid.txt", "forbidden\x00", {}),
            ("wrong-type", "invalid.txt", "forbidden", {"append": "true"}),
            ("internal-arg", "invalid.txt", "forbidden", {"createOnly": True}),
        ):
            rejected = start(case, path, content, **options)
            rejected.finish()
            assert rejected.activities()[-1]["status"] == "failed", rejected.activities()
        assert not (workspace / "invalid.txt").exists() and not list(outside.iterdir())

        incomplete = {"id": "cut", "type": "function", "function": {
            "name": WRITE, "arguments": '{"path":"incomplete/new.txt","append":true,"content":"first line\\n'}}
        broken = start("incomplete-json", "", "", response=[incomplete])
        broken.finish()
        assert "complete JSON object" in result("incomplete-json")
        limit = {"choices": [{"message": {"tool_calls": [call("limit", WRITE, path="incomplete/new.txt", content="valid JSON")]},
                              "finish_reason": "length"}]}
        start("incomplete-round", "", "", response=limit).finish("failed")
        assert not (workspace / "incomplete").exists()

        # A group can build one file in disjoint parts within the call bound.
        parts = [f"part {index:02d} " + (str(index) * 8000) + "\n" for index in range(6)]
        for index in range(0, len(parts), 3):
            calls = [call(f"part-{i}", WRITE, path="logical/whole.txt", content=parts[i], append=True)
                     for i in range(index, index + 3)]
            name = f"multi-{index}"
            run = start(name, "", "", thread="full", mode="full", response=calls)
            run.finish()
            assert all(item["status"] == "done" for item in run.activities() if item["status"] != "running"), run.activities()
        assert (workspace / "logical/whole.txt").read_text() == "".join(parts)

        full = workspace / "cap.txt"
        full.write_bytes(b"a" * (4 * 1024 * 1024 - 1))
        decide(start("at-cap", "cap.txt", "b", append=True))
        assert full.stat().st_size == 4 * 1024 * 1024 and full.read_bytes().endswith(b"ab")
        start("over-cap", "cap.txt", "c", append=True).finish()
        assert "4 MiB" in result("over-cap") and full.read_bytes().endswith(b"ab")
        assert not list(workspace.rglob(".ny-write-*"))


if __name__ == "__main__":
    parser = ArgumentParser(description=__doc__)
    parser.add_argument("--package", type=Path, required=True)
    args = parser.parse_args()
    with TemporaryDirectory(prefix="antimatter-workspace-write-") as temporary:
        verify(args.package.resolve(strict=True), Path(temporary))
    print("ELF native Chat write_file verified approved create, overwrite, append, no-clobber, and bounded complete calls.")
