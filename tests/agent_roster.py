#!/usr/bin/env python3
"""Qualify private v55 Agent definitions in the standalone desktop bridge."""

from argparse import ArgumentParser
from pathlib import Path
import stat
from tempfile import TemporaryDirectory

from desktop_window_actions import reject
from elf_package import bridge, packaged_server, private_env
from movie_media import private_dir, put_private
from movie_workbench import OWNER


STARTERS = {
    "review-partner", "code-reviewer", "test-writer", "docs-writer", "researcher",
    "explorer", "audio-producer", "image-maker", "security-reviewer", "security-scanner", "shell-runner",
}
LEGACY_IDS = {"code-reviewer", "test-writer", "docs-writer", "researcher", "shell-runner"}
ZERO_COUNTS = {"queued": 0, "running": 0, "done": 0, "failed": 0, "cancelled": 0}


def setup(root, profile):
    root.mkdir(mode=0o700)
    exchange = private_dir(root / "exchange")
    put_private(exchange / "window-authority", OWNER.encode())
    env = private_env(root / "runtime") | {
        "ANTIMATTER_STATE_DIR": str(profile),
        "ANTIMATTER_FOLDER_EXCHANGE": str(exchange),
    }
    return env


def catalog(port):
    return {row["id"]: row for row in bridge(port, "agents:list", OWNER)}


def test_roster(package, root):
    profile = private_dir(root / "profile")
    roster = profile / "agents"
    launch = root / "first"
    outside = root / "outside.yaml"
    put_private(outside, b'name: "Outside profile"\nprompt: "Synthetic private sentinel"\n')
    data = {
        "id": "qq-synthetic", "name": "Synthetic λ", "description": "Reviewer for a local fixture",
        "tags": ["code sample", "reports"], "tools": ["read_file", "list_directory"],
        "provider": "fixture-source", "model": "mock/λ", "maxRounds": 14, "access": "ask",
        "prompt": 'Line one: "quoted", a # literal, and λ.\n\nLine two.\n',
    }
    target = roster / (data["id"] + ".yaml")
    with packaged_server(package, launch, setup(launch, profile), use_fixture_exchange=True) as port:
        wrong = "_" * 48
        reject(port, "agents:list", 403)
        reject(port, "agents:location", 403, wrong)
        reject(port, "agents:save", 403, wrong, data)
        reject(port, "agents:remove", 403, wrong, data["id"], "")
        assert not roster.exists()
        assert bridge(port, "agents:location", OWNER) == str(roster)
        assert not roster.exists()
        assert bridge(port, "agents:activity", OWNER) == {
            "active": [], "counts": ZERO_COUNTS, "busy": False, "executionAvailable": True, "manualTextOnly": True,
            "routedTextAvailable": True, "scheduledTextAvailable": True, "scheduledWaiting": 0, "taskRevision": "",
        }
        assert bridge(port, "agents:counts", OWNER) == ZERO_COUNTS and bridge(port, "agents:tasks", OWNER) == []
        reject(port, "agents:route", 422, OWNER, "synthetic check")
        reject(port, "agents:setSchedulePaused", 422, OWNER, "private-fixture", False)
        reject(port, "agents:reschedule", 422, OWNER, "private-fixture", {"spec": {"kind": "daily"}})
        seeded = catalog(port)
        assert seeded.keys() == STARTERS
        assert seeded["review-partner"]["maxRounds"] == 18 and "Code Review" in seeded["review-partner"]["prompt"]
        assert stat.S_IMODE(roster.stat().st_mode) == 0o700
        assert all(stat.S_IMODE(p.stat().st_mode) == 0o600 for p in roster.iterdir())

        reject(port, "agents:save", 422, OWNER, data | {"id": "../outside"})
        reject(port, "agents:save", 422, OWNER, data | {"name": ""})
        reject(port, "agents:save", 422, OWNER, data | {"prompt": "z" * 32769})
        created = bridge(port, "agents:save", OWNER, data | {"path": str(outside), "builtin": True, "apiKey": "sentinel-ignore"})
        assert {key: created[key] for key in data} == data
        assert created["path"] == str(target) and not created["builtin"] and len(created["revision"]) == 64
        assert stat.S_IMODE(target.stat().st_mode) == 0o600
        assert "max_rounds: 14" in target.read_text() and "sentinel-ignore" not in target.read_text()
        assert "Synthetic private sentinel" in outside.read_text()
        reject(port, "agents:save", 422, OWNER, data | {"name": "Duplicate"})
        updated = bridge(port, "agents:save", OWNER, created | {"name": "Changed fixture", "provider": None, "model": None})
        assert updated["revision"] != created["revision"] and updated["provider"] is None and updated["model"] is None
        assert "provider:" not in target.read_text() and "model:" not in target.read_text()
        reject(port, "agents:save", 422, OWNER, created | {"name": "Outdated"})
        reject(port, "agents:remove", 422, OWNER, created["id"], created["revision"])

        manual = roster / "manual.yml"
        put_private(manual, b'name: Private imported file\naccess: unknown\nmax_rounds: 6\nprompt: |\n  Block text.\n  Ends here.\n')
        (roster / "outside.yaml").symlink_to(outside)
        put_private(roster / "wrong.yaml", b'id: different\nname: Has an unsafe file association\n')
        put_private(roster / "duplicate.yaml", b'name: First\n')
        put_private(roster / "duplicate.yml", b'name: Second\n')
        put_private(roster / "public-agent.yaml", b'name: Public mode\n')
        (roster / "public-agent.yaml").chmod(0o644)
        assert catalog(port).keys() == STARTERS | {"manual", data["id"]}
        loaded = catalog(port)["manual"]
        assert (loaded["access"], loaded["maxRounds"], loaded["prompt"], loaded["path"]) == (
            "read", 6, "Block text.\nEnds here.\n", str(manual)
        )
        reject(port, "agents:save", 422, OWNER, data | {"id": "outside"})
        reject(port, "agents:remove", 422, OWNER, "outside", "0" * 64)
        assert "Synthetic private sentinel" in outside.read_text()
        assert bridge(port, "agents:remove", OWNER, "shell-runner", seeded["shell-runner"]["revision"]) is None
        assert not (roster / "shell-runner.yaml").exists()
        assert "shell-runner" not in catalog(port)

    launch = root / "second"
    with packaged_server(package, launch, setup(launch, profile), use_fixture_exchange=True) as port:
        restored = catalog(port)
        assert "shell-runner" not in restored
        assert restored[data["id"]] == updated
        assert restored["manual"] == loaded
        assert bridge(port, "agents:remove", OWNER, data["id"], updated["revision"]) is None
        assert data["id"] not in catalog(port) and not target.exists()


