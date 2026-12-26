#!/usr/bin/env python3
"""Verify the Update Settings picker bridge and isolated release checks."""

from argparse import ArgumentParser
import json
from pathlib import Path
from tempfile import TemporaryDirectory

from desktop_window_actions import reject, until
from elf_package import bridge, packaged_server, private_env
from movie_media import private_dir, put_private
from movie_workbench import OWNER
from update_feed import FOLDER, NOTES, VERSION, manifest, write_feed


def verify(bundle, root):
    feed = private_dir(root / "chosen local releases")
    notes = feed / FOLDER / "artifacts/RELEASE_NOTES.md"
    notes.parent.mkdir(parents=True)
    notes.write_bytes(NOTES)
    write_feed(feed, manifest())
    exchange = private_dir(root / "exchange")
    profile = private_dir(root / "profile")
    put_private(exchange / "window-authority", OWNER.encode())
    environment = private_env(root / "runtime") | {
        "ANTIMATTER_STATE_DIR": str(profile),
        "ANTIMATTER_FOLDER_EXCHANGE": str(exchange),
        "ANTIMATTER_NIL_INTERPRETER": str(bundle / "bin/nilinterpreter"),
        "ANTIMATTER_SERVER_PROGRAM": str(bundle / "share/antimatter/server.nil"),
        "ANTIMATTER_RELEASE_VERSION": "2.1.0-alpha.9",
        "ANTIMATTER_BUNDLE_DIR": str(bundle),
    }

    def application():
        return packaged_server(bundle, root, environment, use_fixture_exchange=True)

    def state(port, status):
        return until(lambda: (result if (result := bridge(port, "updates:state", OWNER))["status"] == status else None),
                     "release state " + status, timeout=8)

    with application() as port:
        assert bridge(port, "updates:state")["feed"]["path"] is None
        reject(port, "updates:choose-feed", 403, "_" * 48)
        reject(port, "updates:setFeed", 501, OWNER, str(feed))
        assert bridge(port, "updates:check", OWNER)["status"] == "offline"
        receipt = bridge(port, "updates:choose-feed", OWNER)
        assert bridge(port, "updates:poll-feed", OWNER, receipt) == {"done": False, "root": None}
        details = feed.stat()
        put_private(exchange / "folder-reply", json.dumps({
            "id": receipt, "kind": "verified-directory", "path": str(feed),
            "identity": f"{details.st_dev}:{details.st_ino}",
        }).encode())
        picked = bridge(port, "updates:poll-feed", OWNER, receipt)
        assert picked["done"] and picked["root"]["feed"]["path"] == str(feed)
        assert picked["root"]["status"] == "checking"
        available = state(port, "available")
        assert available["available"]["version"] == VERSION and available["available"]["notes"] == NOTES.decode()
        assert available["lastCheckedAt"] > 0
        assert bridge(port, "updates:state")["available"] is None
        assert bridge(port, "updates:setAutomatic", OWNER, True)["automatic"] is True

    with application() as port:
        restored = bridge(port, "updates:state", OWNER)
        assert restored["feed"]["path"] == str(feed) and restored["automatic"]
        feed.rename(root / "original local feed")
        feed.mkdir(mode=0o700)
        write_feed(feed, manifest())
        assert bridge(port, "updates:check", OWNER)["status"] == "checking"
        assert state(port, "failed")["available"] is None
        cleared = bridge(port, "updates:setFeed", OWNER, None)
        assert not cleared["feed"]["configured"] and cleared["status"] == "offline"


if __name__ == "__main__":
    parser = ArgumentParser(description=__doc__)
    parser.add_argument("--package", type=Path, required=True)
    args = parser.parse_args()
    with TemporaryDirectory(prefix="antimatter-update-settings-") as temporary:
        verify(args.package.resolve(strict=True), Path(temporary))
    print("Update Settings verified native selection, private feed status, checked notes, persistence, and replaced-root refusal.")
