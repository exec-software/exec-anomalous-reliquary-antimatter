#!/usr/bin/env python3
"""Exercise the v55 per-source WAV limit in a packaged WebKit window."""

import argparse
from hashlib import file_digest
import json
import os
from pathlib import Path
import struct
import subprocess
import tempfile

from desktop_about_window import xprop
from desktop_audio_workbench import (
    DIALOG, RATE, SESSION, audio_environment, audio_position, open_audio_workbench, run_package, session,
)
from desktop_file_picker import select_path
from desktop_snitch_records import click
from desktop_window_actions import until
from elf_package import DEFAULT_PACKAGE, packaged_server
from smoke import bridge, request


SOURCE_LIMIT = 128 * 1024 * 1024


def build_maximum_wav(path):
    data_bytes = SOURCE_LIMIT - 44
    header = struct.pack("<4sI4s4sIHHIIHH4sI", b"RIFF", SOURCE_LIMIT - 8, b"WAVE", b"fmt ",
                         16, 1, 2, RATE, RATE * 4, 4, 16, b"data", data_bytes)
    with path.open("wb") as wav:
        wav.write(header)
        wav.write(struct.pack("<hh", 480, -480) * 512)
        wav.truncate(SOURCE_LIMIT)  # Remaining PCM frames are silence.
    with path.open("rb") as wav:
        return "asset-" + file_digest(wav, "sha256").hexdigest() + ".wav"


def verify(bundle, root):
    env = audio_environment(root)
    with packaged_server(bundle, root, env) as port:
        bridge(port, "setup:complete")
    selected = root / "Synthetic source.wav"
    asset_id = build_maximum_wav(selected)
    oversized = root / "Oversized source.wav"
    with oversized.open("wb") as fixture:
        fixture.truncate(SOURCE_LIMIT + 1)

    with run_package(bundle, root, env) as (port, owner, window):
        def audio(action, *args, **kwargs):
            return bridge(port, "audio-editor:" + action, owner, *args, **kwargs)

        audio("create", SESSION, session(SESSION))
        receipt = audio("source-begin", SESSION, 0, "track-1", 0)
        select_path(DIALOG, oversized, window)
        def refused():
            status, body = request(port, "POST", "/api/bridge",
                                   {"Origin": f"http://127.0.0.1:{port}", "Content-Type": "application/json"},
                                   json.dumps({"channel": "audio-editor:source-poll", "args": [owner, receipt]}))
            reply = json.loads(body)
            if status == 200:
                assert reply["result"]["done"] is False
                return False
            assert status == 422 and "128 MiB" in reply["error"], (status, reply)
            return True

        until(refused, "native selection rejected the oversized WAV")
        assert audio("read", SESSION)["document"]["revision"] == 0

        receipt = audio("source-begin", SESSION, 0, "track-1", 0)
        select_path(DIALOG, selected, window)

        def imported():
            reply = audio("source-poll", receipt)
            return reply.get("view") if reply["done"] else None

        doc = until(imported, "exact 128 MiB WAV adopted", timeout=30)["document"]
        assert doc["revision"] == 1 and doc["assets"][0]["bytes"] == SOURCE_LIMIT
        assert doc["assets"][0]["frames"] == (SOURCE_LIMIT - 44) // 4
        assert doc["assets"][0]["id"] == asset_id
        owned = Path(env["ANTIMATTER_STATE_DIR"]) / "audio-documents" / f"assets-{SESSION}" / asset_id
        with owned.open("rb") as wav:
            assert "asset-" + file_digest(wav, "sha256").hexdigest() + ".wav" == asset_id
        audio("commit", SESSION, 1, doc | {"clips": [doc["clips"][0] | {"duration": 3.5}]})
        audio("layout", {"documentId": SESSION})
        x, y = open_audio_workbench(window, decode_timeout=65)
        click(x + 311, y + 154)
        until(lambda: (audio_position() or 0) > .2, "real WebKit played the 128 MiB source")
        click(x + 350, y + 154)


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--package", type=Path, default=DEFAULT_PACKAGE)
    parser.add_argument("--window-manager", type=Path, required=True)
    args = parser.parse_args()
    if not (os.environ.get("DISPLAY") and os.environ.get("DBUS_SESSION_BUS_ADDRESS")):
        parser.error("Run in an isolated X11 display and D-Bus session.")
    with tempfile.TemporaryDirectory(prefix="antimatter-audio-source-limit-") as directory:
        manager = subprocess.Popen([args.window_manager], stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
        try:
            until(lambda: "window id" in xprop("-root", "_NET_SUPPORTING_WM_CHECK"), "private window manager")
            verify(args.package.resolve(), Path(directory))
        finally:
            manager.terminate()
            manager.wait(timeout=5)
    print("WebKit played a native 128 MiB WAV source and GTK import rejected a file one byte over.")
