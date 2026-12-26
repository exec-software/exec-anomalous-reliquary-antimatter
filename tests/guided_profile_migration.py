#!/usr/bin/env python3
"""Verify desktop-guided migration against a synthetic Antimatter profile."""

from argparse import ArgumentParser
import json
from pathlib import Path
import shutil
import subprocess
from tempfile import TemporaryDirectory
from uuid import uuid4

from agent_tasks import application
from elf_package import bridge
from movie_media import private_dir, put_private
from movie_workbench import OWNER
from remote_desktop_view import chromium, wait_for
from sidebar_v55_migration import originals
from v55_source_import import fixture_source, LEGACY_PLAIN


def save(path, value):
    put_private(path, json.dumps(value).encode())


def fixture(room):
    old = private_dir(room / "Previous Antimatter")
    roster = private_dir(old / "agents")
    conversations, sidebar = originals()
    conversations["drafts"] = {"linked": {"text": "An unsent synthetic draft"}}
    save(old / "conversations.json", conversations)
    save(old / "sidebar.json", sidebar)
    source = fixture_source("fixture", "https://example.invalid/v1", "openai", "openai-chat",
                            [{"id": "demo", "name": "Fixture model", "manuallyDeclared": True}])
    save(old / "sources.json", {"version": 1, "sources": [source | {"apiKeyPlain": LEGACY_PLAIN}]})
    save(old / "prompt-library.json", {"version": 1, "revision": 1, "entries": [{
        "id": "0f7cd521-5a25-7750-9084-235650352000", "title": "Fixture prompt", "body": "Use {{topic}}.", "variables": {"topic": "example"},
        "createdAt": 42, "updatedAt": 42,
    }]})
    save(old / "appearance.json", {"version": 1, "theme": "light"})
    save(old / "desktop.json", {"version": 1, "alwaysOnTop": True})
    save(old / "user.json", {"version": 1, "name": "Fixture person", "about": "Synthetic profile"})
    save(old / "setup.json", {"version": 1, "assistant": {"name": "Fixture assistant", "personality": "Answer succinctly."}})
    save(old / "notifications.json", {"version": 1, "desktop": False, "sound": False, "soundId": "custom",
                                      "customSound": {"path": "/unapproved-sound.wav"}, "volume": 0.45})
    save(old / "vault.json", {"key": LEGACY_PLAIN})
    put_private(roster / "fixture-agent.yml", b"name: Fixture Agent\nprompt: Return a synthetic report.\n")
    (roster / "secret-alias.yml").symlink_to(old / "vault.json")
    return old


def finish_chooser(exchange, selected):
    picker = exchange / "folder-request"
    wait_for(picker.is_file, "the native profile folder request", timeout=25)
    receipt = json.loads(picker.read_bytes())["id"]
    info = selected.stat()
    reply = exchange / "fixture-folder-reply"
    save(reply, {"id": receipt, "kind": "verified-directory", "path": str(selected),
                 "identity": f"{info.st_dev}:{info.st_ino}", "error": ""})
    reply.replace(exchange / "folder-reply")
    return receipt


def verify(package, room, browser, renderer):
    profile = private_dir(room / "new-profile")
    old = fixture(room)
    original_data = {path: path.read_bytes() for path in old.iterdir() if path.is_file()}
    run = room / "run"
    env = {"ANTIMATTER_RENDERER_DIR": str(renderer)} if renderer else {}
    with application(package, run, profile, extra_env=env) as (port, _):
        exchange = run / "exchange"
        channel = "profile-migration:"
        page = str(uuid4())
        assert bridge(port, "chat:renderer-ready", OWNER, page)
        bridge(port, channel + "choose", "foreign-owner", page, status=403)
        bridge(port, channel + "choose", OWNER, page)
        same_profile = finish_chooser(exchange, profile)
        bridge(port, channel + "poll", OWNER, page, same_profile, status=422)
        receipt = bridge(port, channel + "choose", OWNER, page)
        assert finish_chooser(exchange, old) == receipt
        selected = bridge(port, channel + "poll", OWNER, page, receipt)["selection"]
        assert selected["folderName"] == old.name and "vault" not in selected["available"]
        bridge(port, channel + "settings", OWNER, page, receipt, "vault", status=422)
        bridge(port, channel + "settings", OWNER, str(uuid4()), receipt, "person", status=403)
        assert bridge(port, channel + "agents", OWNER, page, receipt) == ["fixture-agent.yml"]
        bridge(port, channel + "agent", OWNER, page, receipt, "secret-alias.yml", status=422)
        bridge(port, channel + "sidebar", OWNER, page, receipt, "other-batch", status=422)
        moved = old.with_name("Replaced folder")
        old.rename(moved)
        old.mkdir(mode=0o700)
        save(old / "user.json", {"version": 1, "name": "Replacement after approval"})
        bridge(port, channel + "settings", OWNER, page, receipt, "person", status=422)
        shutil.rmtree(old)
        moved.rename(old)
        assert bridge(port, channel + "discard", OWNER, page, receipt)
        bridge(port, channel + "settings", OWNER, page, receipt, "person", status=422)
        (exchange / "folder-request").unlink(missing_ok=True)

        with chromium(room, browser) as debug, subprocess.Popen([
            "node", Path(__file__).with_suffix(".mjs"), debug, f"http://127.0.0.1:{port}/", OWNER,
        ]) as client:
            try:
                finish_chooser(exchange, old)
                assert client.wait(timeout=70) == 0
            finally:
                if client.poll() is None:
                    client.kill()

        restored = bridge(port, "conversations:load")
        selected_chat, = (chat for chat in restored["threads"] if chat.get("importedFrom", {}).get("source") == "antimatter")
        assert selected_chat["title"] == "Explicit v55 placement"
        assert restored["drafts"][selected_chat["id"]]["text"] == "An unsent synthetic draft"
        assert len(restored["pinned"]) == 1
        assert any(group["name"] == "V55 child" for group in bridge(port, "sidebar:load")["projects"])
        assert bridge(port, "user:get")["name"] == "Fixture person"
        assert bridge(port, "appearance:get")["theme"] == "light"
        assert bridge(port, "desktop:get")["alwaysOnTop"]
        assert bridge(port, "setup:get")["assistant"]["name"] == "Fixture assistant"
        notifications = bridge(port, "notifications:get")
        assert notifications["volume"] == 0.45 and notifications["customSound"] is None
        prompts = bridge(port, "prompt-library:get")["entries"]
        assert prompts[0]["body"] == "Use {{topic}}." and prompts[0]["variables"] == {"topic": "example"}
        assert any(agent["id"] == "fixture-agent" for agent in bridge(port, "agents:list", OWNER))
        stored = (profile / "local-providers.json").read_text()
        assert "example.invalid" in stored and LEGACY_PLAIN not in stored
        assert {path: path.read_bytes() for path in original_data} == original_data


if __name__ == "__main__":
    parser = ArgumentParser(description=__doc__)
    parser.add_argument("--package", type=lambda value: Path(value).resolve(strict=True), required=True)
    parser.add_argument("--browser", type=shutil.which, required=True)
    parser.add_argument("--renderer", type=lambda value: Path(value).resolve(strict=True))
    args = parser.parse_args()
    with TemporaryDirectory(prefix="am-guided-profile-migration-") as temporary:
        verify(args.package, Path(temporary), args.browser, args.renderer)
    print("Verified profile-folder review, selected imports, and original files preserved.")
