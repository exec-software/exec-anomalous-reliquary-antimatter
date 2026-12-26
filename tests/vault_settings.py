#!/usr/bin/env python3
"""Qualify native Vault Settings with a disposable Linux Secret Service."""

import argparse
import hashlib
import json
import os
from pathlib import Path
import shutil
import stat
import subprocess
import sys
import tempfile

from chat_partial_recovery import prepare
from desktop_window_actions import reject, until
from elf_package import DEFAULT_PACKAGE, bridge, packaged_server, private_env
from keyring import keyring_daemon
from local_chat import MODEL, add_source, start_payload, wait_for_update
from memory_tools import call, provider
from movie_workbench import OWNER
from workspace_bridge import create_threads


INITIAL = "synthetic-vault-fixture-one-λ"
ROTATED = "synthetic-vault-fixture-two-λ"
TAG = "build-token"
PUBLIC_FIELDS = {
    "id", "tag", "label", "kind", "username", "notes", "envName",
    "createdAt", "updatedAt", "useCount",
}


def saved_registry(path):
    data = path.read_text(encoding="utf-8")
    assert INITIAL not in data and ROTATED not in data
    assert stat.S_IMODE(path.stat().st_mode) == 0o600
    return json.loads(data)


def account(profile, reference):
    identity = profile.stat()
    assert len(reference) == 48
    return hashlib.sha256(f"{identity.st_dev}:{identity.st_ino}:{reference}".encode()).hexdigest()


def keyring_value(reference):
    reply = subprocess.run(
        ["secret-tool", "lookup", "application", "exec-antimatter-next.vault", "account", reference],
        capture_output=True, timeout=5,
    )
    return reply.stdout.decode().rstrip("\n")


def verify_chat_catalog(port, reference):
    page = "desktop-vault-catalog"
    scenarios = {case: [[call("vault-catalog", "vault_list")]]
                 for case in ("Vault enabled", "Vault revoked", "Vault unattended", "Vault disabled")}

    def revoke_before_response(case, round_number):
        if case == "Vault revoked" and round_number == 0:
            assert not bridge(port, "vault:set-enabled", OWNER, False)["enabled"]

    with provider(scenarios, before_response=revoke_before_response) as (url, seen):
        assert bridge(port, "chat:renderer-ready", OWNER, page)
        create_threads(port, "vault-fixture")
        source = add_source(port, url, MODEL)

        def trusted(case):
            return bridge(port, "chat:stream", prepare(port, source, case, case.replace(" ", "-"), "vault-fixture"),
                          OWNER, page)

        def outcome(case, receipt, should_list, offered):
            state = wait_for_update(port, receipt, 0, lambda update: update["phase"] == "complete")
            assert state["phase"] == "complete"
            functions = {item["function"]["name"] for item in seen[case][0].get("tools", [])}
            assert ("vault_list" in functions) is offered and "vault_use" not in functions
            record = next(item["content"] for item in seen[case][1]["messages"] if item["role"] == "tool")
            for hidden in (INITIAL, ROTATED, reference, "keyRef", "vault-metadata.json"):
                assert hidden not in record and hidden not in json.dumps(state["events"])
            expected = ("tag: build-token", "Release token", "synthetic-builder", "$ANTIMATTER_VAULT_BUILD_TOKEN")
            assert all((part in record) is should_list for part in expected), record

        assert bridge(port, "vault:set-enabled", OWNER, True)["enabled"]
        outcome("Vault enabled", trusted("Vault enabled"), True, True)
        assert "vault_list" in {tool["name"] for tool in bridge(port, "mcp:list", OWNER)[0]["tools"]}
        outcome("Vault revoked", trusted("Vault revoked"), False, True)
        outcome("Vault disabled", trusted("Vault disabled"), False, False)
        assert bridge(port, "vault:set-enabled", OWNER, True)["enabled"]
        unattended = start_payload(source, "vault-unattended", "Vault unattended") | {"threadId": "vault-fixture"}
        outcome("Vault unattended", bridge(port, "chat:stream", unattended), False, False)


