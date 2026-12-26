#!/usr/bin/env python3
"""Exercise the packaged Comms and Email account bridge with private data."""

import argparse
import json
from pathlib import Path
from tempfile import TemporaryDirectory

from desktop_window_actions import reject
from elf_package import bridge, packaged_server, private_env
from image_preview import choose
from movie_media import private_dir, put_private
from workspace_bridge import create_threads


OWNER = "78" * 24
REPLACEMENT = "89" * 24
ACCOUNT = "12" * 16
KEYRING_REF = "34" * 16
REQUEST = "3c203713-d9d1-4143-afdb-96f7bad2835c"


def verify(bundle, root):
    exchange = private_dir(root / "exchange")
    profile = private_dir(root / "profile")
    workspace = private_dir(root / "approved workspace")
    authority = exchange / "window-authority"
    put_private(authority, OWNER.encode())
    environment = private_env(root / "runtime") | {
        "ANTIMATTER_STATE_DIR": str(profile),
        "ANTIMATTER_FOLDER_EXCHANGE": str(exchange),
    }

    def application():
        return packaged_server(bundle, root, environment, use_fixture_exchange=True)

    with application() as port:
        reject(port, "connections:get", 403)
        reject(port, "connections:enable", 403, REPLACEMENT, "comms", True)
        assert bridge(port, "connections:get", OWNER) == {
            "revision": 0, "secureStorage": False, "plugins": {"comms": False, "email": False},
            "accounts": [], "registrations": [], "error": None,
        }
        reject(port, "connections:enable", 400, OWNER, "email", "yes")
        assert bridge(port, "connections:enable", OWNER, "email", True)["plugins"]["email"]
        assert bridge(port, "connections:receipt", OWNER, REQUEST) is None
        reject(port, "connections:connect", 422, OWNER, {
            "provider": "discord", "guild": "12", "label": "Private fixture",
            "credential": "synthetic-unavailable-keyring-token",
        })
        put_private(authority, REPLACEMENT.encode())
        reject(port, "connections:get", 403, OWNER)
        assert bridge(port, "connections:get", REPLACEMENT)["plugins"]["email"]

    put_private(authority, OWNER.encode())
    metadata = profile / "connection-accounts.json"
    saved = json.loads(metadata.read_bytes())
    saved["accounts"].append({
        "id": ACCOUNT, "provider": "slack", "label": "Fixture bot", "address": "",
        "guild": "", "secretRef": KEYRING_REF, "grants": [],
    })
    put_private(metadata, json.dumps(saved).encode())
    with application() as port:
        state = bridge(port, "connections:get", OWNER)
        assert state["plugins"] == {"comms": False, "email": True}
        assert state["accounts"][0]["id"] == ACCOUNT and KEYRING_REF not in json.dumps(state)
        reject(port, "connections:folders", 422, OWNER, ACCOUNT)
        enabled = bridge(port, "connections:enable", OWNER, "comms", True)
        assert enabled["plugins"] == {"comms": True, "email": True}
        reject(port, "connections:folders", 422, OWNER, ACCOUNT)
        reject(port, "connections:project-access", 422, OWNER, ACCOUNT, str(workspace))
        thread = "comms-fixture"
        create_threads(port, thread)
        choose(port, exchange, thread, workspace)
        reject(port, "connections:access", 403, REPLACEMENT, ACCOUNT, thread, True, True)
        assert bridge(port, "connections:project-access", OWNER, ACCOUNT, thread) == {"read": False, "send": False}
        changed = bridge(port, "connections:access", OWNER, ACCOUNT, thread, True, False)
        assert changed["accounts"][0]["projectCount"] == 1
        assert bridge(port, "connections:project-access", OWNER, ACCOUNT, thread) == {"read": True, "send": False}
        removed = bridge(port, "connections:disconnect", OWNER, ACCOUNT)
        assert removed["accounts"] == []
        assert KEYRING_REF not in metadata.read_text()


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--package", type=Path, required=True)
    args = parser.parse_args()
    with TemporaryDirectory(prefix="antimatter-connections-") as temporary:
        verify(args.package.resolve(strict=True), Path(temporary))
    print("Comms and Email verified window authority, disabled keyring, preserved settings, project grants, and disconnect.")
