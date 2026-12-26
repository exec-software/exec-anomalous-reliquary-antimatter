#!/usr/bin/env python3
"""Verify v55 settings imports in a disposable profile."""

from argparse import ArgumentParser
import json
from pathlib import Path
import shutil
import subprocess
from tempfile import TemporaryDirectory

from agent_tasks import application
from elf_package import HOST, bridge
from movie_media import private_dir, put_private
from movie_workbench import OWNER
from remote_desktop_view import chromium

ROOT = Path(__file__).resolve().parents[1]
CHANNEL = "desktop:import-v55"
HOTKEYS = {"newChat": "Mod+Shift+N", "searchChats": "Mod+Shift+K", "settings": "F8",
           "toggleSidebar": "Mod+B", "terminal": "Ctrl+`", "sendMessage": "Ctrl+Enter"}
LEGACY = {"version": 1, "windowStyle": "custom", "alwaysOnTop": True, "sendClickModifier": "alt", "hotkeys": HOTKEYS,
          "doomEnabled": True, "macroPadEnabled": False, "toolVisibility": {"terminal": False}, "replyMacros": [],
          "credential": "synthetic-must-not-persist"}
LEGACY_APPEARANCE = {
    "version": 1, "theme": "light", "themePreset": "github", "secondaryAccent": "#ABCDEF",
    "autoTheme": False, "autoLightFrom": "08:15",
    "fonts": {"ui": {"family": "DejaVu Sans", "size": 14}, "chat": {"family": "DejaVu Sans", "size": 17},
              "mono": {"family": "DejaVu Sans Mono", "size": 13}},
    "providerToken": "synthetic-must-not-send",
}


def verify(args, room):
    profile = private_dir(room / "profile")
    source = room / "desktop.json"
    put_private(source, json.dumps(LEGACY).encode())
    original = source.read_bytes()
    app_root = room / "initial"
    path = profile / "desktop.json"
    window = app_root / "exchange/window-preference"
    with application(args.package, app_root, profile) as (port, _):
        current = bridge(port, "desktop:update", {
            "macroPadEnabled": True, "doomEnabled": False, "toolVisibility": {"terminal": True},
            "replyMacros": [{"id": "existing", "title": "Local", "text": "Existing Next reply"}],
        }, OWNER)
        snapshot = path.read_bytes()
        bridge(port, CHANNEL, LEGACY, "f" * 48, status=403)
        for invalid in (
            {"version": 2, "hotkeys": HOTKEYS},
            {"version": 1, "credential": "synthetic-unsupported"},
            LEGACY | {"hotkeys": HOTKEYS | {"newChat": "Ctrl+Enter"}},
            LEGACY | {"alwaysOnTop": None},
        ):
            bridge(port, CHANNEL, invalid, OWNER, status=422)
            assert path.read_bytes() == snapshot and not window.exists()
        if args.browser:
            bridge(port, "setup:complete")
            appearance = room / "appearance.json"
            invalid_appearance = room / "invalid-appearance.json"
            put_private(appearance, json.dumps(LEGACY_APPEARANCE).encode())
            put_private(invalid_appearance, json.dumps(LEGACY_APPEARANCE | {"secondaryAccent": "url(invalid)"}).encode())
            original_appearance = appearance.read_bytes()
            before_appearance = bridge(port, "appearance:update", {"promptDock": False, "autoDarkFrom": "19:40"})
            appearance_patch = {key: value for key, value in LEGACY_APPEARANCE.items()
                                if key not in ("version", "providerToken")}
            appearance_patch["secondaryAccent"] = "#abcdef"
            person = profile / "user.json"
            existing_person = {"name": "Next profile", "pronouns": "they/them", "about": "Before import", "updatedAt": 10,
                               "localPreference": "keep this Next-only field"}
            put_private(person, json.dumps(existing_person).encode())
            valid_profile = room / "user.json"
            profile_fixture = {"version": 1, "name": "Zoë 🐚", "about": "First line\r\nSecond line", "updatedAt": 20,
                               "providerToken": "synthetic-must-not-send", "localPreference": "do not import"}
            put_private(valid_profile, json.dumps(profile_fixture).encode())
            profile_snapshot = valid_profile.read_bytes()
            clear_profile = room / "clear-pronouns.json"
            put_private(clear_profile, b'{"version":1,"pronouns":""}')
            rejected_profiles = {
                "invalid-profile.json": (json.dumps(profile_fixture | {"pronouns": 3}).encode(), "must be valid text"),
                "invalid-version.json": (b'{"version":2,"name":"Unsupported"}', "Choose a version 1 user.json"),
                "invalid-encoding.json": (b'\xff', "is unreadable"),
                "too-large.json": (b" " * 32_769, "exceeds 32 KiB"),
                "empty-profile.json": (b'{"version":1,"providerToken":"discard"}', "has no profile fields to import"),
            }
            for name, (data, _) in rejected_profiles.items():
                put_private(room / name, data)
            rejections = json.dumps([[str(room / name), message] for name, (_, message) in rejected_profiles.items()])
            with chromium(room, args.browser) as address:
                subprocess.run(["node", ROOT / "tests/desktop_v55_migration.mjs", address, f"http://{HOST}:{port}/",
                                source, OWNER, appearance, invalid_appearance, valid_profile, clear_profile, rejections],
                               check=True, timeout=60)
            imported_person = bridge(port, "user:get")
            assert imported_person == existing_person | {"name": "Zoë 🐚", "pronouns": "", "about": "First line\nSecond line",
                                                         "updatedAt": imported_person["updatedAt"]}
            assert imported_person["updatedAt"] > 20
            assert json.loads(person.read_bytes()) == imported_person and person.stat().st_mode & 0o777 == 0o600
            assert valid_profile.read_bytes() == profile_snapshot
            assert bridge(port, "appearance:get") == before_appearance | appearance_patch
            assert appearance.read_bytes() == original_appearance
            assert "providerToken" not in json.loads((profile / "appearance.json").read_bytes())
            assert (profile / "appearance.json").stat().st_mode & 0o777 == 0o600
        else:
            bridge(port, CHANNEL, LEGACY, OWNER)
        saved = bridge(port, "desktop:get")
        assert saved == current | {key: LEGACY[key] for key in ("windowStyle", "alwaysOnTop", "sendClickModifier", "hotkeys")}
        assert json.loads(path.read_bytes()) == {"version": 1} | saved
        assert path.stat().st_mode & 0o777 == 0o600 and window.read_text().startswith("true:")
        snapshot = path.read_bytes()
        bridge(port, CHANNEL, LEGACY, OWNER)
        assert path.read_bytes() == snapshot and source.read_bytes() == original
    with application(args.package, room / "restart", profile) as (port, _):
        assert bridge(port, "desktop:get") == saved
        assert bridge(port, CHANNEL, {"version": 1, "sendClickModifier": "shift"}, OWNER) == saved | {"sendClickModifier": "shift"}
        if args.browser:
            assert bridge(port, "appearance:get") == before_appearance | appearance_patch
            assert bridge(port, "user:get") == imported_person


if __name__ == "__main__":
    parser = ArgumentParser(description=__doc__)
    parser.add_argument("--package", required=True, type=lambda path: Path(path).resolve(strict=True))
    parser.add_argument("--browser", type=shutil.which)
    arguments = parser.parse_args()
    with TemporaryDirectory(prefix="am-v55-desktop-") as temporary:
        verify(arguments, Path(temporary))
    print("Verified v55 preference import, validation, native preference delivery, and restart persistence.")
