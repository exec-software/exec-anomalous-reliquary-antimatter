#!/usr/bin/env python3
"""Round-trip a v55 portable Audio project through native WebKit and GTK."""

import argparse
from base64 import b64decode, b64encode
from hashlib import sha256
import io
import json
import os
from pathlib import Path
import stat
import subprocess
import tempfile
import wave

from desktop_about_window import xprop
from desktop_audio_workbench import (
    DURATION, RATE, audio_environment, audio_position, build_wav, enter_audio_workbench, run_package, session, source_bytes,
)
from desktop_file_picker import dialog_named, select_path
from desktop_snitch_records import click, copy_contains
from desktop_window_actions import until
from elf_package import DEFAULT_PACKAGE, packaged_server, request
from smoke import bridge


OPEN = "Open Antimatter audio project"
SAVE = "Export editable audio session"
PORTABLE_LIMIT = 192 * 1024 * 1024


def wav_asset(samples, name, rate, channels, bits, frames):
    return {"id": "asset-" + sha256(samples).hexdigest() + ".wav", "name": name,
            "sampleRate": rate, "channels": channels, "bitsPerSample": bits,
            "frames": frames, "duration": frames / rate, "bytes": len(samples), "format": "pcm"}


def v55_fixture(root, envelope_bytes=0):
    clip_bytes = build_wav(root / "Synthetic source.wav")
    unused = io.BytesIO()
    with wave.open(unused, "wb") as wav:
        wav.setparams((1, 3, 44100, 0, "NONE", "not compressed"))
        wav.writeframes(b"\x00\xf0\x01" * 552)
    unused_bytes = unused.getvalue()
    asset = wav_asset(clip_bytes, "Synthetic source.wav", RATE, 2, 16, int(RATE * DURATION))
    unused_asset = wav_asset(unused_bytes, "Unused 24-bit.wav", 44100, 1, 24, 552)
    document = session("audio-v55-example") | {
        "revision": 7, "title": "Portable Audio fixture", "tempo": 93,
        "timeSignature": {"numerator": 7, "denominator": 8},
        "createdAt": "2025-04-23T12:00:00.000Z", "updatedAt": "2025-04-25T12:00:00.000Z",
        "assets": [asset, unused_asset],
        "clips": [{"id": "clip-original", "name": asset["name"], "assetId": asset["id"], "trackId": "track-1",
                   "start": .25, "offset": .125, "duration": 3.5, "gain": .75, "fadeIn": .06, "fadeOut": .1}],
    }
    data = {asset["id"]: clip_bytes, unused_asset["id"]: unused_bytes}
    portable = {"format": "antimatter-audio", "version": 1, "document": document, "assets": {
        asset["id"]: "data:audio/wave;base64," + b64encode(clip_bytes).decode("ascii"),
        unused_asset["id"]: "data:audio/x-wav;base64," + b64encode(unused_bytes).decode("ascii"),
    }}
    path = root / "Tracked v55 schema.antaudio"
    path.write_text(json.dumps(portable, separators=(",", ":")), encoding="utf-8")
    remaining = envelope_bytes - path.stat().st_size
    if remaining > 0:
        padding = b" " * (1024 * 1024)
        with path.open("ab") as output:
            while remaining >= len(padding):
                output.write(padding)
                remaining -= len(padding)
            output.write(padding[:remaining])
        assert path.stat().st_size == envelope_bytes
    assert path.stat().st_size > 1024 * 1024
    return path, portable, data


