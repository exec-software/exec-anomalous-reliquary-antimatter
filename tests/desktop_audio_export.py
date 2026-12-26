#!/usr/bin/env python3
"""Render and save an actual WebKit WAV mix through a native GTK chooser."""

import argparse
from base64 import b64encode
import os
from pathlib import Path
import stat
import struct
import subprocess
import tempfile
import wave

from desktop_about_window import xprop
from desktop_audio_workbench import (
    DIALOG, RATE, SESSION, audio_environment, build_wav, open_audio_workbench, run_package, session, wait_audio_rejection,
)
from desktop_file_picker import dialog_named, select_path
from desktop_snitch_records import click, copy_contains
from desktop_window_actions import until
from elf_package import DEFAULT_PACKAGE, packaged_server
from smoke import bridge


SAVE_DIALOG = "Export WAV mix"
START = 0.125
CLIP_SECONDS = 5.5


def verify_mix(path):
    assert path.stat().st_size > 1024 * 1024 and stat.S_IMODE(path.stat().st_mode) == 0o600
    with wave.open(str(path), "rb") as exported:
        assert exported.getnchannels() == 2 and exported.getsampwidth() == 2
        assert exported.getframerate() == RATE
        silence = int(START * RATE)
        clip = int(CLIP_SECONDS * RATE)
        assert exported.getnframes() == silence + clip
        assert exported.readframes(silence) == b"\x00" * (4 * silence)
        frames = list(struct.iter_unpack("<hh", exported.readframes(clip)))
        assert frames and all(right == 0 for _, right in frames)
        assert 173 <= max(abs(left) for left, _ in frames) <= 177


def verify(bundle, root):
    env = audio_environment(root)
    with packaged_server(bundle, root, env) as port:
        bridge(port, "setup:complete")
    source_path = root / "Synthetic source.wav"
    source = build_wav(source_path)

    with run_package(bundle, root, env) as (port, owner, window):
        def audio(action, *args, **kwargs):
            return bridge(port, "audio-editor:" + action, owner, *args, **kwargs)

        def export(action, *args, **kwargs):
            return audio("export-wav-" + action, *args, **kwargs)

        def upload(data, revision=2):
            id = export("begin", SESSION, revision, len(data))
            offset = 0
            for at in range(0, len(data), 196608):
                part = data[at:at + 196608]
                offset = export("chunk", id, offset, b64encode(part).decode("ascii"))
            assert offset == len(data)
            return id

        audio("create", SESSION, session(SESSION))
        receipt = audio("source-begin", SESSION, 0, "track-1", START)
        select_path(DIALOG, source_path, window)

        def imported():
            reply = audio("source-poll", receipt)
            return reply.get("view") if reply["done"] else None

        mix = until(imported, "native WAV source imported", timeout=20)["document"]
        audio("commit", SESSION, 1, mix | {"masterGain": 0.5,
            "clips": [mix["clips"][0] | {"duration": CLIP_SECONDS}],
            "tracks": [mix["tracks"][0] | {"gain": 0.5}]})
        audio("layout", {"documentId": SESSION})

        bridge(port, "audio-editor:export-wav-begin", "f" * 48, SESSION, 2, len(source), status=403)
        export("begin", SESSION, 1, len(source), status=422)
        export("begin", SESSION, 2, 115200045, status=422)
        short = export("begin", SESSION, 2, len(source))
        export("chunk", short, 1, "AAAA", status=422)
        export("choose", short, status=422)
        bridge(port, "image-editor:export-png-chunk", owner, short, 0, "AAAA", status=422)
        export("discard", short)
        corrupt = upload(b"x" * 48)
        export("choose", corrupt, status=422)
        assert not dialog_named(SAVE_DIALOG)

        x, y = open_audio_workbench(window)
        click(x + 1120, y + 106)
        destination = root / "Rendered audio mix.wav"
        select_path(SAVE_DIALOG, destination, window)
        until(lambda: copy_contains("Exported 48 kHz stereo WAV"), "renderer reported saved mix")
        verify_mix(destination)

        click(x + 1120, y + 106)
        select_path(SAVE_DIALOG, None, window)
        until(lambda: copy_contains("Export cancelled."), "renderer reported native cancellation")
        assert set(root.glob("*.wav")) == {destination, source_path}

        race = upload(source)
        export("choose", race)
        rival = root / "Existing mix.wav"
        select_path(SAVE_DIALOG, rival, window)
        until(lambda: not dialog_named(SAVE_DIALOG), "native WAV chooser closed")
        rival.write_bytes(b"keep these bytes")
        inode = rival.stat().st_ino
        wait_audio_rejection(port, owner, "export-wav-poll", race, {"done": False}, "native Save As rejected the newly occupied destination")
        assert rival.read_bytes() == b"keep these bytes" and rival.stat().st_ino == inode

        stale = upload(source)
        export("choose", stale)
        revision = audio("read", SESSION)["document"]
        audio("commit", SESSION, 2, revision | {"title": "Changed during Save As"})
        stale_destination = root / "Stale mix.wav"
        select_path(SAVE_DIALOG, stale_destination, window)
        until(lambda: not dialog_named(SAVE_DIALOG), "native WAV chooser closed after edit")
        wait_audio_rejection(port, owner, "export-wav-poll", stale, {"done": False}, "native Save As rejected the previous project revision")
        assert not stale_destination.exists()


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--package", type=Path, default=DEFAULT_PACKAGE)
    parser.add_argument("--window-manager", type=Path, required=True)
    args = parser.parse_args()
    if not (os.environ.get("DISPLAY") and os.environ.get("DBUS_SESSION_BUS_ADDRESS")):
        parser.error("Run in an isolated X11 display and D-Bus session.")
    with tempfile.TemporaryDirectory(prefix="antimatter-audio-export-") as directory:
        manager = subprocess.Popen([args.window_manager], stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
        try:
            until(lambda: "window id" in xprop("-root", "_NET_SUPPORTING_WM_CHECK"), "private window manager")
            verify(args.package.resolve(), Path(directory))
        finally:
            manager.terminate()
            manager.wait(timeout=5)
    print("WebKit mixed a synthetic stereo WAV and saved it through GTK, then cancelled a repeat save without changing files.")
