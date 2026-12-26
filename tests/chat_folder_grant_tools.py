#!/usr/bin/env python3
"""Exercise Git and command CWD handoff through verified desktop folder grants."""

from argparse import ArgumentParser
import json
import os
from pathlib import Path
from subprocess import run
from tempfile import TemporaryDirectory

from agent_tasks import application
from chat_turn_budget import OWNER, PAGE, start
from elf_package import bridge
from image_preview import choose
from local_chat import MODEL, add_source
from memory_tools import call, names, provider, tool_results
from movie_media import private_dir, put_private
from workspace_bridge import create_threads


def git(root, *args):
    run(
        ["/usr/bin/git", "-C", str(root), "-c", "user.name=Fixture",
         "-c", "user.email=fixture@example.invalid", *args],
        check=True,
        capture_output=True,
        env={**os.environ, "GIT_CONFIG_NOSYSTEM": "1", "GIT_CONFIG_GLOBAL": "/dev/null"},
    )


def repo(root, message):
    git(root, "init", "-q", "-b", "fixture")
    (root / "fixture.txt").write_text("baseline fixture\n")
    git(root, "add", "fixture.txt")
    git(root, "commit", "-qm", message)


def verify(package, room):
    profile = private_dir(room / "profile")
    project = private_dir(room / "project")
    share = private_dir(room / "share")
    selected = private_dir(share / "repo")
    nested = private_dir(share / "command cwd")
    unselected = private_dir(room / "unselected")
    repo(project, "Confirmed project commit")
    repo(selected, "Allowed folder commit")
    repo(unselected, "Unselected Git history")
    git(unselected, "worktree", "add", "--detach", str(share / "outside-linked"))
    git(selected, "worktree", "add", "--detach", str(share / "inside-linked"))
    (selected / "fixture.txt").write_text("changed in allowed folder\n")
    (selected / "second.txt").write_text("second tracked fixture\n")
    git(selected, "add", "second.txt")
    (share / "alias").symlink_to(unselected, target_is_directory=True)

    def log(key, path):
        return call(key, "git_log", path=str(path))

    def command(key, body, path=nested):
        return call(key, "run_command", command=body, cwd=str(path), timeout_ms=6000)

    def launch(key, body, watch):
        return call(key, "launch_program", command=body, cwd=str(nested), watch_ms=watch)

    plans = {
        "before-selection": [[log("outside", selected), command("outside-command", "printf bad > not-allowed")]],
        "only-selected-git": [[log("selected", selected / "fixture.txt"),
                               call("diff", "git_diff", path=str(selected / "fixture.txt")),
                               log("unselected", unselected), log("alias", share / "alias"),
                               log("linked-outside", share / "outside-linked"),
                               log("linked-inside", share / "inside-linked"),
                               call("project-log", "git_log"), call("status", "git_status")]],
        "approved-terminal": [[command("selected-command", "pwd")]],
        "approval-revoked": [[command("revoked-command", "printf bad > expired")]],
        "cwd-replaced": [[command("replacement-command", "printf bad > replaced")]],
        "running-revoked": [[command("running-command", "printf active > active; /bin/sleep 4; printf bad > completed")]],
        "approved-program": [[launch("selected-program", "pwd; printf ready > program; /bin/sleep 2", 250)]],
        "program-revoked": [[launch("revoked-program", "printf active > program-active; /bin/sleep 4; printf bad > program-completed", 3000)]],
        "policy-enabled": [[log("policy-log", selected / "fixture.txt"), command("policy-command", "pwd")]],
        "policy-private": [[command("protected-directory", "printf bad > not-allowed", profile)]],
        "policy-disabled": [[log("policy-off", selected)]],
        "untethered": [],
    }

    with provider(plans, first_user=True) as (url, seen), application(package, room / "server", profile) as (port, _):
        exchange = room / "server/exchange"
        source = add_source(port, url, MODEL)
        create_threads(port, "primary")
        choose(port, exchange, "primary", project)
        stored = bridge(port, "conversations:load")
        stored["threads"][0]["accessMode"] = "full"
        bridge(port, "conversations:save", stored)
        assert bridge(port, "chat:renderer-ready", OWNER, PAGE)

        def select():
            receipt = bridge(port, "tool-grants:choose", OWNER)
            stat = share.stat()
            put_private(exchange / "folder-reply", json.dumps({
                "id": receipt, "kind": "verified-directory", "path": str(share),
                "identity": f"{stat.st_dev}:{stat.st_ino}",
            }).encode())
            assert bridge(port, "tool-grants:poll", OWNER, receipt)["done"]

        def revoke():
            assert bridge(port, "tool-grants:revoke-all", OWNER) == {"roots": [], "outsideEnabled": False}

        def approve(turn, name):
            activity = turn.approval(name)
            args = [turn.token["id"], turn.token["receipt"], activity["approvalId"], True]
            assert not bridge(port, "tools:approve", *args)
            assert not bridge(port, "tools:approve", *args, OWNER, "wrong-page")
            assert bridge(port, "tools:approve", *args, OWNER, PAGE)
            assert not bridge(port, "tools:approve", *args, OWNER, PAGE)

        def results(key):
            return [entry["content"] for entry in tool_results(seen[key][-1])]

        def complete(key, mode="full"):
            start(port, source, key, mode=mode).finish()
            return results(key)

        assert all("allowed for this session" in row for row in complete("before-selection"))
        assert not (nested / "not-allowed").exists()
        select()
        log_text, diff, missing, alias, escaped, linked, project_log, status = complete("only-selected-git")
        assert "Allowed folder commit" in log_text and "+changed in allowed folder" in diff, (log_text, diff)
        assert "second.txt" not in diff
        assert "Unselected Git history" not in missing + alias + escaped
        assert "allowed" in missing and "repository" in alias and "linked" in escaped.lower(), (missing, alias, escaped)
        assert "Allowed folder commit" in linked and "Confirmed project commit" in project_log, (linked, project_log)
        assert status == "branch: fixture\n\n## fixture", status

        verified = start(port, source, "approved-terminal", mode="ask")
        approve(verified, "run_command")
        verified.finish()
        assert str(nested) in results("approved-terminal")[0], results("approved-terminal")

        revoking = start(port, source, "approval-revoked", mode="ask")
        pending = revoking.approval("run_command")
        revoke()
        select()
        bridge(port, "tools:approve", revoking.token["id"], revoking.token["receipt"], pending["approvalId"], True, OWNER, PAGE)
        revoking.finish()
        assert "grant expired" in results("approval-revoked")[0] and not (nested / "expired").exists()

        replacing = start(port, source, "cwd-replaced", mode="ask")
        pending = replacing.approval("run_command")
        nested.rename(share / "retired")
        nested.mkdir(mode=0o700)
        bridge(port, "tools:approve", replacing.token["id"], replacing.token["receipt"], pending["approvalId"], True, OWNER, PAGE)
        replacing.finish()
        assert "directory changed" in results("cwd-replaced")[0], results("cwd-replaced")
        assert not (nested / "replaced").exists() and not (share / "retired" / "replaced").exists()

        running = start(port, source, "running-revoked", mode="ask")
        approve(running, "run_command")
        running.poll_until(lambda _: (nested / "active").exists())
        revoke()
        running.finish()
        assert "stopped" in results("running-revoked")[0] and not (nested / "completed").exists(), results("running-revoked")
        select()

        launching = start(port, source, "approved-program", mode="ask")
        approve(launching, "launch_program")
        launching.finish()
        assert str(nested) in results("approved-program")[0] and (nested / "program").read_text() == "ready", results("approved-program")

        observing = start(port, source, "program-revoked", mode="ask")
        approve(observing, "launch_program")
        observing.poll_until(lambda _: (nested / "program-active").exists())
        revoke()
        observing.finish()
        assert "authorization changed" in results("program-revoked")[0] and not (nested / "program-completed").exists()

        assert bridge(port, "tool-grants:outside", OWNER, PAGE, True)["outsideEnabled"]
        git_result, command_result = complete("policy-enabled")
        assert "Allowed folder commit" in git_result and str(nested) in command_result, (git_result, command_result)
        assert "allowed" in complete("policy-private")[0] and not (profile / "not-allowed").exists()
        start(port, source, "untethered", page=False).finish()
        assert "run_command" not in names(seen["untethered"][0]) and "launch_program" not in names(seen["untethered"][0])
        revoke()
        assert "Allowed folder commit" not in complete("policy-disabled")[0]


if __name__ == "__main__":
    parser = ArgumentParser(description=__doc__)
    parser.add_argument("--package", type=lambda value: Path(value).resolve(strict=True), required=True)
    with TemporaryDirectory(prefix="am-folder-grant-tools-") as temporary:
        verify(parser.parse_args().package, Path(temporary))
    print("Desktop session folder grants passed Git confinement, verified command CWDs and revocation.")
