#!/usr/bin/env python3
"""Exercise approved Chat command terminals through a disposable standalone ELF."""

from argparse import ArgumentParser
from contextlib import ExitStack
import json
import os
from pathlib import Path
from select import poll, POLLIN
import signal
from tempfile import TemporaryDirectory

from chat_partial_recovery import prepare
from desktop_window_actions import reject, until
from elf_package import bridge, packaged_server, private_env
from image_preview import choose
from local_chat import MODEL, add_source, wait_for_update
from memory_tools import call, provider
from movie_media import private_dir, put_private
from movie_workbench import OWNER
from workspace_bridge import create_threads

PAGE = "command-terminal-origin"
TYPED = "private-interaction-λ"
EARLIER = "fixture-before-input"
LATER = "fixture-after-input"


def current_tool(update, status, name="run_command"):
    for event in update["events"]:
        if event["kind"] == "tool":
            activity = json.loads(event["content"])
            if activity["status"] == status and activity["toolName"] == name:
                return activity
    return None


def collect_output(port, terminal, cursor=0):
    chunks = []
    for _ in range(32):
        readout = bridge(port, "terminal:command-read", OWNER, PAGE, terminal, cursor)
        assert readout["next"] >= readout["start"] >= cursor
        chunks.append(readout["data"])
        if readout["exit"] is not None or readout["next"] == cursor:
            return "".join(chunks), readout["next"], readout["exit"]
        cursor = readout["next"]
    raise AssertionError("Fixture emitted too much PTY output")


