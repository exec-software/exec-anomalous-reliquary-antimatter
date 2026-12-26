#!/usr/bin/env python3
"""Exercise native synthetic microphone dictation against a disposable loopback service."""

import argparse
from contextlib import contextmanager, suppress
from email import policy
from email.parser import BytesParser
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
import io
import json
import os
from pathlib import Path
import subprocess
import tempfile
from threading import Event, Thread
import time
import wave
from urllib.request import urlopen

from desktop_about_window import windows_named, xprop
from desktop_client_chrome import geometry
from desktop_snitch_records import activate, click, copy_contains
from desktop_window_actions import authority, reject, until
from elf_package import DEFAULT_PACKAGE, bridge, launch, packaged_server, private_env, require_port_closed, unused_port


THREAD = "local-dictation"
MODEL = "fixture-stt"
TRANSCRIPT = "Synthetic microphone transcript for an editable draft."


@contextmanager
def transcription_server():
    requests = []

    class Fixture(BaseHTTPRequestHandler):
        def log_message(self, *args):
            pass

        def send_json(self, value):
            body = json.dumps(value).encode()
            self.send_response(200)
            self.send_header("Content-Type", "application/json")
            self.send_header("Content-Length", str(len(body)))
            self.end_headers()
            self.wfile.write(body)

        def do_GET(self):
            assert self.path == "/v1/models"
            self.send_json({"data": [{"id": MODEL}]})

        def do_POST(self):
            assert self.path == "/v1/audio/transcriptions"
            assert self.headers.get("Authorization") is None
            boundary = self.headers.get("Content-Type")
            assert boundary.startswith("multipart/form-data; boundary=nil-dictation-")
            body = self.rfile.read(int(self.headers["Content-Length"]))
            form = BytesParser(policy=policy.default).parsebytes(b"Content-Type: " + boundary.encode() + b"\r\n\r\n" + body)
            parts = {item.get_param("name", header="content-disposition"): item.get_payload(decode=True) for item in form.iter_parts()}
            assert set(parts) == {"file", "model", "response_format"}
            assert parts["model"] == MODEL.encode() and parts["response_format"] == b"json"
            with wave.open(io.BytesIO(parts["file"])) as recording:
                assert (recording.getnchannels(), recording.getsampwidth(), recording.getframerate()) == (1, 2, 16000)
                assert 1600 <= recording.getnframes() <= 320000
                requests.append(recording.getnframes())
                utterance = len(requests)
            if utterance == 3:
                assert release_response.wait(10)
            with suppress(BrokenPipeError, ConnectionResetError):
                self.send_json({"text": f"{TRANSCRIPT} Utterance #{utterance}."})

    release_response = Event()
    with ThreadingHTTPServer(("127.0.0.1", 0), Fixture) as server:
        thread = Thread(target=server.serve_forever, daemon=True)
        thread.start()
        try:
            yield f"http://127.0.0.1:{server.server_port}/v1", requests, release_response
        finally:
            release_response.set()
            server.shutdown()
            thread.join(5)


def xdo(*args):
    subprocess.run(["xdotool", *args], check=True, timeout=6)


def capture(child, stop=False):
    activate(child)
    until(lambda: copy_contains("Ready to record."), "recording document authorized")
    cx, cy, _, _ = geometry(child)
    xdo("mousemove", str(cx + 78), str(cy + 132), "mousedown", "1")
    try:
        until(lambda: copy_contains("Listening."), "real WebKit mock microphone started")
        time.sleep(.65)
        if stop:
            xdo("key", "Escape")
            until(lambda: not windows_named("Hold to Talk"), "session stop revoked the recording window")
    finally:
        xdo("mouseup", "1")


def setup_profile(bundle, root, env, source_url):
    with packaged_server(bundle, root, env) as port:
        bridge(port, "setup:complete")
        bridge(port, "conversations:save", {
            "version": 1, "activeThreadId": THREAD,
            "threads": [{"id": THREAD, "title": "Local dictation fixture", "createdAt": 1, "messages": []}],
            "drafts": {THREAD: {"text": "Existing draft", "attachments": []}},
        })
        bridge(port, "providers:add", {"id": MODEL, "name": "Synthetic transcription", "kind": "openai-compatible",
                                         "protocol": "openai-chat", "baseUrl": source_url, "apiKey": "",
                                         "models": [{"id": MODEL, "name": "Synthetic voice"}]})


