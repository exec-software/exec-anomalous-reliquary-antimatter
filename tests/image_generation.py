#!/usr/bin/env python3
"""Exercise the explicit Image generation bridge with synthetic HTTP and TLS."""

from argparse import ArgumentParser
from base64 import b64encode
from contextlib import contextmanager, suppress
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
import json
from pathlib import Path
from random import Random
import secrets
import stat
import struct
import tempfile
from threading import Event, Thread
import time
import zlib

from elf_package import packaged_server, private_env, request
from hosted_chat import tls_server
from image_workbench import canvas
from smoke import bridge, serve


KEY = "private-test-only-image-token"
DIMENSIONS = (512, 768)
PROFILE = {"sourceId": "fixture-http", "adapter": "openai", "model": "gpt-image-fixture",
           "width": DIMENSIONS[0], "height": DIMENSIONS[1], "steps": 9}
DRAW_ID = "image-fixture"


def png(full_size=False):
    def chunk(tag, data):
        return struct.pack(">I", len(data)) + tag + data + struct.pack(">I", zlib.crc32(tag + data))

    width, height = DIMENSIONS
    random = Random(2026)
    rows = b"".join(b"\0" + random.randbytes(width * 4) for _ in range(height))
    header = struct.pack(">IIBBBBB", width, height, 8, 6, 0, 0, 0)
    raster = b"\x89PNG\r\n\x1a\n" + chunk(b"IHDR", header) + chunk(b"IDAT", zlib.compress(rows))
    ending = chunk(b"IEND", b"")
    if full_size:
        text_size = 16 * 1024 * 1024 - len(raster) - len(ending) - 12
        name = b"Fixture\0"
        raster += chunk(b"tEXt", name + b"x" * (text_size - len(name)))
    return raster + ending


@contextmanager
def http_server(handler):
    with ThreadingHTTPServer(("127.0.0.1", 0), handler) as server:
        worker = Thread(target=server.serve_forever, daemon=True)
        worker.start()
        try:
            yield server.server_port
        finally:
            server.shutdown()
            worker.join(timeout=5)


def fixture_handler(outputs, content, gates):
    encoded = b64encode(content).decode()

    class SyntheticImages(BaseHTTPRequestHandler):
        protocol_version = "HTTP/1.1"

        def log_message(self, *_ignored):
            pass

        def do_GET(self):
            outputs.append(("GET", self.path, dict(self.headers), {}))
            self.send_error(405)

        def do_POST(self):
            payload = json.loads(self.rfile.read(int(self.headers["Content-Length"])))
            outputs.append(("POST", self.path, dict(self.headers), payload))
            prompt = payload["prompt"]
            code = 200
            headers = {}
            result = {"data": [{"b64_json": encoded}]}
            if prompt in gates:
                started, resume = gates[prompt]
                started.set()
                if not resume.wait(15):
                    self.send_error(504)
                    return
            if prompt == "legacy image":
                assert payload["response_format"] == "b64_json" and "output_format" not in payload
            if prompt == "no base64":
                result = {"data": [{"url": "https://private.invalid/never-request-this"}]}
            if prompt == "invalid base64":
                result = {"data": [{"b64_json": "!!!="}]}
            if prompt == "redirect":
                code, headers, result = 302, {"Location": "/unapproved"}, {}
            if prompt == "credential error":
                code, result = 403, {"message": KEY + " was rejected by this pretend provider"}
            if prompt == "over limit":
                self.send_response(200)
                self.send_header("Content-Length", str(24 * 1024 * 1024 + 1))
                self.send_header("Connection", "close")
                self.end_headers()
                self.close_connection = True
                return
            raw = json.dumps(result).encode()
            with suppress(OSError):
                self.send_response(code)
                self.send_header("Content-Type", "application/json")
                self.send_header("Content-Length", str(len(raw)))
                for key, value in headers.items():
                    self.send_header(key, value)
                self.end_headers()
                self.wfile.write(raw)

    return SyntheticImages


