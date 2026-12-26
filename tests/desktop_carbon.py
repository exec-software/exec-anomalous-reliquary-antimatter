#!/usr/bin/env python3
"""Use the packaged Carbon badge and GTK Save As inside a private X11 session."""

import argparse
from hashlib import sha256
import json
import os
from pathlib import Path
import stat
import subprocess
import tempfile
import time

from desktop_about_window import windows_named, xprop
from desktop_client_chrome import geometry
from desktop_file_picker import dialog_named, select_path
from desktop_snitch_records import activate, click, copy_contains
from desktop_window_actions import authority, until
from elf_package import DEFAULT_PACKAGE, bridge, launch, packaged_server, private_env, require_port_closed, unused_port

THREAD = "carbon-native-fixture"
PROMPT = "Private synthetic prompt that should never appear in exported Carbon."
TITLE = "Export Carbon"


def start_export(window):
    activate(window)
    x, y, _, _ = geometry(window)
    click(x + 720, y + 56)
    subprocess.run(["xdotool", "key", "--clearmodifiers", "shift+Return"], check=True, timeout=5)


def seed(bundle, root, env, profile):
    with packaged_server(bundle, root, env) as port:
        bridge(port, "setup:complete")
        bridge(port, "conversations:save", {
            "version": 1,
            "activeThreadId": THREAD,
            "threads": [{
                "id": THREAD, "title": "Native Carbon fixture", "createdAt": 1,
                "messages": [{"id": "private-message", "role": "user", "content": PROMPT}],
            }],
        })
    filename = profile / f"carbon-{sha256(THREAD.encode()).hexdigest()}.json"
    ledger = {"version": 1, "events": [
        [1, 1767225600000, "admitted", 1, "openai-chat", 0, "loopback HTTP"],
        [1, 1767225600100, "provider-opened", 1, "", 0, ""],
        [1, 1767225600200, "provider-response", 1, "", 200, ""],
        [1, 1767225600300, "finished", 1, "", 0, "complete"],
    ]}
    with os.fdopen(os.open(filename, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600), "w", encoding="utf-8") as stream:
        json.dump(ledger, stream)


def verify(bundle, window_manager, root):
    display = {key: os.environ[key] for key in (
        "DISPLAY", "XAUTHORITY", "DBUS_SESSION_BUS_ADDRESS", "LD_LIBRARY_PATH", "XDG_DATA_DIRS",
    ) if key in os.environ}
    profile = root / "profile"
    env = private_env(root / "native") | display | {
        "ANTIMATTER_STATE_DIR": str(profile), "GDK_BACKEND": "x11", "GTK_USE_PORTAL": "0",
        "GIO_USE_VFS": "local", "GSETTINGS_BACKEND": "memory",
    }
    seed(bundle, root, env, profile)
    manager = subprocess.Popen([window_manager], env=private_env(root / "manager") | display,
                               stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
    try:
        until(lambda: "window id" in xprop("-root", "_NET_SUPPORTING_WM_CHECK"), "private X11 window manager")
        port = unused_port()
        with launch([bundle / "antimatter"], root, env | {"ANTIMATTER_PORT": str(port)}) as (app, _log):
            token = until(lambda: authority(Path(env["TMPDIR"])), "native main renderer authority")
            parent = until(lambda: windows_named("Antimatter"), "native main window")[0]
            until(lambda: bridge(port, "desktop:window-state", token).get("windowActions"), "native window ready")
            activate(parent)
            until(lambda: copy_contains("Native Carbon fixture"), "synthetic conversation rendered")

            start_export(parent)
            select_path(TITLE, None, parent)
            until(lambda: not dialog_named(TITLE), "cancelled Carbon Save As closed")
            assert not list(root.rglob("*.md")), "Cancelling Carbon export produced a file"
            # The bridge polls the GTK reply asynchronously before releasing the button.
            time.sleep(.4)

            destination = root / "native chat activity.md"
            start_export(parent)
            select_path(TITLE, destination, parent)
            until(destination.is_file, "native Carbon Save As did not create the selected file")
            assert stat.S_IMODE(destination.stat().st_mode) == 0o600
            document = destination.read_text(encoding="utf-8")
            assert document.startswith("# Carbon\n") and "## Turn 1" in document
            assert "Received provider HTTP 200" in document and "Turn complete" in document
            assert PROMPT not in document
            assert bridge(port, "desktop:window-action", "close", token)["platform"] == "linux"
            assert app.wait(timeout=12) == 0
        require_port_closed(port)
    finally:
        manager.terminate()
        manager.wait(timeout=5)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--package", type=Path, default=DEFAULT_PACKAGE)
    parser.add_argument("--window-manager", type=Path, required=True)
    args = parser.parse_args()
    if not (os.environ.get("DISPLAY") and os.environ.get("DBUS_SESSION_BUS_ADDRESS")):
        parser.error("Run with a private X11 display and D-Bus session.")
    with tempfile.TemporaryDirectory(prefix="antimatter-native-carbon-") as scratch:
        verify(args.package.resolve(), args.window_manager.resolve(), Path(scratch))
    print("Packaged Carbon badge keyboard shortcut, native Save As cancellation, Markdown, and mode 0600 passed.")


if __name__ == "__main__":
    main()
