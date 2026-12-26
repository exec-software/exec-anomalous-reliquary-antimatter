#!/usr/bin/env python3
"""Verify the Hub account through a private TLS fixture and isolated Secret Service."""

import argparse
from hashlib import sha256
import json
import os
from pathlib import Path
import subprocess
import sys
import tempfile

from catalog_downloads import assert_installed, choose, download_origin, state
from discover import bridge_error
from elf_package import packaged_server, private_env
from keyring import keyring_daemon, keyring_secret
from smoke import bridge

TOKEN = "hf_fixture_initial_read_credential"
ROTATED = "hf_fixture_replacement_read_credential"


def assert_private(profile):
    for entry in profile.rglob("*"):
        if entry.is_file() and entry.suffix == ".json":
            contents = entry.read_bytes()
            assert TOKEN.encode() not in contents and ROTATED.encode() not in contents


def verify(package, workspace):
    profile = workspace / "profile"
    account = "huggingface:" + sha256(os.fsencode(profile)).hexdigest()
    login_path = workspace / "hf-auth-login"
    login_path.touch(mode=0o600)
    login_path.write_text(f"{ROTATED}\n")
    trust = workspace / "trust"
    trust.mkdir(mode=0o700)
    with keyring_daemon(), download_origin(trust, (TOKEN, ROTATED)) as (fixture_port, _, requests, _, _, _):
        common = private_env(workspace / "runtime-fixture") | {
            "ANTIMATTER_TEST_CATALOG_PORT": str(fixture_port), "ANTIMATTER_CA_FILE": str(trust / "root.pem"),
            "ANTIMATTER_STATE_DIR": str(profile), "ANTIMATTER_KEYRING": "auto", "HF_TOKEN_PATH": str(login_path),
            "DBUS_SESSION_BUS_ADDRESS": os.environ["DBUS_SESSION_BUS_ADDRESS"],
        }
        with packaged_server(package, workspace, common | {"HF_TOKEN": TOKEN}) as port:
            token_state = bridge(port, "hub:state")["token"]
            assert not token_state["configured"] and token_state["importable"] == "env"
            bridge_error(port, "hub:whoami", "Save a Hugging Face token")
            assert not requests
            assert bridge(port, "hub:importToken")["imported"]
            assert keyring_secret(account) == TOKEN
            assert bridge(port, "hub:state")["token"]["encrypted"]
            identity = bridge(port, "hub:whoami")
            assert identity == {"name": "fixture-account", "fullname": "Fixture Account", "tokenRole": "read", "tokenName": "Fixture read token"}
            assert TOKEN not in json.dumps(identity)
            assert requests[-1][2]["Authorization"] == f"Bearer {TOKEN}"
        with packaged_server(package, workspace, common) as port:
            assert bridge(port, "hub:state")["token"]["encrypted"]
            assert bridge(port, "hub:whoami")["name"] == "fixture-account"
            assert requests[-1][2]["Authorization"] == f"Bearer {TOKEN}"
            assert bridge(port, "hub:importToken")["imported"]
            assert keyring_secret(account) == ROTATED
            selected = choose(port, "Gated")
            assert_installed(profile, selected, state(port, selected, "ready"))
            scoped = [headers for path, _, headers in requests if "/Gated/" in path or path == "/objects/Gated"]
            assert scoped and all(headers.get("Authorization") == f"Bearer {ROTATED}" for headers in scoped)
            assert not bridge(port, "hub:setToken", None)["configured"]
            assert keyring_secret(account) == ""
            assert login_path.read_text().strip() == ROTATED
            assert_private(profile)
        with packaged_server(package, workspace, common | {"ANTIMATTER_KEYRING": "off"}) as port:
            assert not bridge(port, "hub:state")["token"]["configured"]
            saved = bridge(port, "hub:setToken", TOKEN)
            assert saved["configured"] and saved["sessionOnly"] and not saved["encrypted"]
            assert bridge(port, "hub:whoami")["name"] == "fixture-account"
            assert_private(profile)
        with packaged_server(package, workspace, common | {"ANTIMATTER_KEYRING": "off"}) as port:
            assert not bridge(port, "hub:state")["token"]["configured"]


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--package", type=Path, required=True)
    parser.add_argument("--isolated-session", type=Path)
    args = parser.parse_args()
    if args.isolated_session is not None:
        assert Path(os.environ["HOME"]) == args.isolated_session and os.environ.get("DBUS_SESSION_BUS_ADDRESS")
        verify(args.package, args.isolated_session)
        print("Hub token import, isolated keyring, restart, rotation, gated download, removal, and session-only fallback passed.")
        return
    with tempfile.TemporaryDirectory(prefix="antimatter-hub-account-") as directory:
        root = Path(directory)
        env = os.environ | private_env(root / "keyring-session") | {"HOME": str(root)}
        env.pop("GNOME_KEYRING_CONTROL", None)
        subprocess.run(["dbus-run-session", "--", sys.executable, str(Path(__file__).resolve()), "--package", str(args.package.resolve()),
                        "--isolated-session", directory], env=env, check=True, timeout=90)


if __name__ == "__main__":
    main()
