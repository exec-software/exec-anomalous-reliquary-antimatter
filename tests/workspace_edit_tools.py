#!/usr/bin/env python3
"""Verify revision-bound native Chat edits in a disposable confirmed workspace."""

from argparse import ArgumentParser
from pathlib import Path
import os
import stat
from tempfile import TemporaryDirectory

from agent_tasks import application
from elf_package import bridge
from image_preview import choose
from local_chat import MODEL, add_source
from memory_tools import Turn, call, names, provider, tool_results
from movie_workbench import OWNER
from workspace_bridge import create_threads


EDIT = "edit_file"
ORIGINAL = "  const value = 'old';\r\n"
LITERAL = "  const value = '$& $1';\r\n"
SOURCE = "".join(f"export const value{i} = {i};\n" for i in range(260))
PLACEHOLDER = "export const saved = true;\n// The implementation is omitted for brevity\n"


def verify(bundle, room):
    workspace = room / "chosen-workspace"
    workspace.mkdir()
    profile = room / "profile"
    profile.mkdir(mode=0o700)
    for relative in ("same.txt", "bytes.txt", "approval.txt", "blocked.txt"):
        (workspace / relative).write_bytes(ORIGINAL.encode())
    (workspace / "approval.txt").chmod(0o640)
    (workspace / "multiple.txt").write_text("aaaa", encoding="utf-8")
    (workspace / "utf8.txt").write_text("É😀 end", encoding="utf-8")
    (workspace / "guard.ts").write_text(SOURCE)
    (workspace / "whole.ts").write_text(SOURCE)
    unicode_source = "export const banner = '" + "🌿" * 1100 + "';\n"
    (workspace / "unicode-threshold.ts").write_text(unicode_source)
    (workspace / "notes.md").write_text(SOURCE)
    (workspace / "run.test.ts").write_text(SOURCE)
    (workspace / "existing.ts").write_text("// Code omitted\u00a0for brevity\n" + SOURCE)
    (workspace / "nested").mkdir()
    (workspace / "nested/value.txt").write_bytes(ORIGINAL.encode())
    (workspace / "many.txt").write_bytes(b"a" * 2_000_000)
    crossing = "X" * (32768 - 6) + "\n"
    big_source = "Z" * 42_000
    (workspace / "crossing.ts").write_text(crossing + big_source)
    outside = room / "external.txt"
    outside.write_bytes(ORIGINAL.encode())
    (workspace / "linked.txt").symlink_to(outside)
    os.link(outside, workspace / "hard-linked.txt")
    (workspace / "binary.txt").write_bytes(b"old\x00value")
    (workspace / "unreadable.txt").write_bytes(b"old\xffvalue")
    (workspace / "program.nil").write_text("old")
    scenes = {}

    with provider(scenes) as (url, sent), application(bundle, room / "server", profile) as (port, _):
        source = add_source(port, url, MODEL)
        create_threads(port, "primary", "full", "unconfirmed")
        for thread in ("primary", "full"):
            choose(port, room / "server/exchange", thread, workspace)
        stored = bridge(port, "conversations:load")
        next(thread for thread in stored["threads"] if thread["id"] == "full")["accessMode"] = "full"
        bridge(port, "conversations:save", stored)

        def start(case, relative, old="'old'", new="'new'", *, tool=None, owner=OWNER, thread="primary", mode="ask", **options):
            request = tool if tool is not None else call(case, EDIT, path=relative, old_string=old, new_string=new, **options)
            scenes[case] = [[request]] if not isinstance(request, dict) or "choices" not in request else [request]
            return Turn(port, source, case, owner=owner, thread=thread, mode=mode)

        def result(case):
            return tool_results(sent[case][-1])[-1]["content"]

        def approve(turn, answer=True):
            prompt = turn.approval(EDIT)
            assert prompt["tier"] == "write" and prompt["serverId"] == "antimatter.workspace"
            assert turn.invoke("tools:approve", prompt["approvalId"], answer)
            assert not turn.invoke("tools:approve", prompt["approvalId"], answer)
            turn.finish()

        approved = start("single", "approval.txt", new="'$& $1'")
        approval = approved.approval(EDIT)
        assert (workspace / "approval.txt").read_bytes() == ORIGINAL.encode()
        assert not approved.invoke("tools:approve", "different-id", True)
        approve(approved)
        assert "Replaced 1 occurrence" in result("single") and approved.activities()[-1]["status"] == "done"
        assert (workspace / "approval.txt").read_bytes() == LITERAL.encode()
        assert stat.S_IMODE((workspace / "approval.txt").stat().st_mode) == 0o640
        assert {EDIT, "write_file"}.issubset(names(sent["single"][0]))

        multiple = start("multiple", "multiple.txt", "aa", "$&")
        multiple.finish()
        assert "appears 2 times" in result("multiple")
        assert (workspace / "multiple.txt").read_text() == "aaaa"
        all_matches = start("all", "multiple.txt", "aa", "$&", replace_all=True, thread="full", mode="full")
        all_matches.finish()
        assert all_matches.activities()[-1]["status"] == "done"
        assert not any(event["awaitingApproval"] for event in all_matches.activities())
        assert (workspace / "multiple.txt").read_text() == "$&$&"
        unicode = start("unicode", "utf8.txt", "😀 ", "", thread="full", mode="full")
        unicode.finish()
        assert (workspace / "utf8.txt").read_text() == "Éend"

        denied = start("declined", "blocked.txt")
        approve(denied, False)
        readonly = start("read-mode", "blocked.txt", mode="read")
        readonly.finish()
        assert readonly.activities()[-1]["status"] == "denied"
        bypass = start("forged-full", "blocked.txt")
        bypass.approval(EDIT)
        bypass.invoke("chat:access", "full")
        bypass.finish()
        assert bypass.activities()[-1]["status"] == "denied"
        downgraded = start("downgrade", "blocked.txt")
        stale_approval = downgraded.approval(EDIT)
        assert downgraded.invoke("chat:access", "read")
        assert not downgraded.invoke("tools:approve", stale_approval["approvalId"], True)
        downgraded.finish()
        assert (workspace / "blocked.txt").read_bytes() == ORIGINAL.encode()

        for case, flags in (("unconfirmed", {"thread": "unconfirmed"}), ("headless", {"owner": None})):
            turn = start(case, "blocked.txt", **flags)
            turn.finish()
            assert EDIT not in names(sent[case][0])
            assert turn.activities()[-1]["status"] == "denied"

        bytes_before = start("changed-content", "bytes.txt")
        bytes_before.approval(EDIT)
        (workspace / "bytes.txt").write_text("External edit")
        approve(bytes_before)
        assert "reviewed file or its path changed" in result("changed-content")
        assert (workspace / "bytes.txt").read_text() == "External edit"

        same = start("same-bytes", "same.txt")
        same.approval(EDIT)
        path = workspace / "same.txt"
        previous = path.stat()
        path.rename(workspace / "reviewed-inode.txt")
        path.write_bytes(ORIGINAL.encode())
        os.utime(path, ns=(previous.st_atime_ns, previous.st_mtime_ns))
        approve(same)
        assert "reviewed file or its path changed" in result("same-bytes")
        assert path.read_bytes() == (workspace / "reviewed-inode.txt").read_bytes() == ORIGINAL.encode()

        folder = start("parent-changed", "nested/value.txt")
        folder.approval(EDIT)
        (workspace / "nested").rename(workspace / "old-parent")
        (workspace / "nested").mkdir()
        (workspace / "old-parent/value.txt").rename(workspace / "nested/value.txt")
        approve(folder)
        assert "reviewed file or its path changed" in result("parent-changed")
        assert (workspace / "nested/value.txt").read_bytes() == ORIGINAL.encode()

        for case, path in [
            ("outside", str(outside)), ("traversal", "../external.txt"), ("symlink", "linked.txt"), ("hardlink", "hard-linked.txt"),
            ("missing", "absent.txt"), ("binary", "binary.txt"), ("bad-utf8", "unreadable.txt"), ("nil", "program.nil"),
        ]:
            invalid = start(case, path)
            invalid.finish()
            assert invalid.activities()[-1]["status"] == "failed"
        assert outside.read_bytes() == ORIGINAL.encode()
        assert not (workspace / "absent.txt").exists()

        incomplete = {"id": "incomplete", "type": "function", "function": {
            "name": EDIT, "arguments": '{"path":"blocked.txt","old_string":"old","new_string":"new'}}
        broken = start("json-truncated", "blocked.txt", tool=incomplete)
        broken.finish()
        assert "complete JSON object" in result("json-truncated")
        cut_off = {"choices": [{"message": {"tool_calls": [call("limit", EDIT, path="blocked.txt", old_string="old", new_string="new")]},
                               "finish_reason": "length"}]}
        start("round-cut-off", "blocked.txt", tool=cut_off).finish("failed")
        assert (workspace / "blocked.txt").read_bytes() == ORIGINAL.encode()

        guarded = start("omission", "guard.ts", SOURCE, PLACEHOLDER)
        guarded.finish()
        assert "Refused a destructive source rewrite" in result("omission")
        assert (workspace / "guard.ts").read_text() == SOURCE
        for case, path, original, replacement in [
            ("docs", "notes.md", SOURCE, PLACEHOLDER),
            ("tests", "run.test.ts", SOURCE, PLACEHOLDER),
            ("complete", "whole.ts", SOURCE, "export const realCode = true;\n"),
            ("unicode-threshold", "unicode-threshold.ts", unicode_source, PLACEHOLDER),
            ("existing-marker", "existing.ts", "// Code omitted\u00a0for brevity\n" + SOURCE, "// CODE OMITTED for brevity\n"),
        ]:
            safe = start(case, path, original, replacement, thread="full", mode="full")
            safe.finish()
            assert safe.activities()[-1]["status"] == "done"
            assert (workspace / path).read_text() == replacement
        seam = start("marker-boundary", "crossing.ts", big_source, "Rest of the\n file remains unchanged")
        seam.finish()
        assert "Refused a destructive source rewrite" in result("marker-boundary")
        assert (workspace / "crossing.ts").read_text() == crossing + big_source

        expansion = start("too-large", "many.txt", "a", "aaa", replace_all=True)
        expansion.finish()
        assert "4 MiB" in result("too-large") and (workspace / "many.txt").stat().st_size == 2_000_000
        large = start("large", "many.txt", "a", "b", replace_all=True, thread="full", mode="full")
        large.finish()
        assert "Replaced 2000000 occurrence" in result("large")
        assert (workspace / "many.txt").read_bytes() == b"b" * 2_000_000


if __name__ == "__main__":
    parser = ArgumentParser(description=__doc__)
    parser.add_argument("--package", type=Path, required=True)
    options = parser.parse_args()
    with TemporaryDirectory(prefix="antimatter-workspace-edit-") as temporary:
        verify(options.package.resolve(strict=True), Path(temporary))
    print("ELF native Chat edits verified Write approvals, exact replacement, stale revisions, omission guard, and bounded large edits.")