def verify(package, room):
    workspace = private_dir(room / "workspace")
    nested = private_dir(workspace / "nested verified cwd")
    profile = private_dir(room / "profile")
    exchange = private_dir(room / "exchange")
    put_private(exchange / "window-authority", OWNER.encode())
    env = private_env(room / "environment") | {
        "ANTIMATTER_STATE_DIR": str(profile), "ANTIMATTER_FOLDER_EXCHANGE": str(exchange),
        "ANTIMATTER_KEYRING": "off", "NIL_TERMINAL_PARENT_SECRET": "ambient fixture",
    }
    interactive = (f"printf '%s %s %s\\n' '{EARLIER}' \"$PWD\" \"${{NIL_TERMINAL_PARENT_SECRET-unset}}\"; "
                   "IFS= read -r answer; printf '%s' \"$answer\" > typed.txt; "
                   f"printf '%s %s\\n' '{LATER}' \"$answer\"")
    # A shell function of this name lets the normal v55 privilege-prompt path
    # run without invoking an installed sudo or changing account state.
    explicit = "sudo () { printf 'fixture wrapper\\n'; }; sudo --fixture"
    stoppable = ("trap 'printf got-hup > terminal-closed-with-hup' HUP; "
                 "printf 'stoppable fixture\\n'; /bin/sleep 30 & "
                 "printf '%s %s\\n' \"$$\" \"$!\" > close-fixture-pids; "
                 "IFS= read -r answer; wait")
    scenarios = {
        "Interact": (interactive, nested.name, 7000),
        "Ordinary": ("printf '\\033[32mretained output\\033[0m\\n'; printf 'stderr fixture\\n' >&2", ".", 5000),
        "Declined": ("touch must-not-run", ".", 1000),
        "Read only": ("touch must-not-run", ".", 1000),
        "No desktop": ("touch must-not-run", ".", 1000),
        "Escape cwd": ("touch must-not-run", "../", 1000),
        "Explicit": (explicit, ".", 5000),
        "Timeout": ("printf 'timeout fixture\\n'; /bin/sleep 10", ".", 400),
        "Stop from pane": (stoppable, ".", 30000),
        "Revoke workspace": ("printf 'revoke fixture\\n'; /bin/sleep 10", ".", 6000),
    }
    plans = {name: [[call("command", "run_command", command=command, cwd=cwd, timeout_ms=duration)]]
             for name, (command, cwd, duration) in scenarios.items()}

    with provider(plans) as (url, seen), packaged_server(package, room, env, use_fixture_exchange=True) as port:
        create_threads(port, "fixture")
        choose(port, exchange, "fixture", workspace)
        assert bridge(port, "chat:renderer-ready", OWNER, PAGE)
        source = add_source(port, url, MODEL)

        def start(case, mode="full", desktop=True):
            stored = bridge(port, "conversations:load")
            stored["threads"][0]["accessMode"] = mode
            bridge(port, "conversations:save", stored)
            request = prepare(port, source, case, case.lower().replace(" ", "-"), "fixture")
            request["accessMode"] = mode
            return bridge(port, "chat:stream", request, *((OWNER, PAGE) if desktop else ()))

        def terminals():
            return bridge(port, "terminal:command-list", OWNER, PAGE)

        def entry(receipt):
            return next((item for item in terminals() if item["runId"] == receipt["id"]), None)

        def approve(receipt, answer=True):
            update = wait_for_update(port, receipt, 0, lambda event: current_tool(event, "pending") is not None)
            approval = current_tool(update, "pending")["approvalId"]
            assert not entry(receipt), "command pane existed before approval"
            args = receipt["id"], receipt["receipt"], approval, answer
            assert not bridge(port, "tools:approve", *args)
            assert not bridge(port, "tools:approve", *args, OWNER, "other-page")
            assert bridge(port, "tools:approve", *args, OWNER, PAGE)
            assert not bridge(port, "tools:approve", *args, OWNER, PAGE)

        def finish(case, receipt):
            update = wait_for_update(port, receipt, 0, lambda event: event["phase"] == "complete")
            tool = next((row["content"] for row in seen[case][-1]["messages"] if row["role"] == "tool"), "")
            return tool, json.dumps(update, ensure_ascii=False)

        receipt = start("Interact", "ask")
        assert not (nested / "typed.txt").exists()
        approve(receipt)
        terminal = until(lambda: entry(receipt), "approved command appears in its owning page")
        identifier = terminal["id"]
        assert terminal["kind"] == "command" and terminal["cwd"] == str(nested) and not terminal["privateInput"]
        assert not any(item["id"] == identifier for item in bridge(port, "terminal:list"))
        reject(port, "terminal:command-list", 403, OWNER, "other-page")
        reject(port, "terminal:command-read", 403, "f" * 48, PAGE, identifier, 0)
        reject(port, "terminal:command-write", 403, OWNER, "other-page", identifier, b"untitled".hex())
        reject(port, "terminal:command-resize", 404, OWNER, PAGE, "command-forged", 100, 52)
        bridge(port, "terminal:command-resize", OWNER, PAGE, identifier, 140, 44)
        displayed = until(lambda: (data := collect_output(port, identifier)[0]) and EARLIER in data and data,
                          "first private terminal output")
        assert str(nested) in displayed and "unset" in displayed and "ambient fixture" not in displayed
        assert bridge(port, "terminal:command-write", OWNER, PAGE, identifier, "") == 0
        assert not entry(receipt)["privateInput"]
        payload = (TYPED + "\r").encode()
        assert bridge(port, "terminal:command-write", OWNER, PAGE, identifier, payload.hex()) == len(payload)
        output, update = finish("Interact", receipt)
        assert "Exit status 0" in output and "[private interaction]" in output
        # Arguments still have the reviewed command. Only the model tool result
        # and reported activity result must exclude the earlier and later output.
        assert all(text not in output for text in (TYPED, EARLIER, LATER, str(nested))) and TYPED not in update
        assert (nested / "typed.txt").read_text() == TYPED
        pane, _, exit_info = collect_output(port, identifier)
        assert exit_info == {"code": 0} and TYPED in pane and LATER in pane and entry(receipt)["privateInput"]

        ordinary = start("Ordinary")
        output, _ = finish("Ordinary", ordinary)
        assert "retained output\nstderr fixture\n" in output and "\x1b" not in output
        ordinary_id = entry(ordinary)["id"]
        assert "retained output" in collect_output(port, ordinary_id)[0]
        bridge(port, "terminal:command-kill", OWNER, PAGE, ordinary_id)
        assert not entry(ordinary)
        closed_output, _, closed_exit = collect_output(port, ordinary_id)
        assert not closed_output and closed_exit == {"code": 0}
        output, _ = finish("Timeout", start("Timeout"))
        assert "timed out" in output
        stopped = start("Stop from pane")
        selected = until(lambda: entry(stopped), "running command is stoppable")
        stopped_id = selected["id"]
        until(lambda: "stoppable fixture" in collect_output(port, stopped_id)[0], "running terminal emitted output")
        pids = workspace / "close-fixture-pids"
        until(lambda: pids.is_file() and len(pids.read_text().split()) == 2, "owned process group started")
        leader, child = map(int, pids.read_text().split())
        assert leader == os.getpgid(leader) == os.getpgid(child)
        with ExitStack() as handles:
            exited = poll()
            for pid in (leader, child):
                descriptor = os.pidfd_open(pid)
                handles.callback(os.close, descriptor)
                exited.register(descriptor, POLLIN)
            assert not exited.poll(0)
            reject(port, "terminal:command-kill", 403, OWNER, "other-page", stopped_id)
            assert bridge(port, "terminal:command-write", OWNER, PAGE, stopped_id, payload.hex()) == len(payload)
            until(lambda: TYPED in collect_output(port, stopped_id)[0], "running terminal retained private input")
            bridge(port, "terminal:command-kill", OWNER, PAGE, stopped_id)
            until(lambda: len(exited.poll(0)) == 2, "terminal and its child exited")
        output, update = finish("Stop from pane", stopped)
        assert "[closed] The local command was stopped." in output
        assert "[private interaction]" in output
        assert "stoppable fixture" not in output and TYPED not in output and TYPED not in update
        assert not entry(stopped)
        closed_output, _, closed_exit = collect_output(port, stopped_id)
        assert not closed_output and closed_exit == {"code": 128 + signal.SIGKILL, "signal": signal.SIGKILL}
        assert not (workspace / "terminal-closed-with-hup").exists()
        widened = start("Explicit")
        approve(widened)
        output, _ = finish("Explicit", widened)
        assert "fixture wrapper" in output and entry(widened)["needsInput"]
        for case, mode, desktop in (("Declined", "ask", True), ("Read only", "read", True),
                                     ("No desktop", "full", False), ("Escape cwd", "full", True)):
            blocked = start(case, mode, desktop)
            if case == "Declined":
                approve(blocked, False)
            finish(case, blocked)
            assert not entry(blocked) and not (workspace / "must-not-run").exists()
        revoked = start("Revoke workspace")
        selected = until(lambda: entry(revoked), "running command can be revoked")
        assert bridge(port, "chat:access", revoked["id"], revoked["receipt"], "read")
        reject(port, "terminal:command-read", 404, OWNER, PAGE, selected["id"], 0)
        output, _ = finish("Revoke workspace", revoked)
        assert "was stopped" in output and "revoke fixture" not in output
        second_owner = "1" * 48
        put_private(exchange / "window-authority", second_owner.encode())
        reject(port, "terminal:command-read", 403, OWNER, PAGE, identifier, 0)
        reject(port, "terminal:command-read", 403, second_owner, PAGE, identifier, 0)
        assert not bridge(port, "chat:renderer-ready", second_owner, PAGE)
        assert bridge(port, "chat:renderer-ready", second_owner, "replacement-page")
        assert bridge(port, "terminal:command-list", second_owner, "replacement-page") == []
        reject(port, "terminal:command-read", 404, second_owner, "replacement-page", identifier, 0)


if __name__ == "__main__":
    parser = ArgumentParser(description=__doc__)
    parser.add_argument("--package", type=Path, required=True)
    args = parser.parse_args()
    with TemporaryDirectory(prefix="antimatter-command-pane-") as temporary:
        verify(args.package.resolve(), Path(temporary))
    print("Packaged Chat verified approved command terminals, private input, retained output, and scope revocation.")
