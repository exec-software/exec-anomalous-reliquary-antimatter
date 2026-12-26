#!/usr/bin/env python3
"""Exercise human issue creation and editing in a private Next profile."""

import argparse
import os
from pathlib import Path
import re
import stat
import subprocess
import tempfile
import time

from desktop_about_window import windows_named, xprop
from desktop_client_chrome import geometry
from desktop_detached_panels import TITLE, panel_authority, window_request
from desktop_snitch_records import ISSUE_PANEL, PIPELINE_PANEL, MARKDOWN, activate, click, copy_contains, fixture
from desktop_window_actions import authority, reject, until
from elf_package import DEFAULT_PACKAGE, bridge, launch, packaged_server, private_env, require_port_closed, unused_port


def keys(*values):
    subprocess.run(["xdotool", "key", *values], check=True, timeout=5)


def type_text(value):
    subprocess.run(["xdotool", "type", "--clearmodifiers", value], check=True, timeout=5)


def document(port, token, kind="issue", title=None):
    for record in bridge(port, "snitch:local-documents", kind, token):
        if title is None or f'title: "{title}"' in record["source"]:
            return record
    return None


def verify(bundle, root):
    port = unused_port()
    env = private_env(root / "native")
    env.update({key: os.environ[key] for key in ("DISPLAY", "XAUTHORITY", "DBUS_SESSION_BUS_ADDRESS") if key in os.environ})
    env.update({"ANTIMATTER_PORT": str(port), "GDK_BACKEND": "x11"})
    temporary = Path(env["TMPDIR"])
    profile = Path(env["XDG_DATA_HOME"]) / "antimatter-next"
    local = profile / "snitch-local"
    external = fixture(Path(env["HOME"]), root)
    with packaged_server(bundle, root, env) as setup_port:
        assert not bridge(setup_port, "setup:complete")["showOnStartup"]

    bounds = {"x": 155, "y": 130, "width": 570, "height": 530}
    with launch([bundle / "antimatter"], root, env) as (app, log):
        main = until(lambda: authority(temporary), "trusted desktop authority")
        reject(port, "snitch:local-add", 403, "issue", {"title": "Untrusted"}, "a" * 48)
        assert bridge(port, "snitch:local-documents", "issue", main) == [] and not local.exists()
        assert window_request(port, "create", ISSUE_PANEL, main, bounds)["toolWindowId"] == ISSUE_PANEL
        window = until(lambda: windows_named(TITLE), "native Snitch items window")[0]
        child = until(lambda: panel_authority(temporary, ISSUE_PANEL), "native Snitch items authority")
        until(lambda: geometry(window) == tuple(bounds.values()), "Snitch window positioned")
        activate(window)
        x, y, width, height = geometry(window)

        click(x + 175, y + height - 28)
        until(lambda: copy_contains("Native Snitch fixture"), "existing Snitch project appeared")
        click(x + 210, y + 55)
        keys("End", "Return")
        click(x + 175, y + height - 28)
        until(lambda: copy_contains("Nothing here."), "selected the empty Local Snitch project")
        click(x + width - 17, y + 97)
        time.sleep(.25)
        type_text("Issue created in native Snitch")
        keys("Tab")
        type_text("First description remains saved when only the title changes.")
        until(lambda: copy_contains("First description remains saved when only the title changes."), "description entered")
        click(x + width - 96, y + 290)
        first = until(lambda: document(port, child, title="Issue created in native Snitch"), "native form saved an issue")
        identifier = first["name"].removesuffix(".md")
        assert re.fullmatch(r"BUG-[A-F0-9]{8}", identifier)
        filename = local / "issues" / first["name"]
        assert filename.is_file() and stat.S_IMODE(filename.stat().st_mode) == 0o600
        assert stat.S_IMODE(local.stat().st_mode) == 0o700
        assert "First description remains saved" in first["source"]

        click(x + 168, y + height - 28)
        until(lambda: copy_contains("Issue created in native Snitch"), "new issue rendered")
        click(x + 108, y + 184)
        until(lambda: copy_contains("TITLE"), "opened new issue details")
        click(x + 110, y + 185)
        keys("ctrl+a")
        type_text("Issue edited in native Snitch")
        until(lambda: copy_contains("Issue edited in native Snitch"), "edited title entered")
        click(x + 38, y + height - 22)
        edited = until(lambda: document(port, child, title="Issue edited in native Snitch"), "native detail saved the edit")
        assert "First description remains saved" in edited["source"]
        assert edited["revision"] != first["revision"]

        augmented = edited["source"].replace("\n---\n", '\nextra_metadata: "Private fixture"\n'
                          'pipeline: verified\npipeline_note: "Saved history"\n---\n', 1)
        augmented += "\n## Expected Behavior\n\nKeep these lines.\n"
        filename.write_bytes(augmented.replace("\n", "\r\n").encode("utf-8"))
        current = document(port, child)
        reject(port, "snitch:local-update", 422, "issue", identifier, edited["revision"], {"title": "Stale"}, child)
        reject(port, "snitch:local-update", 422, "request", identifier, current["revision"], {"title": "Wrong kind"}, child)
        reject(port, "snitch:local-update", 422, "issue", "../" + identifier, current["revision"], {"title": "Escape"}, child)
        assert filename.read_bytes() == augmented.replace("\n", "\r\n").encode("utf-8")
        assert bridge(port, "snitch:local-update", "issue", identifier, current["revision"],
                      {"description": "New local description", "status": "resolved"}, child) == identifier
        updated = filename.read_bytes()
        assert b"status: resolved\r\n" in updated and b"New local description\r\n" in updated
        assert b'extra_metadata: "Private fixture"\r\npipeline: verified\r\npipeline_note: "Saved history"\r\n' in updated
        assert b"## Expected Behavior\r\n\r\nKeep these lines.\r\n" in updated

        request_id = bridge(port, "snitch:local-add", "request", {"title": 'Request "with quotes"', "value": "high",
                            "steps": "First step\nSecond step", "actual": "Observed result"}, main)
        assert re.fullmatch(r"REQ-[A-F0-9]{8}", request_id)
        saved_request = document(port, child, "request")
        assert 'title: "Request \\"with quotes\\""' in saved_request["source"], saved_request
        assert "priority: high" in saved_request["source"]
        assert "1. First step\n2. Second step" in saved_request["source"]
        assert "## Actual Behavior\n\nObserved result" in saved_request["source"]
        reject(port, "snitch:local-add", 422, "issue", {"title": "Newline\npipeline: fixing"}, child)
        reject(port, "snitch:local-add", 422, "issue", {"title": "Wrong status", "status": "fixing"}, child)
        assert len(bridge(port, "snitch:local-documents", "issue", child)) == 1
        assert external.read_text(encoding="utf-8") == MARKDOWN

        assert window_request(port, "create", PIPELINE_PANEL, main, {"x": 780, "y": 190, "width": 520, "height": 410})["toolWindowId"] == PIPELINE_PANEL
        pipeline = until(lambda: panel_authority(temporary, PIPELINE_PANEL), "native Snitch Pipeline authority")
        assert document(port, pipeline)["name"] == first["name"]
        reject(port, "snitch:local-add", 403, "issue", {"title": "Wrong window"}, pipeline)
        assert bridge(port, "desktop:window-action", "close", main)["platform"] == "linux"
        result = app.wait(timeout=15)
        assert result == 0, (result, log.read().decode(errors="replace"))
    require_port_closed(port)

    with launch([bundle / "antimatter"], root, env) as (app, _):
        token = until(lambda: authority(temporary), "trusted authority after restart")
        restored = until(lambda: document(port, token, title="Issue edited in native Snitch"), "restored saved issue")
        assert "New local description" in restored["source"]
        assert document(port, token, "request")["name"] == request_id + ".md"
        until(lambda: bridge(port, "desktop:window-state", token).get("windowActions"), "native window ready after restart")
        assert bridge(port, "desktop:window-action", "close", token)["platform"] == "linux"
        assert app.wait(timeout=15) == 0
    require_port_closed(port)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--package", type=Path, default=DEFAULT_PACKAGE)
    parser.add_argument("--window-manager", type=Path, required=True)
    args = parser.parse_args()
    if not os.environ.get("DISPLAY") or not os.environ.get("DBUS_SESSION_BUS_ADDRESS"):
        parser.error("Run on an isolated X11 display with a private D-Bus session.")
    with tempfile.TemporaryDirectory(prefix="antimatter-snitch-writes-") as directory:
        root = Path(directory)
        env = private_env(root / "manager")
        for key in ("DISPLAY", "XAUTHORITY", "DBUS_SESSION_BUS_ADDRESS", "LD_LIBRARY_PATH", "XDG_DATA_DIRS"):
            if key in os.environ:
                env[key] = os.environ[key]
        manager = subprocess.Popen([args.window_manager], env=env, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
        try:
            until(lambda: "window id" in xprop("-root", "_NET_SUPPORTING_WM_CHECK"), "X11 window manager")
            verify(args.package.resolve(), root)
        finally:
            manager.terminate()
            manager.wait(timeout=5)
    print("Native Snitch created and edited private records, preserved metadata, denied stale and unscoped writes, and restored records.")


if __name__ == "__main__":
    main()