def verify(bundle, root):
    exchange = root / "exchange"
    exchange.mkdir(mode=0o700)
    authority = exchange / "window-authority"
    authority.touch(mode=0o600)
    authority.write_text(OWNER, encoding="ascii")
    profile = root / "profile"
    profile.mkdir(mode=0o700)
    metadata = profile / "vault-metadata.json"
    legacy = profile / "vault.json"
    legacy.touch(mode=0o600)
    old_data = b'{"schema":1,"items":[{"sealed":"inert v55 fixture"}]}\n'
    legacy.write_bytes(old_data)
    env = private_env(root / "session") | {
        "ANTIMATTER_STATE_DIR": str(profile),
        "ANTIMATTER_FOLDER_EXCHANGE": str(exchange),
        "ANTIMATTER_KEYRING": "on",
        "DBUS_SESSION_BUS_ADDRESS": os.environ["DBUS_SESSION_BUS_ADDRESS"],
    }

    def vault(port, operation, *args):
        return bridge(port, f"vault:{operation}", OWNER, *args)

    def write(port, entry):
        result = vault(port, "save", entry)
        receipt = result["receipt"]
        if receipt is None:
            return result["status"]
        assert result["status"] is None
        reject(port, "vault:poll", 403, "a" * 48, receipt)
        status = until(lambda: vault(port, "poll", receipt), "Vault save did not complete")
        reject(port, "vault:poll", 422, OWNER, receipt)
        return status

    entry = {"tag": " Build Token ", "label": "Build token", "kind": "token",
             "username": "synthetic-builder", "notes": "Disposable Vault fixture"}
    with keyring_daemon():
        with packaged_server(bundle, root, env, use_fixture_exchange=True) as port:
            for operation, args in [("status", ()), ("save", (entry,)), ("remove", (TAG,))]:
                reject(port, f"vault:{operation}", 403, *args)
                reject(port, f"vault:{operation}", 403, "a" * 48, *args)
            status = until(
                lambda: (item := vault(port, "status"))["sealingAvailable"] and item,
                "The packaged Vault could not open the isolated keyring",
            )
            assert status["path"] == str(metadata) and status["entries"] == []
            assert status["supportsConversationGrants"] is True and status["enabled"] is False
            assert status["supportsConversationCatalog"] is True
            reject(port, "vault:set-enabled", 403, "a" * 48, True)
            reject(port, "vault:set-enabled", 400, OWNER, "true")
            reject(port, "vault:save", 422, OWNER, entry)
            reject(port, "vault:save", 422, OWNER, entry | {"secret": "x" * 4097})
            assert not metadata.exists()

            saved, = write(port, entry | {"secret": INITIAL})["entries"]
            assert set(saved) == PUBLIC_FIELDS and saved["tag"] == TAG
            assert saved["envName"] == "ANTIMATTER_VAULT_BUILD_TOKEN"
            assert saved["useCount"] == 0 and saved["updatedAt"] == saved["createdAt"]
            first = saved_registry(metadata)
            first_reference = first["entries"][0]["keyRef"]
            assert first_reference not in json.dumps(saved)
            assert first["retired"] == []
            previous = account(profile, first_reference)
            assert keyring_value(previous) == INITIAL, "The created secret is absent in the private keyring"

            updated, = write(port, entry | {"label": "Release token"})["entries"]
            assert updated["label"] == "Release token" and updated["id"] == saved["id"]
            assert saved_registry(metadata)["entries"][0]["keyRef"] == first_reference
            assert keyring_value(previous) == INITIAL, "Metadata edit changed the private secret"

            rotated, = write(port, entry | {"secret": ROTATED, "label": "Release token"})["entries"]
            assert rotated["id"] == saved["id"] and rotated["createdAt"] == saved["createdAt"]
            second_reference = saved_registry(metadata)["entries"][0]["keyRef"]
            assert second_reference != first_reference
            current = account(profile, second_reference)
            assert keyring_value(current) == ROTATED, "The rotated secret is absent in the private keyring"
            until(lambda: not saved_registry(metadata)["retired"], "Rotation cleanup did not converge")
            assert not keyring_value(previous), "The retired secret survived rotation"
            verify_chat_catalog(port, second_reference)
            assert saved_registry(metadata)["enabled"] and keyring_value(current) == ROTATED

        copied = root / "other-profile"
        copied.mkdir(mode=0o700)
        shutil.copy2(metadata, copied / metadata.name)
        with packaged_server(bundle, root, env | {"ANTIMATTER_STATE_DIR": str(copied)},
                             use_fixture_exchange=True) as port:
            assert vault(port, "remove", TAG)["entries"] == []
            until(lambda: not saved_registry(copied / metadata.name)["retired"], "Copied registry cleanup stalled")
            assert keyring_value(current) == ROTATED, "A copied profile affected the original secret"

        offline = env | {"ANTIMATTER_KEYRING": "off"}
        with packaged_server(bundle, root, offline, use_fixture_exchange=True) as port:
            status = vault(port, "status")
            assert not status["sealingAvailable"] and status["entries"] == [rotated] and status["enabled"]
            assert not vault(port, "set-enabled", False)["enabled"]
            reject(port, "vault:set-enabled", 422, OWNER, True)
            reject(port, "vault:save", 422, OWNER, entry | {"secret": INITIAL})
            assert vault(port, "remove", TAG)["entries"] == []
            assert saved_registry(metadata)["retired"] == [second_reference]
            assert keyring_value(current) == ROTATED, "Offline removal attempted system access"

        with packaged_server(bundle, root, env, use_fixture_exchange=True) as port:
            assert vault(port, "status")["entries"] == [] and not vault(port, "status")["enabled"]
            until(lambda: not saved_registry(metadata)["retired"], "Restart did not clear the retired secret")
            assert not keyring_value(current), "The retired secret survived restart"
            assert vault(port, "remove", TAG)["entries"] == []

            metadata.chmod(0o644)
            reject(port, "vault:status", 422, OWNER)
            metadata.chmod(0o600)
            original = metadata.with_suffix(".original")
            metadata.rename(original)
            metadata.symlink_to(original.name)
            reject(port, "vault:status", 422, OWNER)
            metadata.unlink()
            original.rename(metadata)
            assert vault(port, "status")["entries"] == []

    assert saved_registry(metadata)["entries"] == []
    assert legacy.read_bytes() == old_data
    print("Packaged Vault catalog consent, trusted Chat scope, private secret rotation, and restart persistence passed.")


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--package", type=Path, default=DEFAULT_PACKAGE)
    parser.add_argument("--isolated", type=Path, help=argparse.SUPPRESS)
    arguments = parser.parse_args()
    bundle = arguments.package.resolve(strict=True)
    if arguments.isolated:
        root = arguments.isolated
        assert os.environ["XDG_RUNTIME_DIR"] == str(root / "session/runtime")
        verify(bundle, root)
        return
    with tempfile.TemporaryDirectory(prefix="antimatter-isolated-vault-") as folder:
        root = Path(folder)
        subprocess.run(
            ["dbus-run-session", "--", sys.executable, __file__, "--package", str(bundle), "--isolated", folder],
            env=private_env(root / "session"), check=True, timeout=60,
        )


if __name__ == "__main__":
    main()