def verify(root, package, content, catalog_port, tls_port, http_log, tls_log, gates, trust):
    exchange = root / "private window"
    exchange.mkdir(mode=0o700)
    authority = secrets.token_hex(24)
    secret = exchange / "window-authority"
    secret.write_text(authority)
    secret.chmod(0o600)
    profile = root / "application profile"
    env = private_env(root / "runtime") | {
        "ANTIMATTER_FOLDER_EXCHANGE": str(exchange), "ANTIMATTER_STATE_DIR": str(profile),
        "ANTIMATTER_CA_FILE": str(trust / "root.pem"),
    }

    def application():
        if package:
            return packaged_server(package, root, env, use_fixture_exchange=True)
        return serve(profile, env, ready_timeout=45)

    def add_source(port, source, url, key=""):
        return bridge(port, "providers:add", {"id": source, "name": source, "kind": "openai-compatible",
                                              "protocol": "openai-chat", "baseUrl": url, "apiKey": key, "models": []})

    def call(port, operation, *args, **kwargs):
        return bridge(port, f"image-generation:{operation}", authority, *args, **kwargs)

    def start(port, prompt, document=DRAW_ID):
        return call(port, "start", {"documentId": document, "prompt": prompt})["jobs"][0]

    def settle(port, identity):
        deadline = time.monotonic() + 12
        while time.monotonic() < deadline:
            state = call(port, "state")
            job = next((item for item in state["jobs"] if item["id"] == identity), None)
            if job and job["state"] != "running":
                return job
            time.sleep(0.05)
        raise AssertionError(f"Image job {identity} did not settle")

    def verify_asset(port, document, job):
        layer = next(item for item in document["layers"] if item["id"] == job["layerId"])
        assert (layer["sourceWidth"], layer["sourceHeight"]) == DIMENSIONS
        result, raster = request(port, "POST", "/api/bridge", headers={
            "Origin": f"http://127.0.0.1:{port}", "Content-Type": "application/json", "Accept": "image/png",
        }, body=json.dumps({"channel": "image-editor:raster-read", "args": [authority, document["id"], layer["assetId"]]}))
        assert result == 200 and raster == content
        stored = profile / "image-documents" / f"assets-{document['id']}" / layer["assetId"]
        assert stat.S_IMODE(stored.stat().st_mode) == 0o600 and stored.read_bytes() == content

    with application() as port:
        bridge(port, "image-generation:state", "not-authorized", status=403)
        assert call(port, "state")["profile"]["adapter"] == "beholdd"
        add_source(port, "fixture-http", f"http://127.0.0.1:{catalog_port}/v1")
        add_source(port, "fixture-tls", f"https://localhost:{tls_port}/v1", KEY)
        bridge(port, "image-editor:create", DRAW_ID, canvas())
        call(port, "configure", PROFILE | {"adapter": "beholdd"}, status=422)
        call(port, "configure", PROFILE | {"width": 300}, status=422)
        call(port, "configure", PROFILE | {"sourceId": "absent-source"}, status=422)
        assert call(port, "configure", PROFILE)["profile"] == PROFILE
        call(port, "start", {"documentId": "missing", "prompt": "no document"}, status=422)
        call(port, "start", {"documentId": DRAW_ID, "prompt": "no valid seed", "seed": 4294967296}, status=422)
        assert not http_log and not tls_log

        job = start(port, "keep edits")
        assert job["state"] == "running" and gates["keep edits"][0].wait(5)
        saved = profile / "image-generation.json"
        assert stat.S_IMODE(saved.stat().st_mode) == 0o600
        assert json.loads(saved.read_bytes())["jobs"][0]["id"] == job["id"]
        call(port, "start", {"documentId": DRAW_ID, "prompt": "second simultaneous job"}, status=422)
        before = bridge(port, "image-editor:read", DRAW_ID)["document"]
        edited = bridge(port, "image-editor:commit", DRAW_ID, before["revision"],
                        before | {"title": "Edited during generation", "revision": before["revision"] + 1})
        gates["keep edits"][1].set()
        job = settle(port, job["id"])
        assert job["state"] == "completed" and job["progress"] == 100, job
        after = bridge(port, "image-editor:read", DRAW_ID)["document"]
        assert after["revision"] == edited["document"]["revision"] + 1 and after["title"] == "Edited during generation"
        assert after["layers"][0] == before["layers"][0]
        verify_asset(port, after, job)

        pending = start(port, "cancel this")
        assert gates["cancel this"][0].wait(5)
        assert call(port, "cancel", "unrelated")["jobs"][0]["state"] == "running"
        assert call(port, "cancel", pending["id"])["jobs"][0]["state"] == "cancelled"
        gates["cancel this"][1].set()
        assert bridge(port, "image-editor:read", DRAW_ID)["document"] == after

        deleted = "removed-image"
        bridge(port, "image-editor:create", deleted, canvas() | {"id": deleted})
        removing = start(port, "remove canvas", deleted)
        assert gates["remove canvas"][0].wait(5)
        bridge(port, "image-editor:remove", deleted)
        gates["remove canvas"][1].set()
        assert settle(port, removing["id"])["state"] == "cancelled"
        bridge(port, "image-editor:read", deleted, status=422)
        assert not (profile / "image-documents" / f"assets-{deleted}").exists()

        for prompt, message in (("no base64", "b64_json"), ("invalid base64", "invalid base64"),
                                ("over limit", "24 MiB"), ("redirect", "HTTP 302")):
            failed = settle(port, start(port, prompt)["id"])
            assert failed["state"] == "failed" and message in failed["error"] and "layerId" not in failed, failed
        assert bridge(port, "image-editor:read", DRAW_ID)["document"] == after

        tls_profile = PROFILE | {"sourceId": "fixture-tls", "model": "legacy-image-fixture"}
        call(port, "configure", tls_profile)
        https_job = settle(port, start(port, "legacy image")["id"])
        assert https_job["state"] == "completed", https_job
        verify_asset(port, bridge(port, "image-editor:read", DRAW_ID)["document"], https_job)
        rejected = settle(port, start(port, "credential error")["id"])
        assert rejected["state"] == "failed" and rejected["error"] == "Image server returned HTTP 403.", rejected
        assert KEY not in saved.read_text()

    stored = json.loads(saved.read_bytes())
    stored["jobs"][0].update(state="running", phase="generating")
    del stored["jobs"][0]["error"]
    saved.write_text(json.dumps(stored))
    counts = (len(http_log), len(tls_log))
    with application() as port:
        recovered = call(port, "state")
        assert recovered["profile"] == tls_profile
        assert recovered["jobs"][0]["state"] == "failed" and "interrupted" in recovered["jobs"][0]["error"]
        assert recovered["jobs"][0]["prompt"] == "credential error"
        assert len(bridge(port, "image-editor:read", DRAW_ID)["document"]["layers"]) == 3
    assert (len(http_log), len(tls_log)) == counts
    assert all(method == "POST" and path == "/v1/images/generations" for method, path, _, _ in http_log + tls_log)
    assert all("Authorization" not in headers for _, _, headers, _ in http_log)
    assert all(headers["Authorization"] == "Bearer " + KEY for _, _, headers, _ in tls_log)
    assert http_log[0][3] == {"model": "gpt-image-fixture", "prompt": "keep edits", "n": 1, "size": "512x768", "output_format": "png"}


