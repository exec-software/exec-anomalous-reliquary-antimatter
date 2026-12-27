#!/usr/bin/env python3
"""Qualify private model download locations with actual GTK and synthetic pinned TLS."""

import argparse
from concurrent.futures import ThreadPoolExecutor
from contextlib import contextmanager
import json
import os
from pathlib import Path
import stat
import subprocess
import tempfile
from threading import Event
import time

from beholdd_overlay import read_overlay
from catalog_downloads import CONTENT, FILENAME, METADATA_CONTENT, REVISION, choose, download_origin, find, state
from desktop_about_window import windows_named, xprop
from desktop_file_picker import dialog_named, select_path
from desktop_window_actions import authority, reject, until
from discover import bridge_error
from elf_package import DEFAULT_PACKAGE, bridge, launch, packaged_server, private_env, unused_port

TITLE = "Choose a folder for model downloads"
CHILD = "Antimatter Models"


@contextmanager
def desktop(package, root, env):
    port = unused_port()
    with launch([package / "antimatter"], root, env | {"ANTIMATTER_PORT": str(port)}) as (app, _):
        def main_owner():
            assert app.poll() is None, "The desktop launcher exited before the main window was authorized"
            return authority(Path(env["TMPDIR"]))

        # Allow the launcher's cold server startup plus the first WebView navigation.
        owner = until(main_owner, "main window authority", timeout=80)
        window = until(lambda: windows_named("Antimatter"), "main Antimatter window", timeout=20)[0]
        yield port, owner, window
        assert bridge(port, "desktop:window-action", "close", owner)["platform"] == "linux"
        assert app.wait(timeout=20) == 0


def picked(port, owner, receipt):
    def complete():
        answer = bridge(port, "hub:poll-root", owner, receipt)
        return answer if answer["done"] else None

    return until(complete, "model location chooser accepted or cancelled", timeout=20)["root"]


def choose_folder(path, window, *, title=TITLE):
    dialog = until(lambda: dialog_named(title), f"native folder chooser {title!r}", timeout=20)
    assert window in xprop("-id", hex(int(dialog)), "WM_TRANSIENT_FOR")
    subprocess.run(["xdotool", "windowactivate", "--sync", dialog], check=True, timeout=5)
    subprocess.run(["xsel", "--clipboard", "--input"], input=str(path), text=True, check=True, timeout=5)
    try:
        subprocess.run(["xdotool", "key", "--clearmodifiers", "--delay", "220", "ctrl+l", "ctrl+a", "ctrl+v"], check=True, timeout=5)
        # GTK appends and highlights a slash to a completed folder name.
        # Removing it submits the selected directory without opening its list.
        time.sleep(.5)
        subprocess.run(["xdotool", "key", "--delay", "20", "BackSpace", "Return"], check=True, timeout=5)
    finally:
        subprocess.run(["xsel", "--clipboard", "--clear"], check=True, timeout=5)


def select(port, owner, window, path):
    receipt = bridge(port, "hub:choose-root", owner)
    choose_folder(path, window)
    return picked(port, owner, receipt)


def root_state(port, owner):
    capability = bridge(port, "hub:state", owner)
    assert not capability["fixedRoot"]
    return capability["root"]


def metadata_choice(name):
    return {"repoId": "fixture/" + name, "revision": REVISION, "variantKey": FILENAME}


def assert_marker(marker, expected_root):
    record = json.loads(marker.read_bytes())
    details = expected_root.stat()
    assert record["rootPath"] == str(expected_root) and record["rootIdentity"] == f"{details.st_dev}:{details.st_ino}"
    assert stat.S_IMODE(marker.stat().st_mode) == 0o600


def assert_ready(port, identity, destination, contents=CONTENT):
    record = state(port, identity, "ready")
    path = destination / identity / FILENAME
    assert record["root"] == str(destination) and record["path"] == str(path)
    assert path.read_bytes() == contents and stat.S_IMODE(path.stat().st_mode) == 0o600


def assert_gguf_facts(port, identity, destination):
    record = find(port, identity, lambda item: item["architecture"] == "qwen3")
    assert record["modelName"] == "Verified local fixture" and record["contextLength"] == 32768
    assert record["fileType"] == 15
    assert_ready(port, identity, destination, METADATA_CONTENT)


def native_reply(runtime, receipt):
    for path in runtime.glob("antimatter-elf.*/folder-reply"):
        reply = json.loads(path.read_bytes())
        if reply["id"] == receipt:
            assert reply.get("kind") == "verified-directory" and reply.get("identity"), reply
            return reply
    return None