def test_legacy_marker(package, root):
    profile = private_dir(root / "legacy-profile")
    roster = private_dir(profile / "agents")
    put_private(roster / ".seeded", b"2026-11-21T12:34:56.000Z\n")
    put_private(roster / "review-partner.yaml", b'name: Private custom review profile\n')
    launch = root / "legacy"
    with packaged_server(package, launch, setup(launch, profile), use_fixture_exchange=True) as port:
        restored = catalog(port)
        assert restored.keys() == STARTERS - LEGACY_IDS
        assert restored["review-partner"]["name"] == "Private custom review profile"
        assert set((roster / ".seeded").read_text().splitlines()) == STARTERS


def test_legacy_import(package, root):
    profile = private_dir(root / "import-profile")
    roster = profile / "agents"
    launch = root / "legacy-import"
    original = """name: Migration fixture
provider: fixture-source
model: fixture/model
tags: [notes, review]
tools: [read_file]
max_rounds: 6
access: ask
prompt: |
  Preserve this line.
  And this one. Ω
apiKey: UNRELATED_SYNTHETIC_FIELD
"""
    with packaged_server(package, launch, setup(launch, profile), use_fixture_exchange=True) as port:
        channel = "agents:previewImport"
        reject(port, channel, 403, "0" * 48, "restored.yml", original)
        reject(port, channel, 422, OWNER, "restored.json", original)
        reject(port, channel, 422, OWNER, "restored.yaml", "{name: [")
        reject(port, channel, 422, OWNER, "restored.yaml", "id: '../outside'")
        reject(port, channel, 422, OWNER, "restored.yaml", "q" * 65537)
        preview = bridge(port, channel, OWNER, "restored.yml", original)
        assert preview == {
            "id": "restored", "name": "Migration fixture", "description": "",
            "provider": "fixture-source", "model": "fixture/model", "tags": ["notes", "review"],
            "tools": ["read_file"], "maxRounds": 6, "access": "ask",
            "prompt": "Preserve this line.\nAnd this one. Ω\n",
            "path": "", "builtin": False, "revision": "",
        }
        assert not roster.exists()
        saved = bridge(port, "agents:save", OWNER, preview)
        target = roster / "restored.yaml"
        assert stat.S_IMODE(target.stat().st_mode) == 0o600
        assert "UNRELATED_SYNTHETIC_FIELD" not in target.read_text()
        reject(port, "agents:save", 422, OWNER, preview)

        replacement = bridge(port, channel, OWNER, "export.yaml", "id: restored\nname: Replacement\nprompt: new")
        assert replacement["revision"] == saved["revision"] and replacement["access"] == "read"
        assert catalog(port)["restored"] == saved
        intervening = bridge(port, "agents:save", OWNER, saved | {"name": "Intervening edit"})
        reject(port, "agents:save", 422, OWNER, replacement)
        assert catalog(port)["restored"] == intervening
        refreshed = bridge(port, channel, OWNER, "export.yaml", "id: restored\nname: Replacement\nprompt: new")
        assert bridge(port, "agents:save", OWNER, refreshed)["name"] == "Replacement"
        assert bridge(port, "agents:tasks", OWNER) == []


if __name__ == "__main__":
    parser = ArgumentParser(description=__doc__)
    parser.add_argument("--package", type=Path, required=True)
    options = parser.parse_args()
    with TemporaryDirectory(prefix="antimatter-agent-roster-") as scratch:
        root = Path(scratch)
        package = options.package.resolve(strict=True)
        test_roster(package, root)
        test_legacy_marker(package, root)
        test_legacy_import(package, root)
    print("Packaged Agents preserved private YAML import, authority, stale-edit checks, and starter deletions across restart.")
