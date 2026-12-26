#!/usr/bin/env python3
"""Import synthetic PCM into a packaged Audio session, edit it and reopen it under X11."""

import argparse
from contextlib import contextmanager
from hashlib import sha256
from http.client import HTTPConnection
import json
import math
import os
import re
from pathlib import Path
import stat
import struct
import subprocess
import tempfile
import time
import wave

from desktop_about_window import windows_named, xprop
from desktop_client_chrome import geometry
from desktop_file_picker import dialog_named, select_path
from desktop_snitch_records import activate, click, copy_contains
from desktop_window_actions import authority, until
from elf_package import DEFAULT_PACKAGE, launch, private_env, request, require_port_closed, unused_port
from movie_media import private_dir, put_private
from smoke import bridge


DIALOG = "Import audio onto a track"
DURATION = 6.25
RATE = 48000
SESSION = "native-audio-fixture"


def wait_audio_rejection(port, owner, action, receipt, pending, label):
    def settled():
        status, raw = request(port, "POST", "/api/bridge", headers={
            "Origin": f"http://127.0.0.1:{port}", "Content-Type": "application/json",
        }, body=json.dumps({"channel": f"audio-editor:{action}", "args": [owner, receipt]}))
        reply = json.loads(raw)
        if status == 200 and reply == {"ok": True, "result": pending}:
            return False
        assert status == 422 and reply["ok"] is False, (status, reply)
        return True

    until(settled, label, timeout=15)