if __name__ == "__main__":
    parser = ArgumentParser(description=__doc__)
    parser.add_argument("--package", type=Path)
    parser.add_argument("--full-size-response", action="store_true", help="Exercise the exact 16 MiB PNG ceiling")
    args = parser.parse_args()
    package = args.package.resolve(strict=True) if args.package else None
    with tempfile.TemporaryDirectory(prefix="antimatter-image-generation-") as directory:
        root = Path(directory)
        trust = root / "trust"
        trust.mkdir(mode=0o700)
        content = png(args.full_size_response)
        assert len(content) > 1024 * 1024
        if args.full_size_response:
            assert len(content) == 16 * 1024 * 1024
        http_log, tls_log = [], []
        gates = {prompt: (Event(), Event()) for prompt in ("keep edits", "cancel this", "remove canvas")}
        with http_server(fixture_handler(http_log, content, gates)) as port, tls_server(trust, fixture_handler(tls_log, content, gates)) as (private_tls, names):
            try:
                verify(root, package, content, port, private_tls, http_log, tls_log, gates, trust)
            finally:
                for _, resume in gates.values():
                    resume.set()
            assert names and set(names) == {"localhost"}
    print("Image generation passed private HTTP/TLS, large PNG delivery, concurrent edits, cancellation, and restart recovery.")
