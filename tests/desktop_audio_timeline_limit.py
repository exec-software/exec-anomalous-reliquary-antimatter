#!/usr/bin/env python3
"""Exercise a large v55 Audio timeline through native WebKit and bounded uploads."""

import argparse
from base64 import b64encode
import json
import os
from pathlib import Path
import subprocess
import tempfile

from desktop_about_window import xprop
from desktop_audio_portable import OPEN, v55_fixture
from desktop_audio_workbench import audio_environment, audio_position, open_audio_workbench, run_package
from desktop_file_picker import select_path
from desktop_snitch_records import click
from desktop_window_actions import until
from elf_package import DEFAULT_PACKAGE, bridge, packaged_server


TIMELINE_LIMIT = 2 * 1024 * 1024


def large_project(root):
    path, portable, _ = v55_fixture(root)
    document = portable["document"]
    track = "track-" + "t" * 122
    document["tracks"][0]["id"] = track
    clip = document["clips"][0] | {"trackId": track}
    document["clips"] = [clip] + [
        clip | {"id": f"clip-{index:04d}-" + "i" * 118, "name": "\x01" * 159 + "x",
                "start": index * 3.25, "duration": .25, "fadeIn": 0, "fadeOut": 0}
        for index in range(1, 1024)
    ]
    assert 1024 * 1024 < len(json.dumps(document, separators=(",", ":")).encode()) < TIMELINE_LIMIT
    path.write_text(json.dumps(portable, separators=(",", ":")), encoding="utf-8")
    return path


def key(*arguments):
    subprocess.run(["xdotool", "key", *arguments], check=True, timeout=6)


def verify(bundle, root):
    env = audio_environment(root)
    with packaged_server(bundle, root, env) as port:
        bridge(port, "setup:complete")
    source = large_project(root)
    with run_package(bundle, root, env) as (port, owner, window):
        def audio(action, *args, status=200):
            return bridge(port, "audio-editor:" + action, owner, *args, timeout=35, status=status)

        picked = audio("project-open")
        select_path(OPEN, source, window)
        opened = until(lambda: audio("project-poll", picked).get("view"), "large v55 Audio project opened", timeout=65)
        document = opened["document"]
        identifier = document["id"]
        assert len(document["clips"]) == 1024
        source_ids = [clip["id"] for clip in json.loads(source.read_text())["document"]["clips"]]
        assert source_ids != sorted(source_ids)
        assert [clip["id"] for clip in document["clips"]] == source_ids
        expected_title = "Edited large Audio timeline"
        audio("layout", {"documentId": identifier})
        x, y = open_audio_workbench(window, decode_timeout=55)
        click(x + 310, y + 154)
        until(lambda: (audio_position() or 0) > .2, "large timeline plays in WebKit")
        click(x + 350, y + 154)
        click(x + 999, y + 198)  # Session settings.
        click(x + 1040, y + 266)  # Session title.
        key("ctrl+a")
        subprocess.run(["xdotool", "type", "--clearmodifiers", "--delay", "40", expected_title], check=True, timeout=8)
        key("Return")

        state_file = Path(env["ANTIMATTER_STATE_DIR"]) / "audio-documents" / f"{identifier}.json"

        def committed():
            # Check the disposable profile without contending with chunk uploads
            # on the same serialized application server.
            latest = json.loads(state_file.read_bytes())["document"]
            return latest["title"] == expected_title

        until(committed, "a WebKit edit crossed the 1 MiB HTTP request limit", timeout=50)
        updated = audio("read", identifier)["document"]
        assert updated["revision"] == 1 and updated["clips"] == document["clips"]
        audio("timeline-begin", identifier, 1, TIMELINE_LIMIT + 1, status=422)

        edited = json.dumps(updated | {"tempo": 84}, separators=(",", ":")).encode()
        raw = edited + b" " * (TIMELINE_LIMIT - len(edited))
        assert len(raw) == TIMELINE_LIMIT
        receipt = audio("timeline-begin", identifier, 1, len(raw))
        audio("timeline-chunk", "_" * 48, 0, "AAAA", status=422)
        audio("timeline-chunk", receipt, 1, "AAAA", status=422)
        audio("timeline-commit", receipt, status=422)
        written = 0
        for offset in range(0, len(raw), 196608):
            chunk = b64encode(raw[offset:offset + 196608]).decode("ascii")
            written = audio("timeline-chunk", receipt, written, chunk)
        assert written == TIMELINE_LIMIT
        boundary = audio("timeline-commit", receipt)
        assert boundary["canUndo"] and boundary["document"]["revision"] == 2 and boundary["document"]["tempo"] == 84
        assert state_file.stat().st_size > 3 * 1024 * 1024
        clips = boundary["document"]["clips"]
        duplicate = boundary["document"] | {"clips": [clips[0], clips[-1], clips[0]]}
        audio("commit", identifier, 2, duplicate, status=422)

    with run_package(bundle, root, env) as (port, owner, _):
        restored = bridge(port, "audio-editor:read", owner, identifier, timeout=35)
        assert restored["document"] == boundary["document"] and restored["canUndo"]
        undo = bridge(port, "audio-editor:undo", owner, identifier, 2, timeout=35)
        assert undo["document"]["tempo"] == updated["tempo"] and undo["document"]["revision"] == 3
        undo = bridge(port, "audio-editor:undo", owner, identifier, 3, timeout=35)
        assert undo["document"]["title"] == document["title"] and undo["canRedo"]


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--package", type=Path, default=DEFAULT_PACKAGE)
    parser.add_argument("--window-manager", type=Path, required=True)
    args = parser.parse_args()
    if not (os.environ.get("DISPLAY") and os.environ.get("DBUS_SESSION_BUS_ADDRESS")):
        parser.error("Run in an isolated X11 display and D-Bus session.")
    with tempfile.TemporaryDirectory(prefix="antimatter-audio-timeline-limit-") as directory:
        manager = subprocess.Popen([args.window_manager], stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
        try:
            until(lambda: "window id" in xprop("-root", "_NET_SUPPORTING_WM_CHECK"), "private window manager")
            verify(args.package.resolve(), Path(directory))
        finally:
            manager.terminate()
            manager.wait(timeout=5)
    print("WebKit played and edited a large Audio session, accepted a 2 MiB timeline upload and restored undo after restart.")