def build_wav(path):
    period = b"".join(struct.pack("<hh", int(700 * math.sin(2 * math.pi * i / 100)), 0) for i in range(100))
    with wave.open(str(path), "wb") as output:
        output.setparams((2, 2, RATE, 0, "NONE", "not compressed"))
        output.writeframes(period * (int(DURATION * RATE) // 100))
    source = path.read_bytes()
    assert len(source) > 1024 * 1024
    return source


def session(id):
    return {"id": id, "version": 1, "revision": 0, "title": "Synthetic Audio", "tempo": 120,
            "timeSignature": {"numerator": 4, "denominator": 4}, "masterGain": 1,
            "tracks": [{"id": "track-1", "name": "Track 1", "color": "#8b7cf8",
                        "gain": 1, "pan": 0, "mute": False, "solo": False}],
            "clips": [], "assets": [], "createdAt": "fixture", "updatedAt": "fixture"}


def source_bytes(port, owner, document, asset):
    connection = HTTPConnection("127.0.0.1", port, timeout=8)
    try:
        body = json.dumps({"channel": "audio-editor:source-read", "args": [owner, document, asset]})
        connection.request("POST", "/api/bridge", body=body, headers={
            "Origin": f"http://127.0.0.1:{port}", "Content-Type": "application/json", "Accept": "audio/wav",
        })
        result = connection.getresponse()
        assert result.status == 200 and result.getheader("Content-Type") == "audio/wav"
        assert result.getheader("Cache-Control") == "no-store"
        return result.read()
    finally:
        connection.close()


def audio_position():
    subprocess.run(["xsel", "--clipboard", "--clear"], check=False, timeout=4)
    subprocess.run(["xdotool", "key", "ctrl+a", "ctrl+c"], check=True, timeout=5)
    time.sleep(.075)
    value = subprocess.run(["xsel", "--clipboard", "--output"], capture_output=True, text=True, timeout=4).stdout
    match = re.search(r"(\d+):(\d{2}\.\d{2})", value)
    return int(match[1]) * 60 + float(match[2]) if match else None


def enter_audio_workbench(window):
    activate(window)
    until(lambda: copy_contains("Add an inference source"), "initial Chat page is visible")
    x, y, _, _ = geometry(window)
    # Tool menus precede the workbench and its sidebar in current native chrome.
    y += 29
    click(x + 50, y + 215)  # Universe in the left rail.
    until(lambda: copy_contains("QUICK GENERATE"), "Universe opened to the v55 Movie default")
    click(x + 350, y + 55)  # Universe switcher.
    until(lambda: copy_contains("multitrack"), "Audio appears alongside Movie and Image")
    click(x + 350, y + 223)
    until(lambda: copy_contains("Make room for an idea."), "Image opens from the Movie default")
    click(x + 350, y + 55)
    until(lambda: copy_contains("multitrack"), "Audio appears in the Universe switcher")
    click(x + 350, y + 296)
    return x, y


def open_audio_workbench(window, *, decode_timeout=12):
    x, y = enter_audio_workbench(window)
    until(lambda: copy_contains("Synthetic source.wav"), "native Audio shows the WAV clip")
    until(lambda: copy_contains("WAV sources ready"), "native WebKit WAV decoding finished", timeout=decode_timeout)
    return x, y


def verify_playback(window):
    x, y = open_audio_workbench(window)
    until(lambda: audio_position() == 0, "initial playhead position")
    click(x + 310, y + 145)
    until(lambda: (audio_position() or 0) > .2, "native WebKit decoded audio and advanced its playhead")
    click(x + 310, y + 145)
    position = until(lambda: audio_position(), "pause retains the playhead")
    time.sleep(.25)
    assert audio_position() == position
    click(x + 345, y + 145)
    until(lambda: audio_position() == 0, "stop returns the playhead to zero")


@contextmanager
def run_package(bundle, root, env):
    port = unused_port()
    with launch([bundle / "antimatter"], root, env | {"ANTIMATTER_PORT": str(port)}) as (app, _):
        owner = until(lambda: authority(Path(env["TMPDIR"])), "Audio renderer authority")
        window = until(lambda: windows_named("Antimatter"), "Antimatter main window")[0]
        until(lambda: bridge(port, "desktop:window-state", owner).get("customChrome"), "configured client chrome is ready")
        yield port, owner, window
        bridge(port, "desktop:window-action", "close", owner)
        assert app.wait(timeout=12) == 0
    require_port_closed(port)


def audio_environment(root):
    display_keys = ("DISPLAY", "XAUTHORITY", "DBUS_SESSION_BUS_ADDRESS", "LD_LIBRARY_PATH", "XDG_DATA_DIRS")
    env = private_env(root / "native") | {key: os.environ[key] for key in display_keys if key in os.environ}
    profile = private_dir(root / "profile")
    # The fixture's pointer positions include the Antimatter title bar.
    put_private(profile / "desktop.json", b'{"version":1,"windowStyle":"custom"}')
    alsa = root / "silent-alsa.conf"
    alsa.write_text("pcm.!default { type null }\n")
    env.update({"ANTIMATTER_STATE_DIR": str(profile), "GDK_BACKEND": "x11", "GIO_USE_VFS": "local",
                "GSETTINGS_BACKEND": "memory", "GTK_USE_PORTAL": "0", "ALSA_CONFIG_PATH": str(alsa),
                "PULSE_SERVER": f"unix:{root / 'unused-pulse'}", "GST_PLUGIN_FEATURE_RANK": "pulsesink:0,pipewiresink:0,alsasink:400"})
    return env


def verify(bundle, root):
    env = audio_environment(root)
    profile = Path(env["ANTIMATTER_STATE_DIR"])
    picked = root / "Synthetic source.wav"
    source = build_wav(picked)
    asset_id = "asset-" + sha256(source).hexdigest() + ".wav"
    malformed = root / "Malformed source.wav"
    malformed.write_bytes(source[:256])

    with run_package(bundle, root, env) as (port, owner, window):
        def call(action, *args, **kwargs):
            return bridge(port, "audio-editor:" + action, owner, *args, **kwargs)

        def begin(revision, position=0):
            return call("source-begin", SESSION, revision, "track-1", position)

        def poll(receipt):
            reply = call("source-poll", receipt)
            return reply if reply["done"] else None

        other = "another-audio-session"
        bridge(port, "audio-editor:list", "", status=403)
        bridge(port, "setup:complete")
        assert call("create", SESSION, session(SESSION))["document"]["revision"] == 0
        call("create", other, session(other))
        call("create", "invalid-session", [], status=422)
        assert call("layout", {"documentId": SESSION}) == {"documentId": SESSION}
        assert len(call("list")) == 2

        receipt = begin(0, 0.125)
        call("source-poll", "f" * 48, status=422)
        select_path(DIALOG, picked, window)
        imported = until(lambda: poll(receipt), "native WAV import", timeout=25)["view"]
        document = imported["document"]
        assert document["revision"] == 1 and imported["canUndo"]
        assert document["clips"][0]["start"] == 0.125
        assert document["assets"] == [{"id": asset_id, "name": picked.name, "sampleRate": RATE, "channels": 2,
                                      "bitsPerSample": 16, "frames": int(DURATION * RATE), "duration": DURATION,
                                      "bytes": len(source), "format": "pcm"}]
        assert source_bytes(port, owner, SESSION, asset_id) == source
        call("source-read", other, asset_id, status=422)
        stored = profile / "audio-documents" / ("assets-" + SESSION) / asset_id
        assert stat.S_IMODE(stored.stat().st_mode) == 0o600 and stored.read_bytes() == source
        assert stat.S_IMODE((profile / "audio-documents" / (SESSION + ".json")).stat().st_mode) == 0o600

        race = begin(1)
        trimmed = document | {"clips": [document["clips"][0] | {"start": 0, "duration": 4.5}], "title": "Trimmed fixture"}
        bad = trimmed | {"clips": [document["clips"][0] | {"duration": 7000}]}
        call("commit", SESSION, 1, None, status=422)
        call("commit", SESSION, 1, bad, status=422)
        changed_asset = trimmed | {"assets": [document["assets"][0] | {"name": "Wrong source metadata"}]}
        call("commit", SESSION, 1, changed_asset, status=422)
        edited = call("commit", SESSION, 1, trimmed)["document"]
        assert edited["revision"] == 2 and edited["clips"][0]["duration"] == 4.5
        select_path(DIALOG, picked, window)
        until(lambda: not dialog_named(DIALOG), "stale WAV picker closed")

        pending_source = {"done": False, "path": None}
        wait_audio_rejection(port, owner, "source-poll", race, pending_source, "late WAV selection was refused")
        assert call("read", SESSION)["document"] == edited
        call("commit", SESSION, 1, trimmed, status=422)

        cancelled = begin(2)
        select_path(DIALOG, None, window)
        assert until(lambda: poll(cancelled), "cancelled WAV picker")["view"] is None
        rejected = begin(2)
        select_path(DIALOG, malformed, window)
        until(lambda: not dialog_named(DIALOG), "invalid WAV picker closed")
        wait_audio_rejection(port, owner, "source-poll", rejected, pending_source, "invalid WAV selection was refused")

        original = call("undo", SESSION, 2)
        assert original["document"]["title"] == document["title"] and original["canRedo"]
        empty = call("undo", SESSION, 3)
        assert not empty["document"]["clips"]
        call("source-read", SESSION, asset_id, status=422)
        assert stored.read_bytes() == source  # Undo leaves the source available to redo.
        assert call("redo", SESSION, 4)["document"]["clips"] == document["clips"]
        assert call("redo", SESSION, 5)["document"]["clips"] == edited["clips"]
        assert next(row for row in call("list") if row["id"] == SESSION)["duration"] == 4.5

    with run_package(bundle, root, env) as (port, owner, window):
        bridge(port, "audio-editor:read", "f" * 48, SESSION, status=403)
        state = bridge(port, "audio-editor:read", owner, SESSION)
        assert state["document"]["revision"] == 6 and state["document"]["title"] == "Trimmed fixture"
        assert bridge(port, "audio-editor:layout", owner)["documentId"] == SESSION
        assert source_bytes(port, owner, SESSION, asset_id) == source
        verify_playback(window)
        assert bridge(port, "audio-editor:undo", owner, SESSION, 6)["document"]["clips"] == document["clips"]


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--package", type=Path, default=DEFAULT_PACKAGE)
    parser.add_argument("--window-manager", type=Path, required=True)
    args = parser.parse_args()
    if not (os.environ.get("DISPLAY") and os.environ.get("DBUS_SESSION_BUS_ADDRESS")):
        parser.error("Run in an isolated X11 display and D-Bus session.")
    with tempfile.TemporaryDirectory(prefix="antimatter-audio-") as directory:
        manager = subprocess.Popen([args.window_manager], stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
        try:
            until(lambda: "window id" in xprop("-root", "_NET_SUPPORTING_WM_CHECK"), "private window manager")
            verify(args.package.resolve(), Path(directory))
        finally:
            manager.terminate()
            manager.wait(timeout=5)
    print("Native Audio imported a scoped synthetic WAV, preserved its exact bytes, and restored the edited timeline after restart.")
