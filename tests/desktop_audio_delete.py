#!/usr/bin/env python3
"""Verify Audio's visible destructive confirmation and private session cleanup."""

import argparse
import json
import os
from pathlib import Path
import subprocess
import tempfile

from desktop_about_window import xprop
from desktop_audio_portable import OPEN, v55_fixture
from desktop_audio_workbench import audio_environment, open_audio_workbench, run_package, session
from desktop_file_picker import select_path
from desktop_snitch_records import click, copy_contains
from desktop_window_actions import until
from elf_package import DEFAULT_PACKAGE, packaged_server
from smoke import bridge


CONFIRMATION = "Delete this session and its source files?"
KEEP = "keep-another-session"


def key(*arguments):
    subprocess.run(["xdotool", "key", *arguments], check=True, timeout=6)


def confirm_prompt(x, y):
    click(x + 999, y + 198)  # Session settings.
    until(lambda: copy_contains("Delete session"), "session deletion is available")
    click(x + 999, y + 198)  # Restore button focus after selecting text for the check.
    key("--repeat", "10", "--delay", "35", "Tab")
    key("Return")
    until(lambda: copy_contains(CONFIRMATION), "the Audio deletion confirmation is visible")


def verify(bundle, root):
    env = audio_environment(root)
    with packaged_server(bundle, root, env) as port:
        bridge(port, "setup:complete")
    project, _, _ = v55_fixture(root)
    profile = Path(env["ANTIMATTER_STATE_DIR"]) / "audio-documents"

    with run_package(bundle, root, env) as (port, owner, window):
        def audio(action, *args, **kwargs):
            return bridge(port, "audio-editor:" + action, owner, *args, **kwargs)

        def open_project():
            receipt = audio("project-open")
            select_path(OPEN, project, window)
            return until(lambda: audio("project-poll", receipt).get("view"), "fixture Audio project opened")["document"]

        original = open_project()
        identifier = original["id"]
        audio("create", KEEP, session(KEEP) | {"title": "Another Audio session"})
        audio("layout", {"documentId": identifier})
        assert (profile / ("assets-" + identifier)).is_dir()
        bridge(port, "audio-editor:remove", "f" * 48, identifier, 0, status=403)
        audio("remove", identifier, None, status=400)

        x, y = open_audio_workbench(window)
        confirm_prompt(x, y)
        key("Return")  # The first button stays focused, so a second activation cancels.
        until(lambda: not copy_contains(CONFIRMATION), "deletion confirmation was dismissed")
        assert set(row["id"] for row in audio("list")) == {identifier, KEEP}

        confirm_prompt(x, y)
        audio("commit", identifier, 0, original | {"title": "Updated Audio fixture"})
        key("Tab", "Return")
        until(lambda: copy_contains("The Audio session changed"), "the old confirmation refused the newer revision")
        assert audio("read", identifier)["document"]["revision"] == 1

        confirm_prompt(x, y)
        key("Tab", "Return")
        until(lambda: copy_contains("Create audio session"), "deletion returned to the empty workbench")
        assert not (profile / (identifier + ".json")).exists()
        assert not (profile / ("assets-" + identifier)).exists()
        assert [row["id"] for row in audio("list")] == [KEEP]
        assert audio("layout")["documentId"] is None
        audio("read", identifier, status=422)

        interrupted = open_project()
        pending = interrupted["id"]
        others = {row["id"] for row in audio("list")}
        assert others == {KEEP, pending}
        audio("layout", {"documentId": pending})
        (profile / (pending + ".json")).write_text(json.dumps({"deleted": True, "id": pending}, separators=(",", ":")))
        assert (profile / ("assets-" + pending)).is_dir()

    with run_package(bundle, root, env) as (port, owner, _):
        assert bridge(port, "audio-editor:layout", owner)["documentId"] is None
        assert [row["id"] for row in bridge(port, "audio-editor:list", owner)] == [KEEP]
        assert not (profile / (pending + ".json")).exists()
        assert not (profile / ("assets-" + pending)).exists()
        assert bridge(port, "audio-editor:layout", owner)["documentId"] is None


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--package", type=Path, default=DEFAULT_PACKAGE)
    parser.add_argument("--window-manager", type=Path, required=True)
    args = parser.parse_args()
    if not (os.environ.get("DISPLAY") and os.environ.get("DBUS_SESSION_BUS_ADDRESS")):
        parser.error("Run in an isolated X11 display and D-Bus session.")
    with tempfile.TemporaryDirectory(prefix="antimatter-audio-delete-") as directory:
        manager = subprocess.Popen([args.window_manager], stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
        try:
            until(lambda: "window id" in xprop("-root", "_NET_SUPPORTING_WM_CHECK"), "private window manager")
            verify(args.package.resolve(), Path(directory))
        finally:
            manager.terminate()
            manager.wait(timeout=5)
    print("Audio's visible confirmation rejected a stale edit, deleted only the selected session, and resumed pending cleanup after restart.")
