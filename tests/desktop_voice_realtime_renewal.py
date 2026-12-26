#!/usr/bin/env python3
"""Verify full-length native realtime microphone renewal through a private mock WSS peer."""

from argparse import ArgumentParser
from base64 import b64decode
import json
import os
from pathlib import Path
import subprocess
from tempfile import TemporaryDirectory
from threading import Event
from time import monotonic, monotonic_ns, sleep

from desktop_about_window import windows_named, xprop
from desktop_client_chrome import geometry
from desktop_dictation import xdo
from desktop_snitch_records import activate, click
from desktop_voice_realtime import visible_text
from desktop_window_actions import authority, until
from elf_package import bridge, launch, packaged_server, private_env, unused_port
from movie_media import put_private
from voice_realtime import MODEL, SOURCE, THREAD, add_realtime_source, create_conversation, final, realtime_fixture


def verify(bundle, manager_path, root, mode):
    display = {key: os.environ[key] for key in ("DISPLAY", "XAUTHORITY", "DBUS_SESSION_BUS_ADDRESS",
                                               "LD_LIBRARY_PATH", "XDG_DATA_DIRS") if key in os.environ}
    assert {"DISPLAY", "XAUTHORITY", "DBUS_SESSION_BUS_ADDRESS"} <= display.keys()
    certificates = root / "ca"
    certificates.mkdir(mode=0o700)
    profile = root / "profile"
    credential = "private-renewable-realtime-test"
    env = private_env(root / "native") | display | {
        "ANTIMATTER_STATE_DIR": str(profile), "ANTIMATTER_CA_FILE": str(certificates / "root.pem"),
        "GDK_BACKEND": "x11", "GIO_USE_VFS": "local", "GSETTINGS_BACKEND": "memory",
    }
    clear_ack = Event()
    clear_ack.set()
    voice = {"mode": "auto", "automatic": [], "held": []}

    def words(peer, label, text, *, committed=False):
        state = {"type": "input_audio_buffer.committed" if committed else "input_audio_buffer.speech_started",
                 "item_id": label}
        peer.send_event(state)
        peer.send_event(final(label, text))

    def event_for(peer, stats, event):
        kind = event["type"]
        if kind == "input_audio_buffer.clear":
            assert event == {"type": kind}
            stats["clears"] += 1
            stats["chunks_at_clear"] = stats["chunks"]
            assert clear_ack.wait(8)
            peer.send_event({"type": "input_audio_buffer.cleared"})
            return
        if kind == "input_audio_buffer.commit":
            assert event == {"type": kind}
            stats["commits"] += 1
            key = f"held-{stats['commits']}"
            text = f"Private held turn {stats['commits']}."
            voice["held"].append(text)
            words(peer, key, text, committed=True)
            return
        assert kind == "input_audio_buffer.append" and set(event) == {"type", "audio"}
        pcm = b64decode(event["audio"], validate=True)
        assert 0 < len(pcm) <= 32000 and len(pcm) % 2 == 0
        stats["chunks"] += 1
        stats["last_pcm"] = monotonic()
        stats["has_signal"] = stats.get("has_signal", False) or any(pcm)
        if voice["mode"] == "auto" and stats["chunks"] % 23 == 1:
            key = f"auto-{stats['chunks']}"
            text = f"Private automatic turn {stats['chunks']}."
            voice["automatic"].append(text)
            words(peer, key, text)

    with realtime_fixture(certificates=certificates, api_key=credential, on_event=event_for) as (endpoint, peers, ready, _):
        with packaged_server(bundle, root, env) as port:
            create_conversation(port)
            add_realtime_source(port, endpoint, credential)
        manager = subprocess.Popen([manager_path], env=private_env(root / "manager") | display,
                                   stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
        try:
            until(lambda: "window id" in xprop("-root", "_NET_SUPPORTING_WM_CHECK"), "private window manager")
            port = unused_port()
            with launch([bundle / "antimatter"], root, env | {"ANTIMATTER_PORT": str(port)}) as (app, _):
                owner = until(lambda: authority(Path(env["TMPDIR"])), "native main window authority")
                main = until(lambda: windows_named("Antimatter"), "private main window")[0]
                until(lambda: bridge(port, "desktop:window-state", owner).get("windowActions"), "native window ready")
                activate(main)
                until(lambda: visible_text("Live Voice fixture"), "saved synthetic conversation visible")
                selected = {"sourceId": SOURCE, "model": MODEL, "inputMode": "realtime", "allowRemote": True}
                bridge(port, "providers:credential-replace", {"id": SOURCE, "apiKey": credential})
                assert bridge(port, "dictation:configure", owner, selected)["allowRemote"]
                x, y, width, height = geometry(main)
                click(x + width - 163, y + height - 61)
                until(lambda: visible_text("Start microphone"), "Voice panel is open")
                click(x + width - 154, y + height - 202)
                child = until(lambda: windows_named("Live transcription"), "opened the native live recorder")[0]
                assert main in xprop("-id", child, "WM_TRANSIENT_FOR")
                state = until(lambda: peers and peers[0], "one private WSS connection")
                assert state["configured"].wait(4)
                exchange = next(Path(env["TMPDIR"]).glob("antimatter-elf.*/window-authority")).parent

                def status():
                    return json.loads((exchange / "dictation-status").read_bytes())

                def draft():
                    return bridge(port, "conversations:load")["drafts"][THREAD]["text"]

                activate(child)
                assert state["chunks"] == 0
                ready.set()
                until(lambda: visible_text("Ready to listen."), "source acknowledgement enables native Start")
                cx, cy, _, _ = geometry(child)
                click(cx + 78, cy + 132)
                until(lambda: state["has_signal"] if state["chunks"] else False, "explicit Start produces mock PCM")
                initial = until(lambda: status().get("renewableUntil"), "native renewable microphone active")
                receipt = status()["id"]
                until(lambda: len(voice["automatic"]) >= 2 and voice["automatic"][1] in draft(), "two separate native Auto turns")

                clear_ack.clear()
                click(cx + 171, cy + 132)
                until(lambda: state["clears"] == 1, "Mute clears WSS audio")
                muted_chunks = state["chunks_at_clear"]
                sleep(.55)
                assert state["chunks"] == muted_chunks
                clear_ack.set()
                until(lambda: visible_text("Microphone muted."), "Mute remains after acknowledgement")
                assert state["chunks"] == muted_chunks
                click(cx + 171, cy + 132)
                until(lambda: state["chunks"] > muted_chunks and visible_text("Listening for speech"),
                      "unmuting resumes the original WSS peer")

                def hold_space():
                    xdo("mousemove", str(cx + 73), str(cy + 132), "mousedown", "1")

                def switch_capture(next_mode):
                    voice["mode"] = next_mode
                    clears = state["clears"]
                    click(cx + 119, cy + 221)
                    xdo("key", "End" if next_mode == "hold" else "Home", "Return")
                    until(lambda: state["clears"] == clears + 1, "changed mode cleared the prior generation")
                    expected = "Hold to talk." if next_mode == "hold" else "Listening for speech"
                    until(lambda: visible_text(expected), f"switched the same recorder to {next_mode}")

                if mode == "hold":
                    switch_capture("hold")
                    hold_space()
                    sleep(.65)
                    xdo("mouseup", "1")
                    until(lambda: len(voice["held"]) == 1 and voice["held"][-1] in draft(), "initial held turn delivered")
                    switch_capture("auto")
                    until(lambda: initial - monotonic_ns() // 1_000_000 <= 37500,
                          "approaching initial deadline before switching input", timeout=280)
                    switch_capture("hold")
                    before_hold = state["chunks"]
                    sleep(.55)
                    assert state["chunks"] == before_hold
                    hold_space()
                    until(lambda: state["chunks"] > before_hold, "physical Hold started the new generation")

                def renewal():
                    row = status()
                    if state["closed"].is_set() or row["phase"] == "closed":
                        raise AssertionError(f"native recorder closed before renewal: {row['error']}; {state['chunks']} PCM chunks")
                    return row if row.get("renewedRequest") and row.get("renewableUntil", 0) > initial else None

                renewed = until(renewal, "the active native capture extended its five-minute lease", timeout=300)
                assert renewed["id"] == receipt

                def still_capturing():
                    return state["last_pcm"] * 1000 > initial and state["last_pcm"] > monotonic() - 2

                until(still_capturing, "fresh private WSS PCM after the original deadline", timeout=65)
                assert windows_named("Live transcription") == [child]
                assert len(peers) == 1 and status()["id"] == receipt

                if mode == "hold":
                    xdo("mouseup", "1")
                    until(lambda: len(voice["held"]) == 2 and voice["held"][-1] in draft(), "post-deadline Hold delivered its text once")
                    until(lambda: visible_text("Hold to talk."), "same live recorder is idle after commit")
                    hold_space()
                    sleep(.6)
                    xdo("mouseup", "1")
                    until(lambda: len(voice["held"]) == 3 and voice["held"][-1] in draft(), "next held turn reached the same draft")
                    xdo("windowminimize", main)
                else:
                    expected = len(voice["automatic"]) + 1
                    until(lambda: len(voice["automatic"]) >= expected and voice["automatic"][-1] in draft(),
                          "post-deadline automatic turn delivered", timeout=15)
                    saved = json.loads((profile / "voice-local.json").read_bytes())
                    put_private(profile / "voice-local.json", json.dumps(saved | {"model": "different-private-model"}).encode())
                assert state["closed"].wait(6), "revocation closed the original local WSS connection"
                until(lambda: not windows_named("Live transcription"), "scope or presentation revocation closed the native recorder")
                if mode == "hold":
                    activate(main)
                    sleep(.5)
                    assert not windows_named("Live transcription")
                assert len(peers) == 1 and app.poll() is None
        finally:
            clear_ack.set()
            manager.terminate()
            manager.wait(timeout=5)


if __name__ == "__main__":
    parser = ArgumentParser(description=__doc__)
    parser.add_argument("--package", type=Path, required=True)
    parser.add_argument("--window-manager", type=Path, required=True)
    parser.add_argument("--mode", choices=("auto", "hold"), required=True)
    args = parser.parse_args()
    bundle = args.package.resolve(strict=True)
    symbols = subprocess.check_output(["readelf", "--dyn-syms", "-W", bundle / "lib/libnilwebview.so"], text=True)
    assert "nilwebview_fixture_uses_mock_capture" in symbols
    with TemporaryDirectory(prefix=f"antimatter-realtime-renewal-{args.mode}-") as temporary:
        verify(bundle, args.window_manager.resolve(strict=True), Path(temporary), args.mode)
    print(f"Native realtime {args.mode} passed renewal, continuous WSS turns and revocation.")
