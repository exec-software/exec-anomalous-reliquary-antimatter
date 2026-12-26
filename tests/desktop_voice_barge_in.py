#!/usr/bin/env python3
"""Check the Auto detect playback gate with silent output and WebKit's mock microphone."""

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
from desktop_dictation import xdo
from desktop_snitch_records import activate, click
from desktop_speech_output import MODEL as SPEECH_MODEL, local_voice
from desktop_voice_interrupt import NEXT, OPENING, TAIL
from desktop_voice_realtime import visible_text
from desktop_window_actions import authority, until
from elf_package import bridge, launch, packaged_server, private_env, require_port_closed, unused_port
from voice_realtime import MODEL, RESUMED, SOURCE, THREAD, add_realtime_source, create_conversation, realtime_fixture


def verify(bundle, manager, root):
    display = {key: os.environ[key] for key in ("DISPLAY", "XAUTHORITY", "DBUS_SESSION_BUS_ADDRESS",
                                               "XDG_DATA_DIRS", "LD_LIBRARY_PATH") if key in os.environ}
    alsa = root / "silent-alsa.conf"
    alsa.write_text("pcm.!default { type null }\n")
    env = private_env(root / "native") | display | {
        "ANTIMATTER_STATE_DIR": str(root / "profile"), "GDK_BACKEND": "x11",
        "ALSA_CONFIG_PATH": str(alsa), "PULSE_SERVER": f"unix:{root / 'unused-pulse'}",
        "GST_PLUGIN_FEATURE_RANK": "pulsesink:0,pipewiresink:0,alsasink:400",
    }
    requests = []
    first = Event()
    last = Event()

    def answer(handler, request):
        requests.append(request)
        if len(requests) > 1:
            handler.document({"choices": [{"message": {"content": NEXT}, "finish_reason": "stop"}]})
            return

        def event(text, reason=None):
            data = {"choices": [{"delta": {"content": text}, "finish_reason": reason}]}
            return b"data: " + json.dumps(data).encode() + b"\n\n"

        opening = event(OPENING + " ")
        tail = event(TAIL) + event("", "stop") + b"data: [DONE]\n\n"
        handler.send_response(200)
        handler.send_header("Content-Type", "text/event-stream")
        handler.send_header("Content-Length", str(len(opening) + len(tail)))
        handler.end_headers()
        with suppress(BrokenPipeError, ConnectionResetError):
            assert first.wait(20)
            handler.wfile.write(opening)
            handler.wfile.flush()
            assert last.wait(20)
            handler.wfile.write(tail)

    with local_voice(wav_seconds=15, sample=4000, chat_reply=answer) as speech, \
            realtime_fixture() as (live, peers, allow_ready, allow_final):
        speech_url, _, spoken, _, _, unexpected = speech
        with packaged_server(bundle, root, env) as port:
            create_conversation(port)
            add_realtime_source(port, live)
            bridge(port, "providers:add", {"id": SPEECH_MODEL, "name": SPEECH_MODEL, "kind": "openai-compatible",
                                           "protocol": "openai-chat", "baseUrl": speech_url, "apiKey": "",
                                           "models": [{"id": SPEECH_MODEL, "name": SPEECH_MODEL}]})
            bridge(port, "model:set", SPEECH_MODEL, SPEECH_MODEL)
        with subprocess.Popen([manager], env=private_env(root / "manager") | display,
                              stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL) as desktop:
            try:
                until(lambda: "window id" in xprop("-root", "_NET_SUPPORTING_WM_CHECK"), "isolated window manager")
                port = unused_port()
                with launch([bundle / "antimatter"], root, env | {"ANTIMATTER_PORT": str(port)}) as (app, _):
                    owner = until(lambda: authority(Path(env["TMPDIR"])), "native main authority")
                    window = until(lambda: windows_named("Antimatter"), "native main window")[0]
                    until(lambda: bridge(port, "desktop:window-state", owner).get("windowActions"), "native window ready")
                    activate(window)
                    until(lambda: visible_text("Live Voice fixture"), "fixture conversation loaded")
                    bridge(port, "speech:configure", owner, {"sourceId": SPEECH_MODEL, "model": SPEECH_MODEL, "voice": "fixture-voice"})
                    bridge(port, "dictation:configure", owner, {"sourceId": SOURCE, "model": MODEL})
                    x, y, width, height = geometry(window)
                    click(x + width - 163, y + height - 61)
                    until(lambda: visible_text("Start microphone"), "Voice controls appeared")
                    click(x + 575, y + height - 238)
                    until(lambda: visible_text("Speaking new replies is on."), "speech output was explicitly enabled")
                    click(x + 775, y + height - 233)
                    sleep(.2)
                    xdo("key", "Home", "Return")
                    sleep(.25)
                    xdo("key", "Escape")

                    def send_chat(text):
                        click(x + 440, y + height - 102)
                        xdo("key", "ctrl+a")
                        xdo("type", "--clearmodifiers", text)
                        xdo("key", "Return")

                    send_chat("Start the synthetic voice answer.")
                    until(lambda: requests, "the first chat request is held before narration")
                    click(x + 443, y + height - 233)
                    child = until(lambda: windows_named("Live transcription"), "native Auto detect recorder")[0]
                    activate(child)
                    peer = until(lambda: peers and peers[0], "private ASR connected")
                    assert peer["configured"].wait(4)
                    allow_ready.set()
                    allow_final.set()
                    until(lambda: visible_text("Ready to listen."), "explicit microphone gesture available")
                    assert not peer["bytes"] and not spoken
                    exchange = next(Path(env["TMPDIR"]).glob("antimatter-elf.*/window-authority")).parent
                    child_token = json.loads((exchange / "dictation-request").read_text())["token"]
                    bridge(port, "dictation:live-playback-channel", owner, status=403)
                    bridge(port, "dictation:live-playback-channel", child_token, status=422)
                    cx, cy, _, _ = geometry(child)
                    click(cx + 76, cy + 132)
                    until(lambda: peer["chunks"] >= 3, "armed native mock microphone")
                    recording = json.loads((exchange / "dictation-status").read_text())["id"]
                    channel = bridge(port, "dictation:live-playback-channel", child_token)
                    assert len(channel) == 48 and channel not in (owner, recording, child_token)
                    click(cx + 177, cy + 132)
                    until(lambda: visible_text("Microphone muted."), "the recorder muted before playback")
                    during = peer["chunks"]
                    first.set()
                    try:
                        until(lambda: spoken == [OPENING], "gated narration was requested")
                    except AssertionError:
                        saved = bridge(port, "conversations:load")
                        assistant = [row["content"] for thread in saved["threads"] if thread["id"] == THREAD
                                     for row in thread["messages"] if row["role"] == "assistant"]
                        raise AssertionError(f"Expected the first narration. Speech requests: {spoken!r}. Reply: {assistant!r}") from None
                    until(lambda: visible_text("Interrupt & listen"), "the armed child acknowledged actual playback")
                    sleep(.6)
                    assert peer["chunks"] == during and visible_text("Interrupt & listen")
                    started = monotonic()
                    click(cx + 177, cy + 132)
                    until(lambda: visible_text("Reply interrupted."), "mock speech automatically interrupts the reply", timeout=12)
                    assert monotonic() - started < 12
                    until(lambda: peer["chunks"] > during, "the same recorder forwarded onset after playback stopped")
                    assert json.loads((exchange / "dictation-status").read_text())["id"] == recording
                    assert len(requests) == 1
                    last.set()
                    xdo("key", "Escape")
                    until(lambda: not windows_named("Live transcription"), "explicit Stop closed the original recorder")
                    assert peer["closed"].wait(3)
                    bridge(port, "dictation:live-playback-channel", child_token, status=403)
                    activate(window)
                    click(x + 700, y + 180)
                    until(lambda: visible_text(TAIL), "the interrupted reply still finishes in Chat")
                    until(lambda: visible_text(RESUMED), "the new transcript stays in the editable draft")
                    assert spoken == [OPENING]
                    send_chat("Ask for an unrelated reply.")
                    until(lambda: NEXT in spoken, "unrelated later reply still speaks")
                    assert spoken == [OPENING, NEXT] and len(requests) == 2 and not unexpected
                    saved = bridge(port, "conversations:load")
                    assert sum(row["role"] == "user" for thread in saved["threads"] if thread["id"] == THREAD for row in thread["messages"]) == 2
                    bridge(port, "desktop:window-action", "close", owner)
                    assert app.wait(timeout=12) == 0
                require_port_closed(port)
            finally:
                first.set()
                last.set()
                desktop.terminate()
                desktop.wait(timeout=5)


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--package", type=Path, required=True)
    parser.add_argument("--window-manager", type=Path, required=True)
    args = parser.parse_args()
    if not os.environ.get("DISPLAY") or not os.environ.get("DBUS_SESSION_BUS_ADDRESS"):
        parser.error("Run in a private X11 display and session bus.")
    bundle = args.package.resolve(strict=True)
    symbols = subprocess.check_output(["readelf", "--dyn-syms", "-W", bundle / "lib/libnilwebview.so"], text=True)
    assert "nilwebview_fixture_uses_mock_capture" in symbols, "This fixture requires the separate mock capture provider."
    with TemporaryDirectory(prefix="antimatter-voice-barge-in-") as temp:
        verify(bundle, args.window_manager, Path(temp))
    print("An authorized Auto detect recording interrupted only the current spoken reply and continued using the same mock microphone.")
