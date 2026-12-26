#!/usr/bin/env python3
"""Verify desktop Chat launches and cancels only approved synthetic program groups."""

from argparse import ArgumentParser
import json
from pathlib import Path
import stat
from tempfile import TemporaryDirectory
from time import sleep

from chat_partial_recovery import prepare
from desktop_window_actions import until
from elf_package import bridge, packaged_server, private_env
from image_preview import choose
from local_chat import MODEL, add_source, wait_for_update
from mcp_stdio_server import process_identity
from memory_tools import call, provider
from movie_media import private_dir, put_private
from movie_workbench import OWNER
from workspace_bridge import create_threads


PAGE = "program-launch-test-page"
TOOL = "launch_program"


def verify(package, root):
    exchange = private_dir(root / "exchange")
    profile = private_dir(root / "profile")
    workspace = private_dir(root / "workspace")
    folder = private_dir(workspace / "nested")
    put_private(exchange / "window-authority", OWNER.encode())
    env = private_env(root / "env") | {
        "ANTIMATTER_STATE_DIR": str(profile),
        "ANTIMATTER_FOLDER_EXCHANGE": str(exchange),
        "ANTIMATTER_KEYRING": "off",
        "TEST_PRIVATE_ENV": "ambient-should-not-reach-child",
    }
    waiting_command = ('printf "PID %s\n" "$$"; printf "%s" "$$" > program.pid; '
                       'printf "cwd %s\n" "$PWD"; printf "env %s\n" "${TEST_PRIVATE_ENV-unset}"; '
                       "while [ ! -f release ]; do /bin/sleep .05; done")
    cancel_command = ('printf "%s" "$$" > cancelled.pid; '
                      'while [ ! -f release ]; do /bin/sleep .05; done')
    revoke_command = cancel_command.replace("cancelled.pid", "revoked.pid")
    scenarios = {
        "Approved": (waiting_command, 500, "nested"),
        "Declined": ("touch must-not-run", 500, "."),
        "Cancelled": (cancel_command, 6000, "nested"),
        "Access revoked": (revoke_command, 6000, "nested"),
        "Read only": ("touch must-not-run", 500, "."),
        "Without desktop": ("touch must-not-run", 500, "."),
        "Outside workspace": ("touch must-not-run", 500, "../"),
        "Machine wide": ("touch must-not-run; sudo --version", 500, "."),
        "Early exit": ("printf 'fixture failure\n'; exit 23", 1000, "."),
    }
    rounds = {case: [[call("launch", TOOL, command=command, watch_ms=watch, cwd=cwd)]]
              for case, (command, watch, cwd) in scenarios.items()}

    def read_pid(path):
        return int(path.read_text()) if path.exists() and path.stat().st_size else None

    live = None
    birth = None
    try:
        with provider(rounds) as (url, seen), packaged_server(package, root, env, use_fixture_exchange=True) as port:
            create_threads(port, "fixture")
            choose(port, exchange, "fixture", workspace)
            assert bridge(port, "chat:renderer-ready", OWNER, PAGE)
            source = add_source(port, url, MODEL)

            def start(case, mode, desktop=True):
                data = prepare(port, source, case, case.lower().replace(" ", "-"), "fixture")
                set_mode(mode)
                data["accessMode"] = mode
                return bridge(port, "chat:stream", data, *((OWNER, PAGE) if desktop else ()))

            def set_mode(mode):
                stored = bridge(port, "conversations:load")
                stored["threads"][0]["accessMode"] = mode
                bridge(port, "conversations:save", stored)

            def pending(receipt):
                def find(update):
                    return next((item for event in update["events"] if event["kind"] == "tool"
                                 and (item := json.loads(event["content"]))["toolName"] == TOOL
                                 and item["status"] == "pending"), None)
                event = find(wait_for_update(port, receipt, 0, lambda update: find(update) is not None))
                assert event["tier"] == "write" and event["serverId"] == "antimatter.terminal"
                return event["approvalId"]

            def approve(receipt, identifier, allowed):
                data = (receipt["id"], receipt["receipt"], identifier, allowed)
                assert not bridge(port, "tools:approve", *data)
                assert not bridge(port, "tools:approve", *data, OWNER, "other-renderer")
                assert bridge(port, "tools:approve", *data, OWNER, PAGE)
                assert not bridge(port, "tools:approve", *data, OWNER, PAGE)

            def finish(case, receipt):
                wait_for_update(port, receipt, 0, lambda update: update["phase"] == "complete")
                return next(entry["content"] for entry in seen[case][-1]["messages"] if entry["role"] == "tool")

            for case, mode, desktop in (("Read only", "read", True), ("Without desktop", "full", False)):
                finish(case, start(case, mode, desktop))
                assert TOOL not in {item["function"]["name"] for item in seen[case][0].get("tools", [])}
                assert not (workspace / "must-not-run").exists()

            for case, mode in (("Declined", "ask"), ("Machine wide", "full")):
                receipt = start(case, mode)
                identifier = pending(receipt)
                assert not (workspace / "must-not-run").exists()
                approve(receipt, identifier, False)
                finish(case, receipt)
                assert not (workspace / "must-not-run").exists()

            escaped = finish("Outside workspace", start("Outside workspace", "full"))
            assert "inside the confirmed workspace" in escaped and not (root / "must-not-run").exists()
            error = finish("Early exit", start("Early exit", "full"))
            assert "status 23" in error and "fixture failure" in error

            cancelled = start("Cancelled", "ask")
            approve(cancelled, pending(cancelled), True)
            cancelled_pid = until(lambda: read_pid(folder / "cancelled.pid"), "the cancellable program started")
            cancelled_birth = process_identity(cancelled_pid)
            assert cancelled_birth
            assert bridge(port, "chat:cancel", cancelled["id"], cancelled["receipt"])
            until(lambda: process_identity(cancelled_pid) != cancelled_birth, "the unclaimed child was reaped")

            revoked = start("Access revoked", "full")
            revoked_pid = until(lambda: read_pid(folder / "revoked.pid"), "the program with revocable access started")
            revoked_birth = process_identity(revoked_pid)
            assert revoked_birth
            set_mode("read")
            assert bridge(port, "chat:access", revoked["id"], revoked["receipt"], "read")
            assert "workspace authorization changed" in finish("Access revoked", revoked)
            until(lambda: process_identity(revoked_pid) != revoked_birth, "revoking write access reaped the unclaimed child")

            running = start("Approved", "ask")
            approval = pending(running)
            set_mode("full")
            assert bridge(port, "chat:access", running["id"], running["receipt"], "full")
            sleep(0.35)
            assert not (folder / "program.pid").exists()
            approve(running, approval, True)
            live = until(lambda: read_pid(folder / "program.pid"), "the approved program started in its selected folder")
            birth = process_identity(live)
            assert birth
            report = finish("Approved", running)
            assert f"PID {live}" in report and str(folder) in report and "env unset" in report
            assert env["TEST_PRIVATE_ENV"] not in report and process_identity(live) == birth
            logfile = Path(next(line.removeprefix("Log at ") for line in report.splitlines() if line.startswith("Log at ")))
            assert logfile.parent == profile / "program-logs" and logfile.exists()
            assert stat.S_IMODE(logfile.stat().st_mode) == 0o600
        assert live and birth and process_identity(live) == birth, "The claimed child must survive the interpreter exit"
    finally:
        (folder / "release").touch()
        if live and birth:
            until(lambda: process_identity(live) != birth, "the synthetic program exited on its release marker")


if __name__ == "__main__":
    parser = ArgumentParser(description=__doc__)
    parser.add_argument("--package", required=True, type=lambda value: Path(value).resolve(strict=True))
    args = parser.parse_args()
    with TemporaryDirectory(prefix="am-chat-launch-") as scratch:
        verify(args.package, Path(scratch))
    print("Packaged Chat observed only authorized local program groups and preserved an approved program after shutdown.")
