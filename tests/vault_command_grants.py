#!/usr/bin/env python3
"""Exercise one explicit local Vault grant through the packaged Command and model paths."""

from argparse import ArgumentParser
import json
import os
from pathlib import Path
import subprocess
import sys
from tempfile import TemporaryDirectory

from chat_partial_recovery import prepare
from desktop_window_actions import reject, until
from elf_package import bridge, packaged_server, private_env
from image_preview import choose
from keyring import keyring_daemon
from local_chat import MODEL, add_source, wait_for_update
from memory_tools import call, provider
from movie_media import private_dir, put_private
from mcp_stdio_server import process_identity
from movie_workbench import OWNER
from workspace_bridge import create_threads

PAGE = "vault-grant-desktop"
SECRET = "synthetic-vault-grant-fixture-λ"
VAR = "ANTIMATTER_VAULT_BUILD_TOKEN"
NORMAL = f'printf "value %s\n" "${{{VAR}-unavailable}}"; printf "independent stdout\n"'


def active(state, name):
    for event in state["events"]:
        if event["kind"] == "tool":
            item = json.loads(event["content"])
            if item["status"] == "pending" and item["toolName"] == name:
                return item
    return None


def verify(package, root):
    home = private_dir(root / "parent")
    exchange = private_dir(root / "exchange")
    profile = private_dir(root / "profile")
    folder = private_dir(root / "workspace")
    subdir = private_dir(folder / "nested")
    put_private(exchange / "window-authority", OWNER.encode())
    env = private_env(home / "session") | {"ANTIMATTER_STATE_DIR": str(profile),
        "ANTIMATTER_FOLDER_EXCHANGE": str(exchange), "ANTIMATTER_KEYRING": "on",
        "DBUS_SESSION_BUS_ADDRESS": os.environ["DBUS_SESSION_BUS_ADDRESS"], "UNRELATED_AMBIENT_TOKEN": "unrelated-fixture-value"}

    def grant():
        return [call("vault-grant", "vault_use", tag="build-token", purpose="Read the private fixture for a local verification command.")]

    def command(text=NORMAL, cwd="."):
        return [call("vault-shell", "run_command", command=text, cwd=cwd, timeout_ms=5000)]

    scenarios = {
        "Approved": [grant(), command(NORMAL + '; printf " %s" "${UNRELATED_AMBIENT_TOKEN-unset}"', "nested")],
        "Declined": [grant(), command()],
        "Unrelated turn": [command()],
        "Read only": [command("touch must-not-run")],
        "Escape": [command("touch must-not-run", "../")],
        "Revoked": [grant(), command()],
        "Revoke running": [grant(), command(
            'printf "%s" "$$" > command.pid; '
            f'printf "before stop %s" "${{{VAR}-unavailable}}"; '
            'while :; do sleep 1; done')],

    }

    with keyring_daemon(), packaged_server(package, root, env, use_fixture_exchange=True) as port:
        until(lambda: bridge(port, "vault:status", OWNER)["sealingAvailable"], "private system keyring")
        reply = bridge(port, "vault:save", OWNER, {"tag": "build-token", "label": "Synthetic build", "kind": "token", "secret": SECRET})
        until(lambda: bridge(port, "vault:poll", OWNER, reply["receipt"]), "synthetic Vault save")
        assert bridge(port, "vault:set-enabled", OWNER, True)["enabled"]

        def maybe_revoke(case, round_number):
            if case == "Revoked" and round_number == 1:
                assert not bridge(port, "vault:set-enabled", OWNER, False)["enabled"]

        with provider(scenarios, before_response=maybe_revoke) as (url, seen):
            create_threads(port, "fixture")
            choose(port, exchange, "fixture", folder)
            assert bridge(port, "chat:renderer-ready", OWNER, PAGE)
            source = add_source(port, url, MODEL)

            def start(case, mode="full"):
                data = prepare(port, source, case, case.lower().replace(" ", "-"), "fixture")
                stored = bridge(port, "conversations:load")
                stored["threads"][0]["accessMode"] = mode
                bridge(port, "conversations:save", stored)
                data["accessMode"] = mode
                return bridge(port, "chat:stream", data, OWNER, PAGE)

            def approval(receipt, answer=True):
                current = wait_for_update(port, receipt, 0, lambda update: active(update, "vault_use") is not None)
                card = active(current, "vault_use")
                assert card["serverId"] == "antimatter.vault" and card["tier"] == "write"
                assert "build-token" in card["args"] and SECRET not in card["args"]
                reference = card["approvalId"]
                common = (receipt["id"], receipt["receipt"], reference, answer)
                assert not bridge(port, "tools:approve", *common)
                reject(port, "tools:approve", 403, *common, "0" * 48, PAGE)
                assert not bridge(port, "tools:approve", *common, OWNER, "another-page")
                assert bridge(port, "tools:approve", *common, OWNER, PAGE)
                assert not bridge(port, "tools:approve", *common, OWNER, PAGE)

            def finish(case, receipt):
                update = wait_for_update(port, receipt, 0, lambda event: event["phase"] == "complete")
                hidden = json.dumps(seen[case]) + json.dumps(update)
                assert SECRET not in hidden and "synthetic-vault-grant-fixture" not in hidden
                return [entry["content"] for entry in seen[case][-1]["messages"] if entry["role"] == "tool"]

            good = start("Approved")
            approval(good)
            list_result, program = finish("Approved", good)
            assert VAR in list_result and "approved" in list_result.lower(), list_result
            assert "value [redacted]" in program and "independent stdout" in program and "unset" in program, program
            assert "unrelated-fixture-value" not in program
            assert subdir.is_dir()

            plain, = finish("Unrelated turn", start("Unrelated turn"))
            assert "value unavailable" in plain

            declined = start("Declined")
            approval(declined, False)
            assert "value unavailable" in finish("Declined", declined)[-1]

            read = start("Read only", "read")
            finish("Read only", read)
            offered = {item["function"]["name"] for item in seen["Read only"][0].get("tools", [])}
            assert "run_command" not in offered and "vault_use" not in offered and not (folder / "must-not-run").exists()

            escaped, = finish("Escape", start("Escape"))
            assert "inside the confirmed workspace" in escaped and not (root / "must-not-run").exists()

            revoked = start("Revoked")
            approval(revoked)
            assert "value unavailable" in finish("Revoked", revoked)[-1]
            assert not bridge(port, "vault:status", OWNER)["enabled"]

            assert bridge(port, "vault:set-enabled", OWNER, True)["enabled"]
            running = start("Revoke running")
            approval(running)
            sentinel = folder / "command.pid"
            pid = until(lambda: int(sentinel.read_text()) if sentinel.exists() and sentinel.read_text() else None,
                        "approved local command started")
            birth = process_identity(pid)
            assert birth and SECRET.encode() not in Path(f"/proc/{pid}/cmdline").read_bytes()
            assert not bridge(port, "vault:set-enabled", OWNER, False)["enabled"]
            stopped = finish("Revoke running", running)[-1]
            assert "stopped" in stopped and "before stop" not in stopped
            until(lambda: process_identity(pid) != birth, "revoked local command was reaped")


if __name__ == "__main__":
    parser = ArgumentParser(description=__doc__)
    parser.add_argument("--package", required=True, type=lambda value: Path(value).resolve(strict=True))
    parser.add_argument("--isolated", type=Path)
    args = parser.parse_args()
    if args.isolated:
        verify(args.package, args.isolated)
    else:
        with TemporaryDirectory(prefix="am-vault-command-grant-", dir="/tmp") as directory:
            root = Path(directory)
            env = private_env(root / "dbus")
            completed = subprocess.run(["dbus-run-session", "--", sys.executable, __file__, "--package",
                                        str(args.package), "--isolated", str(root)], env=env, check=True, timeout=90)
            assert completed.returncode == 0
        print("Packaged Vault grants reached an approved local command through its environment and stayed out of every tool result.")
