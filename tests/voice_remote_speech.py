#!/usr/bin/env python3
"""Qualify remote spoken replies with private TLS, synthetic text, and a generated WAV."""

from argparse import ArgumentParser
from http.server import BaseHTTPRequestHandler
import json
from pathlib import Path
from ssl import SSLEOFError
from tempfile import TemporaryDirectory
from threading import Event

from desktop_speech_output import poll_audio
from desktop_window_actions import reject
from elf_package import bridge, packaged_server, private_env
from hosted_chat import tls_server
from movie_media import private_dir, put_private
from voice_chat_audio import MODEL, OWNER, REPLACEMENT, THREAD, TOKEN, WAV, add
from workspace_bridge import create_threads


def verify(package, root):
    exchange = private_dir(root / "exchange")
    profile = private_dir(root / "profile")
    tls = private_dir(root / "tls")
    authority = exchange / "window-authority"
    put_private(authority, OWNER.encode())
    env = private_env(root / "runtime") | {
        "ANTIMATTER_STATE_DIR": str(profile),
        "ANTIMATTER_FOLDER_EXCHANGE": str(exchange),
    }
    wire = []
    stalled = Event()
    connection_gone = Event()

    class Speech(BaseHTTPRequestHandler):
        def log_message(self, *_):
            pass

        def do_POST(self):
            data = json.loads(self.rfile.read(int(self.headers["Content-Length"])))
            auth = self.headers["Authorization"]
            wire.append((self.path, auth, data["input"]))
            assert data == {"model": MODEL, "voice": "fixture-voice", "input": data["input"], "response_format": "wav"}
            assert auth == "Bearer " + TOKEN
            if data["input"] == "Delay WAV":
                stalled.set()
                self.connection.settimeout(6)
                try:
                    assert self.connection.recv(1) == b""
                except (ConnectionResetError, SSLEOFError):
                    pass
                connection_gone.set()
                return
            redirect = data["input"] == "Redirect WAV"
            self.send_response(302 if redirect else 200)
            if redirect:
                self.send_header("Location", "/wrong-destination")
            self.send_header("Content-Type", "audio/wav")
            self.send_header("Content-Length", str(len(WAV)))
            self.end_headers()
            try:
                self.wfile.write(WAV)
            except (BrokenPipeError, ConnectionResetError, SSLEOFError):
                pass

    def run(trusted):
        return packaged_server(package, root, env | {"ANTIMATTER_CA_FILE": str(tls / "root.pem") if trusted else ""},
                               use_fixture_exchange=True)

    config = {"sourceId": "speech-fixture", "model": MODEL, "voice": "fixture-voice"}
    with tls_server(tls, Speech) as (server, _):
        base = f"https://localhost:{server}"
        with run(True) as port:
            create_threads(port, THREAD, "other-thread")
            add(port, config["sourceId"], base + "/original/v1", TOKEN)
            reject(port, "speech:configure", 422, OWNER, config)
            reject(port, "speech:configure", 422, OWNER, config | {"allowRemote": "true"})
            reject(port, "speech:configure", 403, REPLACEMENT, config | {"allowRemote": True})
            assert not wire
            saved = bridge(port, "speech:configure", OWNER, config | {"allowRemote": True})
            assert saved["allowRemote"] is True and TOKEN not in json.dumps(saved)
            stored = json.loads((profile / "voice-output.json").read_bytes())
            assert stored == config | {"allowRemote": True, "remoteBaseUrl": base + "/original/v1"}
            assert bridge(port, "dictation:configure", OWNER, {
                "sourceId": config["sourceId"], "model": MODEL, "inputMode": "chat-audio", "allowRemote": True,
            })["allowRemote"]

            def bind():
                return bridge(port, "speech:prepare", OWNER, THREAD)

            def start(text, binding):
                return bridge(port, "speech:begin", OWNER, THREAD, text, binding)

            binding = bind()
            assert len(binding) == 64 and TOKEN not in binding
            reject(port, "speech:begin", 422, OWNER, THREAD, "No binding")
            reject(port, "speech:begin", 422, OWNER, "other-thread", "Wrong conversation", binding)
            assert not wire
            assert poll_audio(port, OWNER, start("Private synthetic spoken words", binding)) == WAV
            assert wire == [("/original/v1/audio/speech", "Bearer " + TOKEN, "Private synthetic spoken words")]
            assert TOKEN.encode() not in poll_audio(port, OWNER, start("Redirect WAV", binding), expected=422)
            assert [row[0] for row in wire] == ["/original/v1/audio/speech"] * 2

            receipt = start("Delay WAV", binding)
            assert stalled.wait(6)
            reject(port, "speech:configure", 422, OWNER, config | {"allowRemote": True, "voice": "other-voice"})
            put_private(authority, REPLACEMENT.encode())
            reject(port, "speech:poll", 403, OWNER, receipt)
            assert connection_gone.wait(8), "the stale window's speech stream stayed open"
            put_private(authority, OWNER.encode())
            assert b"settings or conversation changed" in poll_audio(port, OWNER, receipt, expected=422)

            bridge(port, "providers:delete", config["sourceId"])
            add(port, config["sourceId"], base + "/changed/v1", TOKEN)
            assert bridge(port, "speech:settings", OWNER)["allowRemote"] is False
            assert bridge(port, "dictation:settings", OWNER)["allowRemote"] is False
            reject(port, "speech:prepare", 422, OWNER, THREAD)
            reject(port, "speech:begin", 422, OWNER, THREAD, "No consent for replacement", binding)
            reject(port, "dictation:begin", 422, OWNER, THREAD)
            assert len(wire) == 3
            bridge(port, "speech:configure", OWNER, config | {"allowRemote": True})
            reject(port, "speech:begin", 422, OWNER, THREAD, "Outdated binding", binding)
            assert poll_audio(port, OWNER, start("Approved replacement", bind())) == WAV
            assert wire[-1] == ("/changed/v1/audio/speech", "Bearer " + TOKEN, "Approved replacement")

        with run(False) as port:
            assert bridge(port, "speech:settings", OWNER)["allowRemote"] is True
            bridge(port, "providers:credential-replace", {"id": config["sourceId"], "apiKey": TOKEN})
            binding = bridge(port, "speech:prepare", OWNER, THREAD)
            receipt = bridge(port, "speech:begin", OWNER, THREAD, "Untrusted TLS", binding)
            assert TOKEN.encode() not in poll_audio(port, OWNER, receipt, expected=422)
            assert len(wire) == 4


if __name__ == "__main__":
    parser = ArgumentParser(description=__doc__)
    parser.add_argument("--package", type=Path, required=True)
    args = parser.parse_args()
    with TemporaryDirectory(prefix="antimatter-voice-remote-speech-") as temporary:
        verify(args.package.resolve(strict=True), Path(temporary))
    print("Packaged remote speech verified private TLS, explicit saved consent, owner/conversation binding, WAV limits, and destination change.")
