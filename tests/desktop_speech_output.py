#!/usr/bin/env python3
"""Run local speech and real silent WAV playback in an isolated Antimatter window."""

import argparse
from contextlib import contextmanager
from http.client import HTTPConnection
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
import io
import json
import os
from pathlib import Path
import struct
import subprocess
import tempfile
from threading import Event, Thread
import wave

from desktop_about_window import windows_named, xprop
from desktop_client_chrome import geometry
from desktop_dictation import xdo
from desktop_snitch_records import activate, click, copy_contains
from desktop_window_actions import authority, until
from elf_package import DEFAULT_PACKAGE, launch, packaged_server, private_env, require_port_closed, unused_port
from smoke import bridge

THREAD = "speech-fixture"
MODEL = "fixture-speech"
OLD = "An older message stays silent."
ANSWER = "The fixture has one answer sentence."
TOOL_MARKER = "SYNTHETIC-CODE-MUST-STAY-SILENT"


@contextmanager
def local_voice(*, wav_seconds=0.4, sample=0, chat_reply=None, playback_gate=None):
    buffer = io.BytesIO()
    with wave.open(buffer, "wb") as audio:
        audio.setnchannels(1)
        audio.setsampwidth(2)
        audio.setframerate(24000)
        audio.writeframes(struct.pack("<h", sample) * round(24000 * wav_seconds))
    sealed = buffer.getvalue()
    streaming = sealed[:4] + struct.pack("<I", 0xffffffff) + sealed[8:40] + struct.pack("<I", 0xffffffff) + sealed[44:]
    spoken = []
    slow = Event()
    release = Event()
    unexpected = []

    class Fixture(BaseHTTPRequestHandler):
        def log_message(self, *_args):
            pass

        def payload(self, payload, media, code=200, **headers):
            self.send_response(code)
            self.send_header("Content-Type", media)
            self.send_header("Content-Length", str(len(payload)))
            for key, value in headers.items():
                self.send_header(key, value)
            self.end_headers()
            try:
                self.wfile.write(payload)
            except (BrokenPipeError, ConnectionResetError):
                pass

        def document(self, value):
            self.payload(json.dumps(value).encode(), "application/json")

        def do_GET(self):
            if self.path == "/v1/models":
                self.document({"data": [{"id": MODEL}]})
            else:
                unexpected.append(self.path)
                self.send_error(404)

        def do_POST(self):
            data = json.loads(self.rfile.read(int(self.headers["Content-Length"])))
            assert self.headers.get("Authorization") is None
            if self.path == "/v1/chat/completions":
                assert data["model"] == MODEL
                if chat_reply is not None:
                    chat_reply(self, data)
                    return
                self.document({"choices": [{"message": {"content": ANSWER + f"\n\n```text\n{TOOL_MARKER}\n```",
                                                         "reasoning_content": "SYNTHETIC-REASONING"},
                                            "finish_reason": "stop"}]})
                return
            assert self.path == "/v1/audio/speech"
            assert data == {"model": MODEL, "voice": "fixture-voice", "input": data["input"], "response_format": "wav"}
            spoken.append(data["input"])
            if data["input"] == "Slow speech":
                slow.set()
                release.wait(timeout=12)
            if data["input"] == "Redirected speech":
                self.payload(b"", "text/plain", 302, Location="/must-never-follow")
            elif data["input"] == "Malformed speech":
                self.payload(b"not a WAV", "audio/wav")
            elif playback_gate is not None and ANSWER in data["input"]:
                began, finish = playback_gate
                self.send_response(200)
                self.send_header("Content-Type", "audio/x-wav")
                self.send_header("Content-Length", str(len(streaming)))
                self.end_headers()
                midpoint = 44 + (len(streaming) - 44) // 4 * 2
                try:
                    self.wfile.write(streaming[:midpoint])
                    self.wfile.flush()
                    began.set()
                    if finish.wait(12):
                        self.wfile.write(streaming[midpoint:])
                except (BrokenPipeError, ConnectionResetError):
                    pass
            else:
                self.payload(streaming, "audio/x-wav")

    with ThreadingHTTPServer(("127.0.0.1", 0), Fixture) as source:
        polling_thread = Thread(target=source.serve_forever, daemon=True)
        polling_thread.start()
        try:
            yield f"http://127.0.0.1:{source.server_port}/v1", sealed, spoken, slow, release, unexpected
        finally:
            release.set()
            if playback_gate is not None:
                playback_gate[1].set()
            source.shutdown()
            polling_thread.join(5)


def poll_audio(port, token, receipt, *, expected=200):
    def check():
        conn = HTTPConnection("127.0.0.1", port, timeout=8)
        try:
            conn.request("POST", "/api/bridge", body=json.dumps({"channel": "speech:poll", "args": [token, receipt]}),
                         headers={"Origin": f"http://127.0.0.1:{port}", "Content-Type": "application/json"})
            response = conn.getresponse()
            data = response.read()
            if response.status == 200 and response.getheader("Content-Type") == "application/json":
                return None
            assert response.status == expected, (response.status, data)
            if expected == 200:
                assert response.getheader("Content-Type") == "audio/wav"
                assert response.getheader("Cache-Control") == "no-store"
            return data
        finally:
            conn.close()
    return until(check, "bounded speech response", timeout=15)


