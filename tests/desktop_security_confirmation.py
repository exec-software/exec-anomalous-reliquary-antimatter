#!/usr/bin/env python3
"""Verify keyboard removal keeps its focus across native Security history refreshes."""

from argparse import ArgumentParser
import os
from pathlib import Path
from secrets import token_hex
import subprocess
from tempfile import TemporaryDirectory
import time

from desktop_about_window import windows_named, xprop
from desktop_client_chrome import geometry, mouse
from desktop_snitch_records import activate, click, copy_contains
from desktop_tray import private_bus
from desktop_window_actions import authority, until
from elf_package import bridge, launch, packaged_server, private_env, require_port_closed, unused_port
from security_scan import bind, result, start, write_private


TITLE = "Remove this report?"
THREAD = "security-confirmation"


def verify(bundle, root, address):
    workspace = root / "workspace"
    workspace.mkdir(mode=0o700)
    sample = workspace / "fixture.txt"
    text = "ghp_" + "J" * 24 + "\n"
    write_private(sample, text)
    exchange = root / "fixture-exchange"
    exchange.mkdir(mode=0o700)
    seed_owner = token_hex(24)
    write_private(exchange / "window-authority", seed_owner)
    env = private_env(root / "native") | {
        "DISPLAY": os.environ["DISPLAY"], "XAUTHORITY": os.environ["XAUTHORITY"],
        "DBUS_SESSION_BUS_ADDRESS": address, "ANTIMATTER_STATE_DIR": str(root / "profile"),
        "GDK_BACKEND": "x11", "GTK_USE_PORTAL": "0", "GIO_USE_VFS": "local", "GSETTINGS_BACKEND": "memory",
    }
    with packaged_server(bundle, root, env | {"ANTIMATTER_FOLDER_EXCHANGE": str(exchange)}, use_fixture_exchange=True) as port:
        bridge(port, "setup:complete")
        assert bridge(port, "desktop:update", {"windowStyle": "custom"}, seed_owner)["windowStyle"] == "custom"
        bridge(port, "conversations:save", {"version": 1, "activeThreadId": THREAD,
               "threads": [{"id": THREAD, "title": "Confirmation fixture", "createdAt": 1, "messages": []}]})
        bind(port, exchange, THREAD, workspace)
        report = result(port, THREAD, start(port, THREAD, seed_owner), seed_owner)
        assert len(report["findings"]) == 1

    port = unused_port()
    with launch([bundle / "antimatter"], root, env | {"ANTIMATTER_PORT": str(port)}) as (app, _):
        owner = until(lambda: authority(Path(env["TMPDIR"])), "native window authority")
        window, = until(lambda: windows_named("Antimatter"), "native main window")
        until(lambda: bridge(port, "desktop:window-state", owner).get("customChrome"), "fixture client title bar")
        activate(window)
        until(lambda: copy_contains("Confirmation fixture"), "the seeded chat rendered")
        x, y, width, _ = geometry(window)
        click(x + 90, y + 450)
        until(lambda: copy_contains("GitHub token"), "the seeded Security report rendered")

        def reports():
            return bridge(port, "security:list", THREAD, owner)["reports"]

        def open_removal():
            click(x + width - 120, y + 319)
            until(lambda: copy_contains(TITLE), "the native Remove report confirmation opened")

        open_removal()
        mouse("key", "Return")
        until(lambda: not copy_contains(TITLE), "initial Enter cancelled report removal")
        assert reports() == [report]
        print("Initial Cancel focus preserved the report.", flush=True)

        open_removal()
        mouse("key", "Tab")
        # The next control is Remove report. Leave it focused through at
        # least two 2.5-second refresh intervals before pressing Enter.
        time.sleep(5.3)
        mouse("key", "Return")
        until(lambda: not copy_contains(TITLE), "the deliberate keyboard choice completed")
        try:
            until(lambda: reports() == [], "the focused Remove action deleted the saved report", timeout=5)
        except AssertionError as error:
            assert reports() == [report]
            raise AssertionError("The confirmation closed after Enter, but the same report is still stored.") from error
        until(lambda: copy_contains("No saved scans for this project."), "the refreshed history showed the empty state")
        assert sample.read_text() == text
        assert bridge(port, "desktop:window-action", "close", owner)["platform"] == "linux"
        assert app.wait(timeout=12) == 0
    require_port_closed(port)


def main():
    parser = ArgumentParser(description=__doc__)
    parser.add_argument("--package", type=Path, required=True)
    parser.add_argument("--window-manager", type=Path, required=True)
    options = parser.parse_args()
    if not os.environ.get("DISPLAY") or "window id" in xprop("-root", "_NET_SUPPORTING_WM_CHECK"):
        parser.error("Use an isolated Xvfb display without a window manager.")
    with TemporaryDirectory(prefix="am-confirmation-") as directory:
        root = Path(directory)
        with private_bus(root) as address:
            env = private_env(root / "manager") | {
                "DISPLAY": os.environ["DISPLAY"], "XAUTHORITY": os.environ["XAUTHORITY"],
                "DBUS_SESSION_BUS_ADDRESS": address,
            }
            manager = subprocess.Popen([options.window_manager], env=env, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
            try:
                until(lambda: "window id" in xprop("-root", "_NET_SUPPORTING_WM_CHECK"), "private X11 window manager")
                verify(options.package.resolve(strict=True), root, address)
            finally:
                manager.terminate()
                manager.wait(timeout=5)
    print("Native Security kept deliberate keyboard confirmation through history refreshes.")


if __name__ == "__main__":
    main()
