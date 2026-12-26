#!/usr/bin/env python3
"""Queue and stop a fix from a native Snitch window in a disposable profile."""

import argparse
import os
from pathlib import Path
import shutil
import subprocess
import tempfile

from desktop_about_window import windows_named, xprop
from desktop_client_chrome import geometry
from desktop_detached_panels import TITLE, panel_authority, window_request
from desktop_snitch_records import ISSUE_PANEL, PIPELINE_PANEL, activate, click, copy_contains
from desktop_snitch_writes import document
from desktop_window_actions import authority, reject, until
from elf_package import DEFAULT_PACKAGE, bridge, launch, packaged_server, private_env, require_port_closed, unused_port


ITEM_TITLE = "Local queue fixture for native Snitch"
BOUNDS = {"x": 155, "y": 130, "width": 570, "height": 530}


def open_detail(port, main, exchange, *, only_open=True):
    assert window_request(port, "create", ISSUE_PANEL, main, BOUNDS)["toolWindowId"] == ISSUE_PANEL
    window = until(lambda: windows_named(TITLE), "native Snitch items window")[0]
    child = until(lambda: panel_authority(exchange, ISSUE_PANEL), "native Snitch items authority")
    x, y, _, _ = until(lambda: geometry(window) if geometry(window) == tuple(BOUNDS.values()) else None,
                       "Snitch window placed")
    activate(window)
    if not only_open:
        until(lambda: copy_contains("Nothing here."), "the open list excluded the resolved item")
        click(x + 53, y + 96)
    until(lambda: copy_contains(ITEM_TITLE), "Local Snitch list populated")
    click(x + 108, y + 184)
    until(lambda: copy_contains("TITLE"), "opened native item detail")
    return window, child, x, y


def dismiss(port, token, child, window):
    assert window_request(port, "close", ISSUE_PANEL, token)["toolWindowId"] == ISSUE_PANEL
    until(lambda: window not in windows_named(TITLE), "dismissed Snitch items window")
    reject(port, "snitch:local-documents", 403, "issue", child)


def quit_app(app, port, main):
    until(lambda: bridge(port, "desktop:window-state", main).get("windowActions"), "native window ready")
    assert bridge(port, "desktop:window-action", "close", main)["platform"] == "linux"
    assert app.wait(timeout=15) == 0
    require_port_closed(port)