def verify(bundle, manager_path, root):
    display = {key: os.environ[key] for key in ("DISPLAY", "XAUTHORITY", "DBUS_SESSION_BUS_ADDRESS",
                                               "XDG_DATA_DIRS", "LD_LIBRARY_PATH") if key in os.environ}
    profile = root / "profile"
    alsa = root / "silent-alsa.conf"
    alsa.write_text("pcm.!default { type null }\n")
    env = private_env(root / "native") | display | {
        "ANTIMATTER_STATE_DIR": str(profile), "GDK_BACKEND": "x11",
        "ALSA_CONFIG_PATH": str(alsa), "PULSE_SERVER": f"unix:{root / 'unused-pulse'}",
        "GST_PLUGIN_FEATURE_RANK": "pulsesink:0,pipewiresink:0,alsasink:400",
    }
    first_audio, complete_audio = Event(), Event()
    with local_voice(wav_seconds=1.8, playback_gate=(first_audio, complete_audio)) as (server, sealed, spoken, slow, release, unexpected):
        with packaged_server(bundle, root, env) as port:
            bridge(port, "setup:complete")
            bridge(port, "conversations:save", {"activeThreadId": THREAD, "version": 1, "threads": [{
                "id": THREAD, "title": "Local speech fixture", "createdAt": 1, "messages": [
                    {"id": "old-answer", "role": "assistant", "content": OLD},
                ],
            }]})
            bridge(port, "providers:add", {"id": MODEL, "name": "Private speech fixture", "kind": "openai-compatible",
                                           "protocol": "openai-chat", "baseUrl": server, "apiKey": "",
                                           "models": [{"id": MODEL, "name": "Speech fixture"}]})
            bridge(port, "model:set", MODEL, MODEL)
        manager = subprocess.Popen([manager_path], env=private_env(root / "manager") | display,
                                   stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
        try:
            until(lambda: "window id" in xprop("-root", "_NET_SUPPORTING_WM_CHECK"), "X11 window manager")
            port = unused_port()
            with launch([bundle / "antimatter"], root, env | {"ANTIMATTER_PORT": str(port)}) as (app, _log):
                token = until(lambda: authority(Path(env["TMPDIR"])), "native window authority")
                window = until(lambda: windows_named("Antimatter"), "main Antimatter window")[0]
                until(lambda: bridge(port, "desktop:window-state", token).get("windowActions"), "native window ready")
                activate(window)

                def speak(text):
                    return bridge(port, "speech:begin", token, THREAD, text)

                bridge(port, "speech:settings", "a" * 48, status=403)
                bridge(port, "speech:begin", token, THREAD, "No setup", status=422)
                config = {"sourceId": MODEL, "model": MODEL, "voice": "fixture-voice"}
                bridge(port, "speech:configure", token, config)
                assert (profile / "voice-output.json").stat().st_mode & 0o777 == 0o600
                assert poll_audio(port, token, speak("Valid speech")) == sealed
                poll_audio(port, token, speak("Redirected speech"), expected=422)
                poll_audio(port, token, speak("Malformed speech"), expected=422)
                receipt = speak("Slow speech")
                assert slow.wait(6)
                bridge(port, "speech:cancel", token, receipt)
                bridge(port, "speech:poll", token, receipt, status=422)
                release.set()
                assert not unexpected
                assert bridge(port, "conversations:load")["threads"][0]["messages"][0]["content"] == OLD
                spoken.clear()

                until(lambda: copy_contains("Local speech fixture"), "fixture chat visible")
                x, y, width, height = geometry(window)
                click(x + width - 163, y + height - 61)
                until(lambda: copy_contains("Speak replies"), "voice panel opened")
                click(x + 575, y + height - 248)
                until(lambda: copy_contains("Speaking new replies is on."), "reply narration enabled")
                assert spoken == []
                click(x + 440, y + height - 102)
                xdo("type", "--clearmodifiers", "Give the fixture answer.")
                xdo("key", "Return")
                try:
                    until(lambda: any(ANSWER in item for item in spoken), "live Chat sent its answer to the local speech source")
                    assert first_audio.wait(6) and not complete_audio.is_set()
                    click(x + 580, y + 96)
                    until(lambda: copy_contains("Speaking…"), "WebKit scheduled speech while the WAV tail was still held", timeout=8)
                    complete_audio.set()
                    until(lambda: copy_contains("Speaking new replies is on."), "silent WAV finished playing")
                except AssertionError:
                    xdo("key", "Escape")
                    click(x + 440, y + 210)
                    xdo("key", "ctrl+a", "ctrl+c")
                    snapshot_text = subprocess.run(["xsel", "--clipboard", "--output"], capture_output=True, text=True, timeout=3).stdout
                    print("Synthetic speech requests and visible chat:", spoken, snapshot_text)
                    raise
                assert all(OLD not in item and TOOL_MARKER not in item and "SYNTHETIC-REASONING" not in item for item in spoken)
                assert not windows_named("Hold to Talk") and not unexpected
                bridge(port, "desktop:window-action", "close", token)
                assert app.wait(timeout=12) == 0
            require_port_closed(port)
        finally:
            manager.terminate()
            manager.wait(timeout=5)


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--package", type=Path, default=DEFAULT_PACKAGE)
    parser.add_argument("--window-manager", type=Path, required=True)
    args = parser.parse_args()
    if not (os.environ.get("DISPLAY") and os.environ.get("DBUS_SESSION_BUS_ADDRESS")):
        parser.error("Run in a private X11 display and session bus.")
    with tempfile.TemporaryDirectory(prefix="antimatter-native-speech-") as temporary:
        verify(args.package.resolve(), args.window_manager.resolve(), Path(temporary))
    print("Local speech sealed complete WAV and started controlled incremental playback before EOF in real WebKit.")