def verify(bundle, root, envelope_bytes=0):
    path, portable, sources = v55_fixture(root, envelope_bytes)
    profile = root / "profile"
    env = audio_environment(root)
    with packaged_server(bundle, root, env) as port:
        bridge(port, "setup:complete")

    with run_package(bundle, root, env) as (port, owner, window):
        def call(action, *args, **kwargs):
            return bridge(port, "audio-editor:" + action, owner, *args, **kwargs)

        def open_path(path):
            selection = call("project-open")
            select_path(OPEN, path, window)
            return selection

        def settle(receipt):
            reply = call("project-poll", receipt)
            return reply if reply["done"] else None

        def reject(receipt):
            def poll():
                status, raw = request(port, "POST", "/api/bridge", headers={
                    "Origin": f"http://127.0.0.1:{port}", "Content-Type": "application/json",
                }, body=json.dumps({"channel": "audio-editor:project-poll", "args": [owner, receipt]}))
                reply = json.loads(raw)
                if status == 422:
                    assert reply["ok"] is False and reply["error"]
                    return True
                assert status == 200 and reply["ok"] and not reply["result"]["done"], (status, reply)
                return None

            until(poll, "portable Audio project was rejected")

        def listed():
            return {row["id"] for row in call("list")}

        bridge(port, "audio-editor:project-open", "f" * 48, status=403)
        actual_x, actual_y = enter_audio_workbench(window)
        until(lambda: copy_contains("Create audio session"), "Audio workbench with no open session")
        click(actual_x + 489, actual_y + 104)  # Open audio project.
        select_path(OPEN, path, window)
        until(lambda: copy_contains("Synthetic source.wav"), "native WebKit shows imported Audio clip", timeout=60)
        until(lambda: copy_contains("WAV sources ready"), "WebKit decoded the selected project's WAV")
        click(actual_x + 311, actual_y + 154)
        until(lambda: (audio_position() or 0) > .3, "a reopened project plays through real WebKit")
        click(actual_x + 350, actual_y + 154)

        first, = listed()
        first_view = call("read", first)
        document = first_view["document"]
        assert first.startswith("audio-") and first != portable["document"]["id"]
        assert document["revision"] == 0 and not first_view["canUndo"] and not first_view["canRedo"]
        assert document["createdAt"] != portable["document"]["createdAt"]
        for key in ("title", "tempo", "timeSignature", "tracks", "clips", "assets"):
            assert document[key] == portable["document"][key], key
        assert stat.S_IMODE((profile / "audio-documents" / f"{first}.json").stat().st_mode) == 0o600
        for digest, contents in sources.items():
            assert source_bytes(port, owner, first, digest) == contents
            owned = profile / "audio-documents" / f"assets-{first}" / digest
            assert stat.S_IMODE(owned.stat().st_mode) == 0o600

        cancelled = open_path(None)
        assert until(lambda: settle(cancelled), "canceled project open")["view"] is None
        assert listed() == {first}

        destination = root / "Saved session.antaudio"
        click(actual_x + 1074, actual_y + 104)  # Export audio project.
        select_path(SAVE, destination, window)
        until(destination.exists, "native WebKit portable project saved", timeout=30)
        assert stat.S_IMODE(destination.stat().st_mode) == 0o600
        saved = json.loads(destination.read_bytes())
        assert saved["format"] == "antimatter-audio" and saved["version"] == 1
        assert set(saved) == {"format", "version", "document", "assets"}
        assert saved["document"] == document and set(saved["assets"]) == set(sources)
        for digest, data_url in saved["assets"].items():
            assert data_url.startswith("data:audio/wav;base64,")
            assert b64decode(data_url.split(",", 1)[1], validate=True) == sources[digest]

        reopened = open_path(destination)
        second_view = until(lambda: settle(reopened), "saved project opened again", timeout=30)["view"]
        second = second_view["document"]["id"]
        assert second != first and listed() == {first, second}
        assert second_view["document"]["clips"] == document["clips"]
        assert second_view["document"]["revision"] == 0 and not second_view["canUndo"]

        cancelled_save = call("project-save", first, 0)
        select_path(SAVE, None, window)
        assert until(lambda: settle(cancelled_save), "canceled project save")["saved"] is False

        damaged = root / "Damaged project.antaudio"
        digest = next(iter(sources))
        modified = bytearray(sources[digest])
        modified[-1] ^= 1  # Same header and metadata, wrong SHA-256.
        damaged.write_text(json.dumps(saved | {"assets": saved["assets"] | {
            digest: "data:audio/wav;base64," + b64encode(modified).decode("ascii"),
        }}), encoding="utf-8")
        before = set((profile / "audio-documents").iterdir())
        rejected = open_path(damaged)
        until(lambda: not dialog_named(OPEN), "damaged project picker closed")
        reject(rejected)
        assert set((profile / "audio-documents").iterdir()) == before

        path_source = root / "External source.antaudio"
        path_source.write_text(json.dumps(saved | {"assets": saved["assets"] | {digest: str(path)}}), encoding="utf-8")
        refused = open_path(path_source)
        until(lambda: not dialog_named(OPEN), "path-referencing project picker closed")
        reject(refused)
        assert set((profile / "audio-documents").iterdir()) == before

        size_mismatch = root / "Mismatched WAV metadata.antaudio"
        rows = saved["document"]["assets"]
        size_mismatch.write_text(json.dumps(saved | {"document": saved["document"] | {
            "assets": [rows[0], rows[1] | {"bitsPerSample": 16}],
        }}), encoding="utf-8")
        refused = open_path(size_mismatch)
        until(lambda: not dialog_named(OPEN), "metadata-mismatched project picker closed")
        reject(refused)
        assert set((profile / "audio-documents").iterdir()) == before

        oversized = root / "Oversized project.antaudio"
        with oversized.open("wb") as large:
            large.truncate(PORTABLE_LIMIT + 1)  # Sparse fixture; the importer checks its length first.
        too_large = open_path(oversized)
        until(lambda: not dialog_named(OPEN), "oversized project picker closed")
        reject(too_large)
        assert set((profile / "audio-documents").iterdir()) == before

        rival = root / "Existing project.antaudio"
        receipt = call("project-save", first, 0)
        call("source-poll", receipt, status=422)
        select_path(SAVE, rival, window)
        until(lambda: not dialog_named(SAVE), "no-clobber picker closed")
        rival.write_bytes(b"existing file")
        inode = rival.stat().st_ino
        reject(receipt)
        assert rival.stat().st_ino == inode and rival.read_bytes() == b"existing file"

        stale = call("project-save", first, 0)
        call("commit", first, 0, document | {"title": "Changed while choosing"})
        stale_path = root / "Stale export.antaudio"
        select_path(SAVE, stale_path, window)
        until(lambda: not dialog_named(SAVE), "stale project picker closed")
        reject(stale)
        assert not stale_path.exists()


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--package", type=Path, default=DEFAULT_PACKAGE)
    parser.add_argument("--window-manager", type=Path, required=True)
    parser.add_argument("--full-size-envelope", action="store_true",
                        help="pad the v55 fixture with JSON whitespace to the 192 MiB import limit")
    args = parser.parse_args()
    if not (os.environ.get("DISPLAY") and os.environ.get("DBUS_SESSION_BUS_ADDRESS")):
        parser.error("Run in an isolated X11 display and D-Bus session.")
    with tempfile.TemporaryDirectory(prefix="antimatter-portable-audio-") as directory:
        manager = subprocess.Popen([args.window_manager], stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
        try:
            until(lambda: "window id" in xprop("-root", "_NET_SUPPORTING_WM_CHECK"), "private window manager")
            verify(args.package.resolve(), Path(directory), PORTABLE_LIMIT if args.full_size_envelope else 0)
        finally:
            manager.terminate()
            manager.wait(timeout=5)
    print("Native Audio opened, played and saved a v55-compatible editable project with byte-identical WAV sources.")
