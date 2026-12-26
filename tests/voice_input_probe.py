#!/usr/bin/env python3
"""Check saved Voice input over local HTTP without capturing or uploading audio."""

import argparse
from concurrent.futures import ThreadPoolExecutor
from contextlib import contextmanager
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
import json
from pathlib import Path
from tempfile import TemporaryDirectory
from threading import Event, Thread

from elf_package import DEFAULT_PACKAGE, bridge, packaged_server, private_env

MODEL = "fixture-voice-input"
OWNER = "a" * 48
EXPECTED_PATHS = ["/v1/models", "/v1/audio/transcriptions", "/v1/audio/speech"]


@contextmanager
def voice_fixture():
    state = {
        "rows": [{"id": MODEL, "architecture": {"input_modalities": ["audio"]}}],
        "transcriptions": 405,
        "speech": 405,
        "delay": False,
        "requests": [],
    }
    catalog_arrived = Event()
    release_catalog = Event()

    class Fixture(BaseHTTPRequestHandler):
        def log_message(self, *_args):
            pass

        def do_GET(self):
            state["requests"].append(self.path)
            assert self.headers.get("Authorization") is None
            assert self.headers.get("Content-Length") in (None, "0")
            if self.path == EXPECTED_PATHS[0]:
                if state["delay"]:
                    catalog_arrived.set()
                    assert release_catalog.wait(4)
                self.answer(200, json.dumps({"data": state["rows"]}).encode(), {"Content-Type": "application/json"})
            elif self.path == EXPECTED_PATHS[1]:
                self.answer(state["transcriptions"], b"Fixture response body",
                            {"Allow": "POST", "Location": "/unexpected"})
            elif self.path == EXPECTED_PATHS[2]:
                self.answer(state["speech"], b"Speech response body", {"Allow": "POST"})
            else:
                self.answer(404, b"Unexpected request", {})

        def do_POST(self):
            state["requests"].append(f"POST {self.path}")
            self.answer(405, b"Unexpected upload", {})

        def answer(self, status, body, fields):
            self.send_response(status)
            for name, value in fields.items():
                self.send_header(name, value)
            self.send_header("Content-Length", str(len(body)))
            self.end_headers()
            self.wfile.write(body)

    with ThreadingHTTPServer(("127.0.0.1", 0), Fixture) as server:
        thread = Thread(target=server.serve_forever, daemon=True)
        thread.start()
        try:
            yield f"http://127.0.0.1:{server.server_port}/v1", state, catalog_arrived, release_catalog
        finally:
            release_catalog.set()
            server.shutdown()
            thread.join(5)


def add_source(port, endpoint):
    bridge(port, "providers:add", {
        "id": MODEL, "name": "Synthetic transcription", "kind": "openai-compatible",
        "protocol": "openai-chat", "baseUrl": endpoint, "apiKey": "",
        "models": [{"id": MODEL, "name": "Voice input fixture"}],
    })


def check_answer(port, state, available, input_status, speech="available"):
    state["requests"].clear()
    result = bridge(port, "dictation:probe", OWNER)
    assert result["modelAvailable"] == available and result["input"] == input_status, result
    assert result["speech"] == speech and result["realtime"] is False, result
    assert state["requests"] == EXPECTED_PATHS, state["requests"]
    assert "response body" not in json.dumps(result)


def verify(bundle, root):
    exchange = root / "exchange"
    exchange.mkdir(mode=0o700)
    authority = exchange / "window-authority"
    authority.write_text(OWNER)
    authority.chmod(0o600)
    profile = root / "profile"
    env = private_env(root / "server") | {
        "ANTIMATTER_FOLDER_EXCHANGE": str(exchange),
        "ANTIMATTER_STATE_DIR": str(profile),
    }
    with voice_fixture() as (endpoint, state, catalog_arrived, release_catalog):
        with packaged_server(bundle, root, env, use_fixture_exchange=True) as port:
            bridge(port, "dictation:probe", "b" * 48, status=403)
            bridge(port, "dictation:probe", OWNER, endpoint, status=400)
            bridge(port, "dictation:probe", OWNER, status=422)
            assert not state["requests"]
            add_source(port, endpoint)
            selected = {"sourceId": MODEL, "model": MODEL}
            bridge(port, "dictation:configure", OWNER, selected)
            saved = (profile / "voice-local.json").read_bytes()

            check_answer(port, state, True, "supported")
            state["transcriptions"] = 404
            check_answer(port, state, True, "unsupported")
            state.update(rows=[{"id": MODEL}], transcriptions=405, speech=410)
            check_answer(port, state, True, "unknown", "unsupported")
            state["rows"] = [{"id": "another-model", "modalities": {"audio": True}}]
            check_answer(port, state, False, "unknown", "unsupported")
            assert (profile / "voice-local.json").read_bytes() == saved
            assert not (exchange / "dictation-request").exists()

            state.update(transcriptions=302, requests=[])
            bridge(port, "dictation:probe", OWNER, status=422)
            assert state["requests"] == EXPECTED_PATHS[:2]

            state.update(transcriptions=405, delay=True, requests=[])
            with ThreadPoolExecutor(max_workers=1) as executor:
                pending = executor.submit(bridge, port, "dictation:probe", OWNER, status=422)
                try:
                    assert catalog_arrived.wait(3)
                    bridge(port, "dictation:probe", OWNER, status=409)
                    bridge(port, "dictation:configure", OWNER, selected | {"model": "updated"})
                finally:
                    release_catalog.set()
                pending.result(timeout=6)
            assert state["requests"] == EXPECTED_PATHS[:1]


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--package", type=Path, default=DEFAULT_PACKAGE)
    options = parser.parse_args()
    with TemporaryDirectory(prefix="antimatter-voice-input-") as directory:
        verify(options.package.resolve(strict=True), Path(directory))
    print("Saved Voice input checked only the local catalog and route heads, with truthful results and scoped cancellation.")
