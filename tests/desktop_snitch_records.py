#!/usr/bin/env python3
"""Exercise a private v55 Snitch fixture in detached native tool panels."""

import argparse
import os
from pathlib import Path
import subprocess
import tempfile
import time

from desktop_about_window import windows_named, xprop
from desktop_client_chrome import geometry
from desktop_detached_panels import TITLE, panel_authority, window_request
from desktop_window_actions import authority, reject, until
from elf_package import DEFAULT_PACKAGE, bridge, launch, packaged_server, private_env, require_port_closed, unused_port


ISSUE_PANEL = "snitch.items"
PIPELINE_PANEL = "snitch.pipeline"
MARKDOWN = """---
id: BUG-1001
title: "Native Snitch fixture"
status: open
severity: high
created: 2026-11-19T14:20:00Z
updated: 2026-11-19T14:20:00Z
release_id: REL-1001
pipeline: verified
pipeline_note: "Previously verified in another session"
---

Issue description from the local Snitch fixture.

## Steps to Reproduce

1. Open the local Snitch records.

## Expected Behavior

Show the saved issue.
"""


def click(x, y):
    subprocess.run(["xdotool", "mousemove", str(x), str(y), "click", "1"], check=True, timeout=5)


def activate(window):
    subprocess.run(["xdotool", "windowactivate", "--sync", window], check=True, timeout=5)


def copy_contains(text):
    subprocess.run(["xsel", "--clipboard", "--clear"], check=False, timeout=4)
    subprocess.run(["xdotool", "key", "ctrl+a", "ctrl+c"], check=True, timeout=5)
    time.sleep(.075)
    value = subprocess.run(["xsel", "--clipboard", "--output"], capture_output=True, text=True, timeout=4).stdout
    return text in value


def fixture(home, directory):
    snitch = home / ".antimatter" / "snitch"
    issues = snitch / "work" / "issues"
    requests = snitch / "work" / "requests"
    issues.mkdir(parents=True)
    requests.mkdir()
    outside = directory / "outside"
    outside.mkdir()
    (outside / "outside.md").write_text("Outside metadata sentinel", encoding="utf-8")
    (snitch / "outside-link").symlink_to(outside, target_is_directory=True)
    (issues / "ignored.md").symlink_to(outside / "outside.md")
    (snitch / "Sample.yaml").write_text(
        "name: Sample\nversion: v55\nissues_dir: work/issues\nrequests_dir: work/requests\n"
        "releases:\n  - id: REL-1001\n    version: v55\n    name: Fixture release\n    status: active\n", encoding="utf-8")
    (snitch / "Bad.yml").write_text("name: Bad\nissues_dir: outside-link\n", encoding="utf-8")
    issue = issues / "BUG-1001.md"
    issue.write_text(MARKDOWN, encoding="utf-8")
    (requests / "REQ-2001.md").write_text(
        "---\nid: REQ-2001\ntitle: Archived feature request\nstatus: closed\npriority: low\n---\n\nRequest contents.\n",
        encoding="utf-8")
    return issue


