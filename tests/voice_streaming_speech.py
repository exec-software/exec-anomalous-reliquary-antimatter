#!/usr/bin/env python3
"""Exercise early, owned speech chunks through the packaged Matrix bridge."""

from argparse import ArgumentParser
from base64 import b64decode
from contextlib import contextmanager, suppress
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
import json
from pathlib import Path
from struct import pack
from tempfile import TemporaryDirectory
from threading import Event, Thread

from desktop_window_actions import reject, until
from elf_package import bridge, packaged_server, private_env
from movie_media import private_dir, put_private
from voice_chat_audio import MODEL, OWNER, REPLACEMENT, THREAD, WAV, add
from workspace_bridge import create_threads


@contextmanager
def speech_peer():
    submitted = []
    release = Event()
    close_seen = Event()

    class Speech(BaseHTTPRequestHandler):
        def log_message(self, *_):
            pass

        def do_POST(self):
            assert self.path == "/v1/audio/speech" and self.headers["Authorization"] is None
            body = json.loads(self.rfile.read(int(self.headers["Content-Length"])))
            submitted.append(body["input"])
            pcm = body["model"] == "builtin.kokoro-v1" and body["input"] == "Raw PCM"
            expected = {"model": body["model"], "input": body["input"], "voice": "fixture-voice", "response_format": "wav"}
            if pcm:
                expected |= {"response_format": "pcm", "stream_format": "audio"}
            assert body == expected
            sample = pack(">hhhh", 4096, 12288, -32768, -32768)
            payload = sample if pcm else WAV
            if body["input"] == "Truncated":
                payload = WAV[:60]
            elif body["input"] == "Oversized":
                payload = WAV[:4] + pack("<I", 0x02000000) + WAV[8:]
            self.send_response(200)
            self.send_header("Content-Type", "audio/L16; rate=16000; channels=2" if pcm else "audio/wav")
            self.send_header("Content-Length", str(len(payload)))
            self.end_headers()
            with suppress(BrokenPipeError, ConnectionResetError):
                if body["input"] in {"Staged", "Truncated", "Revoked"}:
                    for byte in payload[:50]:
                        self.wfile.write(bytes([byte]))
                        self.wfile.flush()
                    if body["input"] == "Revoked":
                        self.connection.settimeout(6)
                        try:
                            assert self.connection.recv(1) == b""
                        except ConnectionResetError:
                            pass
                        close_seen.set()
                        return
                    assert release.wait(8)
                    payload = payload[50:]
                self.wfile.write(payload)

    with ThreadingHTTPServer(("127.0.0.1", 0), Speech) as server:
        thread = Thread(target=server.serve_forever, daemon=True)
        thread.start()
        try:
            yield f"http://127.0.0.1:{server.server_port}/v1", submitted, release, close_seen
        finally:
            release.set()
            server.shutdown()
            thread.join(5)


def verify(package, root):
    profile = private_dir(root / "profile")
    exchange = private_dir(root / "exchange")
    authority = exchange / "window-authority"
    put_private(authority, OWNER.encode())
    env = private_env(root / "runtime") | {
        "ANTIMATTER_STATE_DIR": str(profile),
        "ANTIMATTER_FOLDER_EXCHANGE": str(exchange),
    }
    with speech_peer() as (endpoint, submitted, release, close_seen), packaged_server(
            package, root, env, use_fixture_exchange=True) as port:
        create_threads(port, THREAD)
        source_id = "streaming-speech"
        add(port, source_id, endpoint)

        def prepare(model=MODEL):
            bridge(port, "speech:configure", OWNER, {"sourceId": source_id, "model": model, "voice": "fixture-voice"})
            return bridge(port, "speech:prepare", OWNER, THREAD)

        def start(text, binding):
            return bridge(port, "speech:stream-begin", OWNER, THREAD, text, binding)

        def read(receipt, cursor):
            return until(lambda: bridge(port, "speech:stream-next", OWNER, receipt, cursor),
                         "speech PCM block or done", timeout=10)

        binding = prepare()
        reject(port, "speech:stream-begin", 422, OWNER, THREAD, "No playback binding", "")
        assert not submitted
        receipt = start("Staged", binding)
        first = read(receipt, 0)
        assert first["sampleRate"] == 16000 and first["channels"] == 1 and first["format"] == "pcm16le"
        assert first["cursor"] == 1
        decoded = b64decode(first["audioBase64"], validate=True)
        assert decoded and WAV[44:].startswith(decoded) and not release.is_set()
        reject(port, "speech:stream-next", 422, OWNER, receipt, 0)
        reject(port, "speech:stream-next", 403, REPLACEMENT, receipt, 1)
        reject(port, "speech:poll", 422, OWNER, receipt)
        release.set()
        cursor = 1
        while True:
            response = read(receipt, cursor)
            if response.get("done"):
                break
            cursor += 1
            assert response["cursor"] == cursor
            samples = b64decode(response["audioBase64"], validate=True)
            assert 0 < len(samples) <= 16384 and len(samples) % 2 == 0
            decoded += samples
        assert decoded == WAV[44:]

        release.clear()
        receipt = start("Truncated", binding)
        part = read(receipt, 0)
        assert part["audioBase64"], "the fixture delivered real data before truncating"
        release.set()
        until(lambda: stale_response(port, receipt, part["cursor"], b"truncated"), "truncated PCM stream rejected")
        assert submitted.count("Truncated") == 1
        receipt = start("Oversized", binding)
        until(lambda: stale_response(port, receipt, 0, b"RIFF size"), "overlong RIFF declaration rejected")

        receipt = start("Revoked", binding)
        first = read(receipt, 0)
        put_private(authority, REPLACEMENT.encode())
        reject(port, "speech:stream-next", 403, OWNER, receipt, first["cursor"])
        assert close_seen.wait(8), "the stale playback connection stayed open"
        put_private(authority, OWNER.encode())
        reject(port, "speech:stream-next", 422, OWNER, receipt, first["cursor"])

        raw = start("Raw PCM", prepare("builtin.kokoro-v1"))
        response = read(raw, 0)
        assert b64decode(response["audioBase64"], validate=True) == pack("<hh", 8192, -32768)
        assert response["sampleRate"] == 16000 and read(raw, response["cursor"]) == {"done": True}
        assert submitted == ["Staged", "Truncated", "Oversized", "Revoked", "Raw PCM"]


def stale_response(port, receipt, cursor, marker):
    from elf_package import HOST, request
    status, payload = request(port, "POST", "/api/bridge", headers={
        "Origin": f"http://{HOST}:{port}", "Content-Type": "application/json",
    }, body=json.dumps({"channel": "speech:stream-next", "args": [OWNER, receipt, cursor]}))
    if status == 200:
        assert json.loads(payload)["result"] is None, payload
        return False
    assert status == 422 and marker in payload, (status, payload)
    return True


if __name__ == "__main__":
    parser = ArgumentParser(description=__doc__)
    parser.add_argument("--package", type=Path, required=True)
    args = parser.parse_args()
    with TemporaryDirectory(prefix="antimatter-streaming-voice-") as directory:
        verify(args.package.resolve(strict=True), Path(directory))
    print("Packaged speech verified early WAV chunks, native raw PCM, bounded cursors, malformed streams, and revocation.")
