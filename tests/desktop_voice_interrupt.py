#!/usr/bin/env python3
"""Interrupt real silent WebKit playback and enter a mock-only native Voice recording."""

import argparse
from contextlib import suppress
import json
import os
from pathlib import Path
import subprocess
from tempfile import TemporaryDirectory
from threading import Event
from time import monotonic, sleep

from desktop_about_window import windows_named, xprop
from desktop_client_chrome import geometry
from desktop_dictation import MODEL as MANUAL_MODEL, capture, transcription_server, xdo
from desktop_snitch_records import activate, click
from desktop_speech_output import MODEL as SPEECH_MODEL, local_voice
from desktop_voice_realtime import visible_text
from desktop_window_actions import authority, until
from elf_package import DEFAULT_PACKAGE, bridge, launch, packaged_server, private_env, require_port_closed, unused_port
from voice_realtime import FIRST, MODEL as LIVE_MODEL, SOURCE, THREAD, add_realtime_source, create_conversation, realtime_fixture

OPENING = "This is the reply to interrupt."
TAIL = "Keep these remaining words in chat alone."
NEXT = "A new reply can be spoken."


def verify(bundle, manager, root, auto):
    display = {key: os.environ[key] for key in ("DISPLAY", "XAUTHORITY", "DBUS_SESSION_BUS_ADDRESS",
                                               "XDG_DATA_DIRS", "LD_LIBRARY_PATH") if key in os.environ}
    alsa = root / "silent-alsa.conf"
    alsa.write_text("pcm.!default { type null }\n")
    env = private_env(root / "native") | display | {
        "ANTIMATTER_STATE_DIR": str(root / "profile"), "GDK_BACKEND": "x11",
        "ALSA_CONFIG_PATH": str(alsa), "PULSE_SERVER": f"unix:{root / 'unused-pulse'}",
        "GST_PLUGIN_FEATURE_RANK": "pulsesink:0,pipewiresink:0,alsasink:400",
    }
    release_reply = Event()
    requests = []

    def answer(handler, request):
        requests.append(request)
        if len(requests) > 1:
            handler.document({"choices": [{"message": {"content": NEXT}, "finish_reason": "stop"}]})
            return

        def event(text, reason=None):
            data = {"choices": [{"delta": {"content": text}, "finish_reason": reason}]}
            return b"data: " + json.dumps(data).encode() + b"\n\n"

        first = event(OPENING + " ")
        last = event(TAIL) + event("", "stop") + b"data: [DONE]\n\n"
        handler.send_response(200)
        handler.send_header("Content-Type", "text/event-stream")
        handler.send_header("Content-Length", str(len(first) + len(last)))
        handler.end_headers()
        with suppress(BrokenPipeError, ConnectionResetError):
            handler.wfile.write(first)
            handler.wfile.flush()
            assert release_reply.wait(20)
            handler.wfile.write(last)

    with (local_voice(wav_seconds=15, sample=4000, chat_reply=answer) as speech,
          realtime_fixture() as (live, peers, allow_ready, _),
          transcription_server() as (manual, wav_requests, _)):
        speech_url, _, spoken, _, _, unexpected = speech
        with packaged_server(bundle, root, env) as port:
            create_conversation(port)
            add_realtime_source(port, live)
            for model, url in ((MANUAL_MODEL, manual), (SPEECH_MODEL, speech_url)):
                bridge(port, "providers:add", {"id": model, "name": model, "kind": "openai-compatible",
                                               "protocol": "openai-chat", "baseUrl": url, "apiKey": "",
                                               "models": [{"id": model, "name": model}]})
            bridge(port, "model:set", SPEECH_MODEL, SPEECH_MODEL)
        manager_process = subprocess.Popen([manager], env=private_env(root / "manager") | display,
                                           stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
        try:
            until(lambda: "window id" in xprop("-root", "_NET_SUPPORTING_WM_CHECK"), "private window manager")
            port = unused_port()
            with launch([bundle / "antimatter"], root, env | {"ANTIMATTER_PORT": str(port)}) as (app, _):
                owner = until(lambda: authority(Path(env["TMPDIR"])), "native window authority")
                window = until(lambda: windows_named("Antimatter"), "main native window")[0]
                until(lambda: bridge(port, "desktop:window-state", owner).get("windowActions"), "native window ready")
                activate(window)
                until(lambda: visible_text("Live Voice fixture"), "fixture conversation loaded")
                bridge(port, "speech:configure", owner, {"sourceId": SPEECH_MODEL, "model": SPEECH_MODEL, "voice": "fixture-voice"})
                bridge(port, "dictation:configure", owner, {"sourceId": SOURCE if auto else MANUAL_MODEL,
                                                          "model": LIVE_MODEL if auto else MANUAL_MODEL})
                x, y, width, height = geometry(window)
                click(x + width - 163, y + height - 61)
                until(lambda: visible_text("Start microphone"), "Voice controls appeared")
                click(x + 575, y + height - 238)
                until(lambda: visible_text("Speaking new replies is on."), "local reply playback enabled")
                assert not visible_text("Interrupt & listen")
                if auto:
                    click(x + 775, y + height - 233)
                    sleep(0.2)
                    xdo("key", "Home", "Return")
                    sleep(0.25)
                    xdo("key", "Escape")

                def send_chat(text):
                    click(x + 440, y + height - 102)
                    xdo("key", "ctrl+a")
                    xdo("type", "--clearmodifiers", text)
                    xdo("key", "Return")

                send_chat("Start the synthetic voice answer.")
                until(lambda: spoken, "new reply was sent to the speech source")
                click(x + 700, y + 180)
                until(lambda: visible_text("Interrupt & listen"), "reply is actively playing")
                assert spoken == [OPENING] and not peers and not wav_requests
                assert not windows_named("Hold to Talk") and not windows_named("Live transcription")
                touched = monotonic()
                click(x + 930, y + height - 275)
                title = "Live transcription" if auto else "Hold to Talk"
                child = until(lambda: windows_named(title), "interrupt opened the selected native recorder")[0]
                assert monotonic() - touched < 8 and window in xprop("-id", child, "WM_TRANSIENT_FOR")
                release_reply.set()
                activate(child)
                exchange = next(Path(env["TMPDIR"]).glob("antimatter-elf.*/window-authority")).parent
                if auto:
                    peer = until(lambda: peers and peers[0], "handed off to the chosen realtime source")
                    cx, cy, _, _ = geometry(child)
                    until(lambda: visible_text("Connecting to the saved speech source"), "waits for realtime acknowledgement")
                    click(cx + 76, cy + 132)
                    assert json.loads((exchange / "dictation-request").read_text())["action"] == "open-live-voice"
                    assert not peer["bytes"]
                    allow_ready.set()
                    until(lambda: visible_text("Ready to listen."), "explicit microphone gesture enabled")
                    assert not peer["bytes"]
                    click(cx + 76, cy + 132)
                    until(lambda: peer["chunks"] >= 3, "actual mock PCM after explicit Start listening")
                    sleep(0.6)
                    xdo("key", "Escape")
                    until(lambda: not windows_named(title), "realtime recorder closed on Stop")
                    assert peer["closed"].wait(3)
                    expected_draft = FIRST
                else:
                    assert not wav_requests
                    capture(child, stop=True)
                    assert not wav_requests
                    expected_draft = None
                activate(window)
                click(x + 700, y + 180)
                until(lambda: visible_text(TAIL), "the interrupted reply still finishes in Chat")
                if expected_draft:
                    until(lambda: visible_text(expected_draft), "recorded speech appears only in the draft")
                assert spoken == [OPENING]
                assert visible_text("Stop speaking replies"), "the person's separate speech opt-in was preserved"
                send_chat("Ask for an unrelated reply.")
                until(lambda: NEXT in spoken, "subsequent unrelated reply still speaks")
                assert spoken == [OPENING, NEXT] and len(requests) == 2 and not unexpected
                bridge(port, "desktop:window-action", "close", owner)
                assert app.wait(timeout=12) == 0
            require_port_closed(port)
        finally:
            release_reply.set()
            manager_process.terminate()
            manager_process.wait(timeout=5)


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--package", type=Path, default=DEFAULT_PACKAGE)
    parser.add_argument("--window-manager", type=Path, required=True)
    args = parser.parse_args()
    if not os.environ.get("DISPLAY") or not os.environ.get("DBUS_SESSION_BUS_ADDRESS"):
        parser.error("Run in a private X11 display and session bus.")
    bundle = args.package.resolve(strict=True)
    symbols = subprocess.check_output(["readelf", "--dyn-syms", "-W", bundle / "lib/libnilwebview.so"], text=True)
    assert "nilwebview_fixture_uses_mock_capture" in symbols, "This fixture requires the separate mock capture provider."
    for auto in (True, False):
        with TemporaryDirectory(prefix="antimatter-native-voice-interrupt-") as temp:
            verify(bundle, args.window_manager, Path(temp), auto)
    print("Native interruption handed silent reply playback to Auto detect and Hold to talk, with no microphone before its trusted gesture.")