def verify(bundle, root):
    port = unused_port()
    env = private_env(root / "native")
    env.update({key: os.environ[key] for key in ("DISPLAY", "XAUTHORITY", "DBUS_SESSION_BUS_ADDRESS") if key in os.environ})
    env.update({"ANTIMATTER_PORT": str(port), "GDK_BACKEND": "x11"})
    temporary = Path(env["TMPDIR"])
    home = Path(env["HOME"])
    snitch = home / ".antimatter" / "snitch"
    with packaged_server(bundle, root, env) as setup_port:
        assert not bridge(setup_port, "setup:complete")["showOnStartup"]
    bounds = {"x": 150, "y": 125, "width": 560, "height": 520}
    with launch([bundle / "antimatter"], root, env) as (app, log):
        main_token = until(lambda: authority(temporary), "trusted desktop authority")
        main = until(lambda: windows_named("Antimatter"), "native main window")[0]
        reject(port, "snitch:config", 403, "a" * 48)
        assert bridge(port, "snitch:config", main_token) == {"root": str(snitch), "custom": False, "readOnly": True}
        assert bridge(port, "snitch:project-documents", main_token) == []
        issue = fixture(home, root)
        assert window_request(port, "create", ISSUE_PANEL, main_token, bounds)["toolWindowId"] == ISSUE_PANEL
        issue_window = until(lambda: windows_named(TITLE), "native Snitch panel")[0]
        child = until(lambda: panel_authority(temporary, ISSUE_PANEL), "Snitch panel capability")
        projects = bridge(port, "snitch:project-documents", child)
        assert {"Sample.yaml", "Bad.yml"} == {entry["name"] for entry in projects}, projects
        documents = bridge(port, "snitch:item-documents", "work/issues", child)
        assert len(documents) == 1 and documents[0]["name"] == "BUG-1001.md" and documents[0]["source"] == MARKDOWN
        reject(port, "snitch:item-documents", 422, "outside-link", child)
        reject(port, "snitch:item-documents", 422, "../outside", child)

        activate(issue_window)
        x, y, _, height = geometry(issue_window)
        click(x + 160, y + height - 30)
        until(lambda: copy_contains("Native Snitch fixture"), "detached issue list displayed parsed records")
        click(x + 108, y + 186)
        until(lambda: copy_contains("Previously verified in another session"), "the native row opened the saved issue")
        click(x + 130, y + 413)
        until(lambda: copy_contains("Issue description from the local Snitch fixture."),
              "the native issue detail displayed the saved description")
        assert issue.read_text(encoding="utf-8") == MARKDOWN

        activate(main)
        issue.write_text(MARKDOWN.replace("Issue description from the local Snitch fixture.", "Refreshed issue description on disk."),
                         encoding="utf-8")
        assert "Refreshed issue description on disk." in bridge(port, "snitch:item-documents", "work/issues", child)[0]["source"]
        activate(issue_window)
        click(x + 130, y + 413)
        until(lambda: copy_contains("Refreshed issue description on disk."), "refocusing reloaded the saved issue")

        pipeline_bounds = {"x": 750, "y": 200, "width": 520, "height": 415}
        assert window_request(port, "create", PIPELINE_PANEL, main_token, pipeline_bounds)["toolWindowId"] == PIPELINE_PANEL
        pipeline_window = until(lambda: next((window for window in windows_named(TITLE) if window != issue_window), None),
                                "native Snitch pipeline panel")
        pipeline = until(lambda: panel_authority(temporary, PIPELINE_PANEL), "pipeline panel capability")
        assert len(bridge(port, "snitch:project-documents", pipeline)) == 2
        # The window first appears at the window manager's default position.
        # Wait for the requested coordinates before sending pointer input.
        expected = tuple(pipeline_bounds[key] for key in ("x", "y", "width", "height"))
        until(lambda: geometry(pipeline_window) == expected, "Pipeline window reached its requested bounds")
        activate(pipeline_window)
        x, y, width, height = geometry(pipeline_window)
        click(x + 170, y + height - 30)
        until(lambda: copy_contains("Open Orchestrator"), "pipeline navigation control is available")
        until(lambda: copy_contains("Previously verified in another session"), "the Pipeline window displayed the saved action")
        click(x + width - 67, y + 52)
        until(lambda: main in xprop("-root", "_NET_ACTIVE_WINDOW"), "Snitch navigation presented the main window")
        until(lambda: copy_contains("WORKFLOW.md"), "the main renderer opened its Orchestrator settings")

        assert window_request(port, "create", "vitals.monitor", main_token, bounds)["toolWindowId"] == "vitals.monitor"
        vitals = until(lambda: panel_authority(temporary, "vitals.monitor"), "unrelated panel capability")
        reject(port, "snitch:project-documents", 403, vitals)
        assert bridge(port, "desktop:window-action", "close", main_token)["platform"] == "linux"
        result = app.wait(timeout=15)
        assert result == 0, (result, log.read().decode(errors="replace"))
    require_port_closed(port)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--package", type=Path, default=DEFAULT_PACKAGE)
    parser.add_argument("--window-manager", type=Path, required=True)
    args = parser.parse_args()
    if not os.environ.get("DISPLAY") or not os.environ.get("DBUS_SESSION_BUS_ADDRESS"):
        parser.error("Run on an isolated X11 display with a private D-Bus session.")
    with tempfile.TemporaryDirectory(prefix="antimatter-snitch-records-") as directory:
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
    print("Detached Snitch rendered local records, refreshed disk changes, enforced scope, and opened the main Orchestrator.")


if __name__ == "__main__":
    main()