def verify(bundle, root):
    port = unused_port()
    env = private_env(root / "native")
    env.update({key: os.environ[key] for key in ("DISPLAY", "XAUTHORITY", "DBUS_SESSION_BUS_ADDRESS") if key in os.environ})
    env.update({"ANTIMATTER_PORT": str(port), "GDK_BACKEND": "x11"})
    exchange = Path(env["TMPDIR"])
    profile = Path(env["XDG_DATA_HOME"]) / "antimatter-next"
    with packaged_server(bundle, root, env) as setup_port:
        assert not bridge(setup_port, "setup:complete")["showOnStartup"]

    with launch([bundle / "antimatter"], root, env) as (app, _):
        main = until(lambda: authority(exchange), "trusted desktop authority")
        identifier = bridge(port, "snitch:local-add", "issue", {"title": ITEM_TITLE, "description": "Keep this text."}, main)
        path = profile / "snitch-local" / "issues" / f"{identifier}.md"
        original = path.read_bytes().replace(b"\n---\n", b"\nprivate_extra: preserve\n---\n", 1).replace(b"\n", b"\r\n")
        path.write_bytes(original)
        body = original.split(b"\r\n---\r\n", 1)[1]
        first = document(port, main)
        args = (port, "snitch:local-pipeline", 422, "issue", identifier, first["revision"])
        reject(*args, "fixing", main)
        reject(*args, "stop", main)
        reject(port, "snitch:local-pipeline", 403, "issue", identifier, first["revision"], "queue", "a" * 48)
        reject(port, "snitch:local-pipeline", 422, "issue", "../" + identifier, first["revision"], "queue", main)
        reject(port, "snitch:local-pipeline", 422, "request", identifier, first["revision"], "queue", main)
        assert path.read_bytes() == original

        window, child, x, y = open_detail(port, main, exchange)
        until(lambda: copy_contains("Queue fix"), "the local queue affordance rendered")
        click(x + 46, y + 129)
        queued = until(lambda: document(port, main) if b"pipeline: queued\r\n" in path.read_bytes() else None, "queued by native click")
        until(lambda: copy_contains("Queued locally."), "queued state shown explicitly")
        assert b"status: in_progress\r\n" in path.read_bytes()
        assert b"pipeline_generation: 1\r\n" in path.read_bytes()
        assert b"private_extra: preserve\r\n" in path.read_bytes()
        assert path.read_bytes().split(b"\r\n---\r\n", 1)[1] == body
        reject(*args, "queue", child)
        reject(port, "snitch:local-pipeline", 422, "issue", identifier, queued["revision"], "queue", child)
        dismiss(port, main, child, window)

        assert window_request(port, "create", PIPELINE_PANEL, main, BOUNDS)["toolWindowId"] == PIPELINE_PANEL
        pipeline_window = until(lambda: windows_named(TITLE), "native Snitch Pipeline panel")[0]
        pipeline = until(lambda: panel_authority(exchange, PIPELINE_PANEL), "Snitch Pipeline read authority")
        activate(pipeline_window)
        until(lambda: copy_contains("QUEUED"), "Queue appears in the Snitch Pipeline list")
        reject(port, "snitch:local-pipeline", 403, "issue", identifier, queued["revision"], "stop", pipeline)
        assert window_request(port, "close", PIPELINE_PANEL, main)["toolWindowId"] == PIPELINE_PANEL
        until(lambda: pipeline_window not in windows_named(TITLE), "dismissed Snitch Pipeline panel")

        window, child, _, _ = open_detail(port, main, exchange)
        until(lambda: copy_contains("Queued locally."), "queue survived reopening the item")
        assert document(port, child)["revision"] == queued["revision"]
        assert bridge(port, "orchestrator:snapshot")["running"] == []
        dismiss(port, main, child, window)
        quit_app(app, port, main)

    with launch([bundle / "antimatter"], root, env) as (app, _):
        main = until(lambda: authority(exchange), "trusted authority after restart")
        window, child, x, y = open_detail(port, main, exchange)
        until(lambda: copy_contains("Queued locally."), "queue survived process restart")
        assert document(port, child)["revision"] == queued["revision"]
        click(x + 34, y + 149)
        stopped = until(lambda: document(port, main) if b"pipeline: idle\r\n" in path.read_bytes() else None, "stopped by native click")
        until(lambda: copy_contains("Cancelled."), "cancellation shown in the native detail")
        saved = path.read_bytes()
        assert b"status: open\r\n" in saved and b"pipeline_generation: 2\r\n" in saved
        assert b"pipeline_next_held" not in saved and saved.count(b"pipeline_updated:") == 1
        assert saved.split(b"\r\n---\r\n", 1)[1] == body and b"private_extra: preserve\r\n" in saved
        assert stopped["revision"] != queued["revision"]
        dismiss(port, main, child, window)
        quit_app(app, port, main)

    with launch([bundle / "antimatter"], root, env) as (app, _):
        main = until(lambda: authority(exchange), "trusted authority after cancellation")
        assert document(port, main)["revision"] == stopped["revision"]
        assert bridge(port, "orchestrator:snapshot")["running"] == []
        assert window_request(port, "create", PIPELINE_PANEL, main, BOUNDS)["toolWindowId"] == PIPELINE_PANEL
        pipeline_window = until(lambda: windows_named(TITLE), "native Snitch Pipeline after cancellation")[0]
        activate(pipeline_window)
        until(lambda: copy_contains("No saved pipeline activity."), "stopped item absent from the reopened queue")
        quit_app(app, port, main)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--package", type=Path, default=DEFAULT_PACKAGE)
    parser.add_argument("--window-manager", type=Path, required=True)
    args = parser.parse_args()
    if not os.environ.get("DISPLAY") or not os.environ.get("DBUS_SESSION_BUS_ADDRESS"):
        parser.error("Run on an isolated X11 display with a private D-Bus session.")
    with tempfile.TemporaryDirectory(prefix="antimatter-snitch-queue-") as directory:
        root = Path(directory)
        env = private_env(root / "manager")
        for key in ("DISPLAY", "XAUTHORITY", "DBUS_SESSION_BUS_ADDRESS", "LD_LIBRARY_PATH", "XDG_DATA_DIRS"):
            if key in os.environ:
                env[key] = os.environ[key]
        manager = subprocess.Popen([args.window_manager], env=env, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
        try:
            until(lambda: "window id" in xprop("-root", "_NET_SUPPORTING_WM_CHECK"), "X11 window manager")
            bundle = root / "Relocated Antimatter"
            shutil.copytree(args.package.resolve(), bundle, symlinks=True)
            verify(bundle, root)
        finally:
            manager.terminate()
            manager.wait(timeout=5)
    print("Native Local Snitch queued and stopped a fix, retained both states across restart, and denied unscoped writes.")


if __name__ == "__main__":
    main()