def verify(bundle, manager_path, root):
    path = bundle / "lib" / "libnilwebview.so"
    symbols = subprocess.check_output(["readelf", "--dyn-syms", "-W", path], text=True)
    assert "nilwebview_fixture_uses_mock_capture" in symbols, "Native voice fixtures require the separate mock provider."
    display_keys = ("DISPLAY", "XAUTHORITY", "DBUS_SESSION_BUS_ADDRESS", "LD_LIBRARY_PATH", "XDG_DATA_DIRS")
    display = {key: os.environ[key] for key in display_keys if key in os.environ}
    env = private_env(root / "native") | display | {"ANTIMATTER_STATE_DIR": str(root / "profile"), "GDK_BACKEND": "x11",
                                                  "GIO_USE_VFS": "local", "GSETTINGS_BACKEND": "memory"}
    with transcription_server() as (source, requests, release_response):
        setup_profile(bundle, root, env, source)
        manager = subprocess.Popen([manager_path], env=private_env(root / "manager") | display,
                                   stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
        try:
            until(lambda: "window id" in xprop("-root", "_NET_SUPPORTING_WM_CHECK"), "X11 window manager")
            port = unused_port()
            with launch([bundle / "antimatter"], root, env | {"ANTIMATTER_PORT": str(port)}) as (app, log):
                token = until(lambda: authority(Path(env["TMPDIR"])), "native main authority")
                window = until(lambda: windows_named("Antimatter"), "native main window")[0]
                until(lambda: bridge(port, "desktop:window-state", token).get("windowActions"), "native window ready")
                activate(window)
                until(lambda: copy_contains("Local dictation fixture"), "saved conversation rendered")
                assert requests == [] and not windows_named("Hold to Talk")
                with urlopen(f"http://127.0.0.1:{port}/dictation.html", timeout=3) as response:
                    policy_value = response.headers["Content-Security-Policy"]
                    assert "frame-src 'none'" in policy_value and "frame-ancestors 'none'" in policy_value
                    assert "connect-src 'self'" in policy_value
                    assert "camera=()" in response.headers["Permissions-Policy"]
                    assert b"Hold to Talk" in response.read()
                reject(port, "dictation:settings", 403, "a" * 48)
                reject(port, "dictation:voice-begin", 403, "a" * 48, THREAD)
                reject(port, "dictation:arm", 403, token)
                reject(port, "dictation:begin", 422, token, THREAD)
                settings = bridge(port, "dictation:configure", token, {"sourceId": MODEL, "model": MODEL})
                assert settings == {"sourceId": MODEL, "model": MODEL, "sources": [{"id": MODEL, "name": "Synthetic transcription"}]}

                first = bridge(port, "dictation:begin", token, THREAD)
                child = until(lambda: windows_named("Hold to Talk"), "native recording window")[0]
                assert window in xprop("-id", child, "WM_TRANSIENT_FOR")
                until(lambda: bridge(port, "dictation:poll", token, first)["phase"] == "ready", "native recording view ready")
                exchange = next(Path(env["TMPDIR"]).glob("antimatter-elf.*/window-authority")).parent
                until(lambda: (exchange / "voice-window").stat().st_size == 97, "voice controls are visible")
                child_token = json.loads((exchange / "dictation-request").read_text())["token"]
                assert child_token != token
                reject(port, "dictation:settings", 403, child_token)
                reject(port, "desktop:window-action", 403, "close", child_token)
                reject(port, "dictation:submit", 422, child_token, "")
                reject(port, "dictation:stop-voice", 422, child_token)
                assert requests == []
                activate(child)
                xdo("key", "Escape")
                until(lambda: not windows_named("Hold to Talk"), "recording window cancelled")
                assert bridge(port, "dictation:poll", token, first)["phase"] == "cancelled"
                assert requests == []

                cancelled = bridge(port, "dictation:begin", token, THREAD)
                child = until(lambda: windows_named("Hold to Talk"), "second native recording window")[0]
                until(lambda: bridge(port, "dictation:poll", token, cancelled)["phase"] == "ready", "second recording view ready")
                activate(child)
                cx, cy, _, _ = geometry(child)
                xdo("mousemove", str(cx + 78), str(cy + 132), "mousedown", "1")
                try:
                    until(lambda: bridge(port, "dictation:poll", token, cancelled)["phase"] == "recording", "mock microphone was authorized")
                    xdo("key", "Escape")
                    until(lambda: not windows_named("Hold to Talk"), "active microphone cancelled")
                finally:
                    xdo("mouseup", "1")
                assert bridge(port, "dictation:poll", token, cancelled)["phase"] == "cancelled"
                assert requests == []

                # Start from Chat and use two protected recording windows on one manual session.
                activate(window)
                x, y, width, height = geometry(window)
                click(x + width - 163, y + height - 61)
                until(lambda: copy_contains("Start microphone"), "Voice controls opened from Chat")
                click(x + width - 180, y + height - 209)
                for utterance in (1, 2):
                    child = until(lambda: windows_named("Hold to Talk"), "Voice opened Hold to Talk")[0]
                    activate(child)
                    until(lambda: copy_contains("Stop Voice"), "recording window has a session stop control")
                    assert len(requests) == utterance - 1
                    capture(child)
                    until(lambda: len(requests) == utterance, "fake transcription service received one WAV")
                    until(lambda: not windows_named("Hold to Talk"), "recording window closed after release")
                    activate(window)
                    until(lambda: copy_contains(f"Utterance #{utterance}."), "Chat received the transcription")
                    if utterance == 1:
                        reject(port, "dictation:configure", 422, token, {"sourceId": MODEL, "model": "other-model"})
                        # The draft owns focus after inserting the transcript. Tab backward
                        # across this panel to open its next recording without assuming draft height.
                        xdo("key", "shift+Tab", "shift+Tab", "shift+Tab", "shift+Tab", "shift+Tab", "space")
                assert copy_contains(TRANSCRIPT) and copy_contains("Existing draft")
                xdo("key", "Right")
                xdo("type", "--clearmodifiers", " Review before sending.")
                until(lambda: copy_contains("Review before sending.") and copy_contains(TRANSCRIPT), "editable transcript draft")
                snapshot = bridge(port, "conversations:load")
                assert not next(item for item in snapshot["threads"] if item["id"] == THREAD)["messages"]
                assert len(requests) == 2
                # A third recording window lets its native child end the same session.
                xdo("key", "shift+Tab", "shift+Tab", "shift+Tab", "shift+Tab", "shift+Tab", "space")
                child = until(lambda: windows_named("Hold to Talk"), "manual session can reopen its recorder")[0]
                activate(child)
                until(lambda: copy_contains("Stop Voice"), "manual child can stop the session")
                capture(child, stop=True)
                until(lambda: not windows_named("Hold to Talk"), "session stop closed the child")
                activate(window)
                click(x + 900, y + 185)
                until(lambda: copy_contains("Start microphone"), "session stop retired the UI")
                assert len(requests) == 2

                # Stop while a genuine loopback WAV request is waiting for its reply.
                old = bridge(port, "dictation:voice-begin", token, THREAD)
                child = until(lambda: windows_named("Hold to Talk"), "pending transcription recorder")[0]
                capture(child)
                until(lambda: len(requests) == 3, "loopback holds the third transcription reply")
                assert bridge(port, "dictation:voice-end", token, old["sessionId"])
                release_response.set()
                reject(port, "dictation:poll", 422, token, old["recordingId"])
                until(lambda: not windows_named("Hold to Talk"), "cancelled request left no recording window")
                assert not copy_contains("Utterance #3.")

                replacement = bridge(port, "dictation:voice-begin", token, THREAD)
                assert not bridge(port, "dictation:voice-end", token, old["sessionId"])
                assert bridge(port, "dictation:voice-active", token, replacement["sessionId"])
                until(lambda: windows_named("Hold to Talk"), "replacement has its own recording window")
                def iconic():
                    mapped = xprop("-id", window, "WM_STATE")
                    if "Iconic" in mapped:
                        return True
                    xdo("windowminimize", window)
                    return False

                until(iconic, "X11 applied the requested main window iconification", timeout=20)
                until(lambda: not bridge(port, "dictation:voice-active", token, replacement["sessionId"]),
                      "minimizing the main window retired Voice", timeout=20)
                until(lambda: not windows_named("Hold to Talk"), "minimizing the main window closed the recorder")
                reject(port, "dictation:voice-begin", 422, token, THREAD)
                activate(window)
                until(lambda: (exchange / "voice-window").stat().st_size == 97, "restoring the window enables a new explicit Start")
                assert not bridge(port, "dictation:voice-active", token, replacement["sessionId"])
                assert len(requests) == 3

                one_shot = bridge(port, "dictation:begin", token, THREAD)
                child = until(lambda: windows_named("Hold to Talk"), "legacy one-shot recorder remains available")[0]
                capture(child)
                def one_shot_result():
                    result = bridge(port, "dictation:poll", token, one_shot)
                    return result if result["phase"] == "done" else None
                transcript = until(one_shot_result, "legacy one-shot transcription completed")
                assert transcript["text"] == f"{TRANSCRIPT} Utterance #4."
                assert len(requests) == 4
                bridge(port, "desktop:window-action", "close", token)
                assert app.wait(timeout=12) == 0
                log.seek(0)
                assert b"GObject-CRITICAL" not in log.read(), "WebKit reported a native microphone teardown error."
            require_port_closed(port)
        finally:
            manager.terminate()
            manager.wait(timeout=5)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--package", type=Path, default=DEFAULT_PACKAGE)
    parser.add_argument("--window-manager", type=Path, required=True)
    args = parser.parse_args()
    if not os.environ.get("DISPLAY") or not os.environ.get("DBUS_SESSION_BUS_ADDRESS"):
        parser.error("Run in an isolated X11 display and session bus.")
    with tempfile.TemporaryDirectory(prefix="antimatter-dictation-") as directory:
        verify(args.package.resolve(), args.window_manager, Path(directory))
    print("Native manual Voice kept two recordings in one draft and revoked scoped captures and pending replies on Stop.")


if __name__ == "__main__":
    main()