def verify(package, root, candidate_probe):
    trust = root / "trust"
    trust.mkdir()
    profile = root / "profile"
    old_parent = root / "Hugging Face fixture"
    new_parent = root / "library two"
    collision = root / "existing reservation"
    swapped = root / "swapped between picker and server"
    for directory in (old_parent, new_parent, collision, swapped):
        directory.mkdir(mode=0o755)
    old_root = old_parent / CHILD
    new_root = new_parent / CHILD
    cached = old_parent / "hub" / "models--fixture--untouched" / "blobs" / "cached"
    cached.parent.mkdir(parents=True)
    cached.write_bytes(b"preexisting cache")
    cached.chmod(0o644)
    (collision / CHILD).mkdir(mode=0o755)
    protected = collision / CHILD / "data"
    protected.write_bytes(b"existing external data")
    captured = Event()
    finish_metadata = Event()

    def before_metadata(name):
        if name == "Old":
            captured.set()
            assert finish_metadata.wait(8)

    with download_origin(trust, before_metadata=before_metadata, payloads={"TamperedFacts": METADATA_CONTENT}) as (
        upstream, _, requests, replies, transfer_started, transfer_release,
    ):
        replies.update({"Old": "wait", "New": "complete", "Cancelled": "drop", "InStaleRoot": "drop", "Default": "complete",
                        "TamperedFacts": "complete"})
        env = private_env(root / "native")
        env.update({key: os.environ[key] for key in ("DISPLAY", "XAUTHORITY", "DBUS_SESSION_BUS_ADDRESS") if key in os.environ})
        env.update({"GDK_BACKEND": "x11", "GTK_USE_PORTAL": "0", "GIO_USE_VFS": "local", "GSETTINGS_BACKEND": "memory",
                    "ANTIMATTER_TEST_CATALOG_PORT": str(upstream), "ANTIMATTER_CA_FILE": str(trust / "root.pem"),
                    "ANTIMATTER_STATE_DIR": str(profile), "HF_HOME": str(old_parent)})
        with packaged_server(package, root, env) as port:
            bridge(port, "setup:complete")
        default = profile / "model-downloads"
        with desktop(package, root, env) as (port, owner, window):
            workspace = bridge(port, "mcp:workspaceState")
            assert bridge(port, "hub:state")["fixedRoot"]
            assert root_state(port, owner)["path"] == str(default)
            reject(port, "hub:setRoot", 501, str(old_parent))
            reject(port, "hub:choose-root", 403, "x" * 48)
            reject(port, "hub:choose-root", 400, owner, str(old_parent))
            reject(port, "hub:default-root", 403, "x" * 48)
            receipt = bridge(port, "hub:choose-root", owner)
            reject(port, "hub:poll-root", 403, "x" * 48, receipt)
            reject(port, "hub:poll-root", 422, owner, str(old_parent))
            reject(port, "hub:default-root", 409, owner)
            select_path(TITLE, None, window)
            assert picked(port, owner, receipt) is None and not old_root.exists()
            reject(port, "hub:poll-root", 422, owner, receipt)
            conflict = bridge(port, "hub:choose-root", owner)
            choose_folder(collision, window)
            runtime = Path(env["TMPDIR"])
            assert until(lambda: native_reply(runtime, conflict), "collision chooser response")["path"] == str(collision)
            bridge_error(port, "hub:poll-root", "already contains an Antimatter Models entry", owner, conflict)
            assert protected.read_bytes() == b"existing external data" and stat.S_IMODE(protected.parent.stat().st_mode) == 0o755
            swap_receipt = bridge(port, "hub:choose-root", owner)
            choose_folder(swapped, window)
            assert until(lambda: native_reply(runtime, swap_receipt), "GTK recorded the directory identity")["path"] == str(swapped)
            moved = root / "moved after selection"
            swapped.rename(moved)
            swapped.mkdir()
            bridge_error(port, "hub:poll-root", "selected folder changed", owner, swap_receipt)
            assert not (moved / CHILD).exists() and not (swapped / CHILD).exists()
            assert select(port, owner, window, old_parent)["path"] == str(old_root)
            assert stat.S_IMODE(old_root.stat().st_mode) == 0o700
            assert bridge(port, "mcp:workspaceState") == workspace
            facts = choose(port, "Facts")
            damaged = choose(port, "TamperedFacts")
            assert_gguf_facts(port, facts, old_root)
            assert_gguf_facts(port, damaged, old_root)

            # Hold the metadata response while the user changes the preference.
            with ThreadPoolExecutor(max_workers=1) as executor:
                before_change = executor.submit(choose, port, "Old")
                try:
                    assert captured.wait(5)
                    assert select(port, owner, window, new_parent)["path"] == str(new_root)
                finally:
                    finish_metadata.set()
                old = before_change.result(timeout=15)
            assert transfer_started.wait(10)
            find(port, old, lambda item: item["bytesDone"] > 0)
            bridge(port, "hub:pause", old)
            assert state(port, old, "paused")["root"] == str(old_root)
            transfer_release.set()
            assert_marker(default / f"{old}.json", old_root)
            assert not list(old_root.glob("*.json"))

            new = choose(port, "New")
            assert_ready(port, new, new_root)
            assert_marker(default / f"{new}.json", new_root)
            cancelled = choose(port, "Cancelled")
            assert state(port, cancelled, "failed")["root"] == str(new_root)
            partial = new_root / cancelled / (FILENAME + ".incomplete")
            assert partial.exists()
            bridge(port, "hub:cancel", cancelled)
            assert not partial.exists() and not (default / f"{cancelled}.json").exists()
            stale = choose(port, "InStaleRoot")
            assert state(port, stale, "failed")["root"] == str(new_root)

        damaged_path = old_root / damaged / FILENAME
        damaged_path.write_bytes(METADATA_CONTENT[:-1] + bytes([METADATA_CONTENT[-1] ^ 1]))
        damaged_marker = default / f"{damaged}.json"
        assert json.loads(damaged_marker.read_bytes())["modelFacts"]["architecture"] == "qwen3"

        with desktop(package, root, env) as (port, owner, window):
            assert root_state(port, owner)["path"] == str(new_root)
            assert_ready(port, new, new_root)
            assert_gguf_facts(port, facts, old_root)
            assert state(port, damaged, "ready")["architecture"] is None
            until(lambda: json.loads(damaged_marker.read_bytes())["modelFacts"]["architecture"] is None,
                  "persists the result of rehashing the modified local GGUF")
            # Substituting an owner-only new inode still invalidates the stored destination.
            saved_root = new_parent / "previous models"
            new_root.rename(saved_root)
            new_root.mkdir(mode=0o700)
            sentinel = new_root / "keep"
            sentinel.write_bytes(b"user data in a replacement directory")
            assert "changed" in root_state(port, owner)["error"]
            count = len(requests)
            bridge_error(port, "hub:download", "changed", metadata_choice("Default"))
            bridge(port, "hub:resume", stale)
            assert "changed" in find(port, stale, lambda item: item["state"] == "failed")["error"]
            assert len(requests) == count and list(new_root.iterdir()) == [sentinel]
            assert (saved_root / stale / (FILENAME + ".incomplete")).exists()
            assert root_state(port, owner)["path"] == str(new_root)

            restored = bridge(port, "hub:default-root", owner)
            assert restored["isDefault"] and restored["path"] == str(default)
            # A known prior root may be selected again without creating or chmod'ing it.
            assert select(port, owner, window, old_parent)["path"] == str(old_root)
            assert bridge(port, "hub:default-root", owner)["isDefault"]
            bridge(port, "hub:resume", old)
            assert_ready(port, old, old_root)
            ordinary = choose(port, "Default")
            assert_ready(port, ordinary, default)
            assert not (default / old).exists() and not (default / new).exists()
        marker = default / f"{ordinary}.json"
        legacy = json.loads(marker.read_bytes())
        legacy["version"] = 1
        del legacy["rootPath"], legacy["rootIdentity"]
        marker.write_text(json.dumps(legacy))
        with desktop(package, root, env) as (port, owner, _):
            assert root_state(port, owner)["path"] == str(default)
            assert_ready(port, old, old_root)
            assert_ready(port, ordinary, default)
            assert_gguf_facts(port, facts, old_root)
        if candidate_probe:
            base = profile / "fixture-beholdd.yaml"
            base.write_text("models: []\n", encoding="utf-8")
            base.chmod(0o600)
            run = subprocess.run([package / "bin/nilinterpreter", "--no-ai", candidate_probe, "--", profile, base.name,
                                  facts, str(upstream), trust / "root.pem"], check=True, capture_output=True, text=True, timeout=20)
            generated = read_overlay(run.stdout)
            assert [entry["path"] for entry in generated["models"]] == [str(old_root / facts / FILENAME)]
        assert cached.read_bytes() == b"preexisting cache" and stat.S_IMODE(cached.stat().st_mode) == 0o644
        assert stat.S_IMODE(old_parent.stat().st_mode) == 0o755
        assert sentinel.read_bytes() == b"user data in a replacement directory"


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--package", type=Path, default=DEFAULT_PACKAGE)
    parser.add_argument("--window-manager", type=Path, required=True)
    parser.add_argument("--candidate-probe", type=Path, help="Compiled tests/catalog_download_candidates.matrix")
    args = parser.parse_args()
    if not os.environ.get("DISPLAY") or not os.environ.get("DBUS_SESSION_BUS_ADDRESS"):
        parser.error("Use an isolated X11 display and a private D-Bus session.")
    with tempfile.TemporaryDirectory(prefix="antimatter-model-location-") as directory:
        manager = subprocess.Popen([args.window_manager], stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
        try:
            until(lambda: "window id" in xprop("-root", "_NET_SUPPORTING_WM_CHECK"), "X11 window manager")
            verify(args.package.resolve(), Path(directory), args.candidate_probe)
        finally:
            manager.terminate()
            manager.wait(timeout=5)
    print("GTK location selection, frozen destinations, restart, GGUF reverification, and cache isolation passed.")
    if args.candidate_probe:
        print("Beholdd generated its candidate path from the verified historical root and excluded the modified GGUF.")


if __name__ == "__main__":
    main()
