#!/usr/bin/env python3
"""Verify opt-in shared scratch in a private standalone Chat workspace."""

from argparse import ArgumentParser
from pathlib import Path
from tempfile import TemporaryDirectory
import stat
import subprocess

from agent_tasks import application
from chat_partial_recovery import prepare
from elf_package import bridge
from image_preview import choose
from local_chat import MODEL, add_source
from memory_tools import Turn, call, provider, tool_results
from movie_workbench import OWNER
from workspace_bridge import create_threads


RELATIVE = ".antimatter/scratch"
SENTENCE = "Use .antimatter/scratch for working files"
PAGE = "workspace-scratch-fixture"


def verify(bundle, room):
    profile = room / "profile"
    profile.mkdir(mode=0o700)
    roots = {name: room / name for name in (
        "shared", "read", "no-tools", "legacy", "custom", "writable-ignore", "linked-metadata",
        "linked-scratch", "linked-ignore", "replace", "unconfirmed", "outside",
    )}
    for root in roots.values():
        root.mkdir(mode=0o700)
    original = roots["shared"]
    subprocess.run(["git", "-c", "init.templateDir=", "init", "-q", original], check=True)
    (roots["outside"] / "untouched.txt").write_text("outside fixture")
    (roots["linked-metadata"] / ".antimatter").symlink_to(roots["outside"], target_is_directory=True)
    for name in ("legacy", "custom", "writable-ignore", "linked-scratch", "linked-ignore"):
        (roots[name] / ".antimatter").mkdir(mode=0o755)
    old_ignore = "# Legacy user entry\n*\n"
    custom_ignore = "# Personal patterns\n*.cache\n!scratch/\n"
    for name, rules in (("legacy", old_ignore), ("custom", custom_ignore), ("writable-ignore", old_ignore)):
        ignore = roots[name] / ".antimatter/.gitignore"
        ignore.write_text(rules)
        ignore.chmod(0o664 if name == "writable-ignore" else 0o644)
    legacy_scratch = roots["legacy"] / RELATIVE
    legacy_scratch.mkdir(mode=0o755)
    (legacy_scratch / "existing.txt").write_text("preserve existing scratch output")
    (roots["linked-scratch"] / RELATIVE).symlink_to(roots["outside"], target_is_directory=True)
    (roots["linked-ignore"] / ".antimatter/.gitignore").symlink_to(roots["outside"] / "untouched.txt")

    scenarios = {}
    with provider(scenarios, first_user=True) as (url, recorded):
        def turn(name, thread, *, mode="ask", tools=True, tool=None, page=True):
            scenarios[name] = [[tool]] if tool else []

            def invoke(address, channel, *args):
                if channel == "chat:stream" and page:
                    request = prepare(address, source, name, args[0]["requestId"], thread)
                    return bridge(address, channel, request | {"useTools": tools, "accessMode": mode}, OWNER, PAGE)
                return bridge(address, channel, *args)

            return Turn(port, source, name, owner=OWNER, thread=thread, mode=mode, tools=tools, invoke_bridge=invoke)

        def guided(name):
            for request in recorded[name]:
                messages = [message["content"] for message in request["messages"] if message["role"] == "system"]
                if any(SENTENCE in text for text in messages):
                    return True
            return False

        with application(bundle, room / "server", profile) as (port, _):
            source = add_source(port, url, MODEL)
            create_threads(port, *[name for name in roots if name != "outside"], "shared-next")
            for name, root in roots.items():
                if name not in ("outside", "unconfirmed"):
                    choose(port, room / "server/exchange", name, root)
            choose(port, room / "server/exchange", "shared-next", original)
            saved = bridge(port, "conversations:load")
            next(thread for thread in saved["threads"] if thread["id"] == "unconfirmed")["directory"] = str(roots["unconfirmed"])
            bridge(port, "conversations:save", saved)
            assert bridge(port, "chat:renderer-ready", OWNER, PAGE)

            assert bridge(port, "file-history:settings", OWNER) == {"enabled": False}
            turn("opt-out", "shared").finish()
            assert not (original / ".antimatter").exists() and not guided("opt-out")
            assert bridge(port, "file-history:set-enabled", OWNER, True) == {"enabled": True}
            assert not (original / ".antimatter").exists()
            turn("without-current-page", "shared", page=False).finish()
            assert not (original / ".antimatter").exists() and not guided("without-current-page")
            for name, mode, tools in (("unconfirmed", "ask", True), ("read", "read", True), ("no-tools", "ask", False)):
                turn(name, name, mode=mode, tools=tools).finish()
                assert not (roots[name] / ".antimatter").exists() and not guided(name)

            scratch = original / RELATIVE
            turn("prepare", "shared").finish()
            assert scratch.is_dir(), "An opted-in write-capable Chat did not provision shared scratch"
            assert guided("prepare"), "The provider received no usable shared scratch advice"
            assert stat.S_IMODE(scratch.stat().st_mode) == 0o700

            relative_result = RELATIVE + "/fixture-result.txt"
            writing = turn("write", "shared", tool=call("save", "write_file", path=relative_result, content="shared fixture result"))
            ticket = writing.approval("write_file")
            assert not (original / relative_result).exists() and guided("write")
            assert writing.invoke("tools:approve", ticket["approvalId"], True)
            writing.finish()
            assert (original / relative_result).read_text() == "shared fixture result"
            assert subprocess.check_output(["git", "-C", original, "status", "--porcelain", "--untracked-files=all"]) == b""
            assert not (profile / "workspace-history").exists()

            later = turn("reuse", "shared-next", tool=call("read", "read_file", path=relative_result))
            later.finish()
            assert guided("reuse") and "shared fixture result" in tool_results(recorded["reuse"][-1])[-1]["content"]

            turn("legacy", "legacy").finish()
            assert guided("legacy") and (roots["legacy"] / ".antimatter/.gitignore").read_text() == old_ignore
            assert (legacy_scratch / "existing.txt").read_text() == "preserve existing scratch output"
            turn("custom", "custom").finish()
            assert not guided("custom") and not (roots["custom"] / RELATIVE).exists()
            assert (roots["custom"] / ".antimatter/.gitignore").read_text() == custom_ignore
            turn("writable-ignore", "writable-ignore").finish()
            assert not guided("writable-ignore") and not (roots["writable-ignore"] / RELATIVE).exists()

            for name in ("linked-metadata", "linked-scratch", "linked-ignore"):
                turn(name, name).finish()
                assert not guided(name)
            assert [path.name for path in roots["outside"].iterdir()] == ["untouched.txt"]
            assert (roots["outside"] / "untouched.txt").read_text() == "outside fixture"
            assert not (roots["linked-scratch"] / ".antimatter/.gitignore").exists()

            roots["replace"].rename(room / "original-replaced-inode")
            roots["replace"].mkdir(mode=0o700)
            turn("replaced-root", "replace").finish()
            assert not guided("replaced-root") and not (roots["replace"] / ".antimatter").exists()

        with application(bundle, room / "reopened", profile) as (port, _):
            assert bridge(port, "file-history:settings", OWNER) == {"enabled": True}
            assert bridge(port, "chat:renderer-ready", OWNER, PAGE)
            turn("persisted", "shared").finish()
            assert guided("persisted") and (original / relative_result).read_text() == "shared fixture result"
            assert bridge(port, "file-history:set-enabled", OWNER, False) == {"enabled": False}
            turn("turned-off", "shared").finish()
            assert not guided("turned-off") and (original / relative_result).read_text() == "shared fixture result"


if __name__ == "__main__":
    parser = ArgumentParser(description=__doc__)
    parser.add_argument("--package", type=Path, required=True)
    args = parser.parse_args()
    with TemporaryDirectory(prefix="antimatter-workspace-scratch-") as temporary:
        verify(args.package.resolve(strict=True), Path(temporary))
    print("ELF Chat verified opt-in shared scratch, existing file preservation, and rooted workspace boundaries.")
