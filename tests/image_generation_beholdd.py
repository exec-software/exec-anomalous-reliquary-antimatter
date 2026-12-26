#!/usr/bin/env python3
"""Exercise v55 Beholdd Image capability and job routes using only private fixtures."""

from argparse import ArgumentParser
from collections import Counter
from contextlib import contextmanager, suppress
from http.client import HTTPException
from http.server import BaseHTTPRequestHandler
import json
from pathlib import Path
import secrets
import tempfile
from threading import Event
import time

from elf_package import launch, private_env, request, require_port_closed, unused_port
from image_generation import http_server, png
from image_workbench import canvas
from smoke import bridge, serve


MODEL = "Tongyi-MAI/Z-Image-Turbo"
DOCUMENT = "image-fixture"
PROFILE = {"adapter": "beholdd", "sourceId": "beholdd-one", "model": MODEL, "width": 512, "height": 768, "steps": 9}


def isolated_handler(calls, content, gates, redirect_port=None):
    polls = Counter()

    class Fixture(BaseHTTPRequestHandler):
        protocol_version = "HTTP/1.1"

        def log_message(self, *_ignored):
            pass

        def reply(self, status, body, content_type="application/json"):
            raw = json.dumps(body).encode() if isinstance(body, dict) else body
            with suppress(OSError):
                self.send_response(status)
                self.send_header("Content-Type", content_type)
                self.send_header("Content-Length", str(len(raw)))
                self.end_headers()
                self.wfile.write(raw)

        def gate(self, label):
            if label not in gates:
                return True
            started, resume = gates[label]
            started.set()
            return resume.wait(12)

        def do_GET(self):
            calls.append(("GET", self.path, None))
            assert not self.headers.get("Authorization")
            if self.path == "/v1/models":
                self.reply(200, {"object": "list", "data": []})
                return
            if self.path == "/v1/images/models":
                if self.gate("models"):
                    self.reply(200, {"data": [{"id": MODEL}]})
                return
            prefix = "/v1/images/"
            assert self.path.startswith(prefix)
            identifier = self.path[len(prefix):]
            if identifier.endswith("/content"):
                prompt = identifier.removesuffix("/content")
                if prompt == "bad-image":
                    self.reply(200, b"not a PNG", "image/png")
                elif prompt == "too-large":
                    self.send_response(200)
                    self.send_header("Content-Length", str(16 * 1024 * 1024 + 1))
                    self.send_header("Connection", "close")
                    self.end_headers()
                    self.close_connection = True
                elif self.gate(prompt + "-content"):
                    self.reply(200, content, "image/png")
                return
            polls[identifier] += 1
            if identifier == "changed-id":
                self.reply(200, {"id": "other-job", "status": "completed"})
            elif identifier == "failed-job":
                self.reply(200, {"id": identifier, "status": "failed", "phase": "leaked fixture error"})
            elif polls[identifier] == 1 and identifier == "snapshot":
                self.reply(200, {"id": identifier, "status": "in_progress", "progress": 53.75, "phase": "denoising"})
            elif self.gate(identifier + "-poll"):
                self.reply(200, {"id": identifier, "status": "completed", "output": {"seed": 12345}})

        def do_POST(self):
            assert self.path == "/v1/images" and not self.headers.get("Authorization")
            payload = json.loads(self.rfile.read(int(self.headers["Content-Length"])))
            calls.append(("POST", self.path, payload))
            identifier = payload["prompt"]
            if not self.gate(identifier + "-post"):
                return
            if identifier == "bad-id":
                self.reply(202, {"id": "../other-job", "status": "queued"})
            elif identifier == "redirect":
                self.send_response(307)
                self.send_header("Location", f"http://127.0.0.1:{redirect_port}/v1/images")
                self.send_header("Content-Length", "0")
                self.end_headers()
            elif identifier in {"changed-id", "failed-job", "snapshot", "cancel-receipt", "restore-cancel"}:
                self.reply(202, {"id": identifier, "status": "queued", "progress": -8})
            else:
                self.reply(202, {"id": identifier, "status": "completed", "output": {"seed": 12345}})

        def do_DELETE(self):
            calls.append(("DELETE", self.path, None))
            assert self.path.startswith("/v1/images/")
            self.reply(200, {"status": "cancelled"})

    return Fixture


def verify(root, package, content, primary_port, alternative_port, calls, secondary, gates):
    exchange = root / "private exchange"
    exchange.mkdir(mode=0o700)
    authority = secrets.token_hex(24)
    (exchange / "window-authority").write_text(authority)
    (exchange / "window-authority").chmod(0o600)
    profile = root / "profile"
    session = root / "controlled stop"
    session.mkdir(mode=0o700)
    env = private_env(root / "runtime") | {
        "ANTIMATTER_STATE_DIR": str(profile), "ANTIMATTER_FOLDER_EXCHANGE": str(exchange),
        "ANTIMATTER_BEHOLDD_PORT": str(primary_port),
    }

    @contextmanager
    def application():
        if not package:
            with serve(profile, env, ready_timeout=35) as port:
                yield port
            return

        marker = session / "server-stop"
        marker.unlink(missing_ok=True)
        port = unused_port()
        token = secrets.token_hex(16)
        program = package / "share/antimatter"
        options = env | {"ANTIMATTER_SESSION_DIR": str(session), "ANTIMATTER_PORT": str(port),
                         "ANTIMATTER_READY_TOKEN": token, "ANTIMATTER_RENDERER_DIR": str(program / "renderer")}
        with launch([package / "bin/nilinterpreter", "--no-ai", program / "server.nil"], root, options) as (process, _):
            stop_by = time.monotonic() + 10
            while time.monotonic() < stop_by:
                assert process.poll() is None
                with suppress(OSError, HTTPException):
                    if request(port, "GET", "/healthz", timeout=0.25) == (200, token.encode()):
                        break
                time.sleep(0.025)
            else:
                raise AssertionError("Packaged Image server did not start")
            try:
                yield port
            finally:
                if process.poll() is None:
                    marker.touch()
                assert process.wait(timeout=6) == 0
                require_port_closed(port)

    def call(port, action, *args, **kwargs):
        return bridge(port, f"image-generation:{action}", authority, *args, **kwargs)

    def lookup(port, identity):
        return next(job for job in call(port, "state")["jobs"] if job["id"] == identity)

    def await_job(port, identity, predicate):
        stop_by = time.monotonic() + 10
        while time.monotonic() < stop_by:
            job = lookup(port, identity)
            if predicate(job):
                return job
            time.sleep(0.035)
        raise AssertionError(lookup(port, identity))

    def settled(port, identity):
        return await_job(port, identity, lambda entry: entry["state"] != "running")

    def start(port, prompt, seed=None):
        data = {"documentId": DOCUMENT, "prompt": prompt} | ({"seed": seed} if seed is not None else {})
        job = call(port, "start", data)["jobs"][0]
        assert job["state"] == "running"
        return job["id"]

    def methods_since(point):
        return [(method, path) for method, path, _ in calls[point:] if path != "/v1/models"]

    with application() as port:
        bridge(port, "image-generation:state", "invalid-authority", status=403)
        for identifier, kind, upstream in (("beholdd-one", "beholdd", primary_port),
                                           ("beholdd-two", "beholdd", alternative_port),
                                           ("different-kind", "openai-compatible", alternative_port)):
            bridge(port, "providers:add", {"id": identifier, "name": identifier, "kind": kind, "protocol": "openai-chat",
                                          "baseUrl": f"http://127.0.0.1:{upstream}/v1", "apiKey": "", "models": []})
        bridge(port, "image-editor:create", DOCUMENT, canvas())
        call(port, "configure", PROFILE | {"sourceId": "different-kind"}, status=422)
        call(port, "configure", PROFILE | {"steps": 21}, status=422)
        assert call(port, "configure", PROFILE | {"model": "missing-model"})["profile"]["model"] == "missing-model"
        no_model = settled(port, start(port, "unadvertised"))
        assert no_model["state"] == "failed" and "does not advertise" in no_model["error"], no_model
        assert methods_since(0) == [("GET", "/v1/images/models")]

        call(port, "configure", PROFILE)
        point = len(calls)
        call(port, "start", {"documentId": DOCUMENT, "prompt": "p" * 4001}, status=422)
        assert methods_since(point) == []
        snapshot = start(port, "snapshot", 42)
        assert gates["snapshot-post"][0].wait(5)
        call(port, "configure", PROFILE | {"sourceId": "beholdd-two", "steps": 3})
        current = bridge(port, "image-editor:read", DOCUMENT)["document"]
        bridge(port, "image-editor:commit", DOCUMENT, current["revision"],
               current | {"title": "Edited after submission", "revision": current["revision"] + 1})
        gates["snapshot-post"][1].set()
        progress = await_job(port, snapshot, lambda entry: entry["phase"] == "denoising")
        assert progress["progress"] == 53.75, progress
        complete = settled(port, snapshot)
        assert complete["state"] == "completed" and complete["seed"] == 12345 and complete["profile"] == PROFILE, complete
        (posted,) = [payload for method, _, payload in calls[point:] if method == "POST"]
        assert posted == {"model": MODEL, "prompt": "snapshot", "width": 512, "height": 768, "steps": 9, "seed": 42}
        assert methods_since(point) == [
            ("GET", "/v1/images/models"), ("POST", "/v1/images"), ("GET", "/v1/images/snapshot"),
            ("GET", "/v1/images/snapshot"), ("GET", "/v1/images/snapshot/content"),
        ] and not secondary
        document = bridge(port, "image-editor:read", DOCUMENT)["document"]
        assert document["title"] == "Edited after submission" and document["revision"] == 2
        assert [layer["id"] for layer in document["layers"]] == ["paint", complete["layerId"]]
        layer = document["layers"][1]
        files = profile / "image-documents" / f"assets-{DOCUMENT}"
        assert (files / layer["assetId"]).read_bytes() == content
        code, received = request(port, "POST", "/api/bridge", headers={
            "Origin": f"http://127.0.0.1:{port}", "Content-Type": "application/json",
        }, body=json.dumps({"channel": "image-editor:raster-read", "args": [authority, DOCUMENT, layer["assetId"]]}))
        assert code == 200 and received == content

        call(port, "configure", PROFILE)
        point = len(calls)
        gates["models"] = (Event(), Event())
        before_submit = start(port, "cancel-before-submission")
        assert gates["models"][0].wait(5)
        assert call(port, "cancel", before_submit)["jobs"][0]["state"] == "cancelled"
        gates.pop("models")[1].set()
        assert methods_since(point) == [("GET", "/v1/images/models")]

        point = len(calls)
        cancelled = start(port, "cancel-receipt")
        assert gates["cancel-receipt-post"][0].wait(5)
        during = call(port, "cancel", cancelled)["jobs"][0]
        assert during["state"] == "running" and during["phase"] == "cancelling"
        assert methods_since(point) == [("GET", "/v1/images/models"), ("POST", "/v1/images")]
        gates["cancel-receipt-post"][1].set()
        assert settled(port, cancelled)["state"] == "cancelled"
        assert methods_since(point) == [
            ("GET", "/v1/images/models"), ("POST", "/v1/images"), ("DELETE", "/v1/images/cancel-receipt"),
        ], methods_since(point)

        point = len(calls)
        during_content = start(port, "cancel-content")
        assert gates["cancel-content-content"][0].wait(5)
        dashboard = bridge(port, "inference-servers:list")[0]
        assert dashboard["running"] and dashboard["busy"] and dashboard["ownership"] == "external", dashboard
        call(port, "cancel", during_content)
        assert settled(port, during_content)["state"] == "cancelled"
        gates["cancel-content-content"][1].set()
        assert methods_since(point)[-1:] == [("DELETE", "/v1/images/cancel-content")]

        for prompt, issue in (("bad-id", "invalid image job ID"), ("redirect", "HTTP 307"), ("changed-id", "different image job ID"),
                              ("failed-job", "generation failed"), ("bad-image", "PNG"), ("too-large", "size limit")):
            point = len(calls)
            rejected = settled(port, start(port, prompt))
            assert rejected["state"] == "failed" and issue in rejected["error"], rejected
            if prompt in {"bad-id", "redirect"}:
                assert methods_since(point) == [("GET", "/v1/images/models"), ("POST", "/v1/images")]
            else:
                assert methods_since(point)[-1:] == [("DELETE", f"/v1/images/{prompt}")]
        assert bridge(port, "image-editor:read", DOCUMENT)["document"] == document
        assert not secondary

        if package:
            outstanding = start(port, "restore-cancel")
            await_job(port, outstanding, lambda item: item["phase"] == "queued")
            point = len(calls)
            (session / "server-stop").touch()
            stop_by = time.monotonic() + 5
            while time.monotonic() < stop_by and ("DELETE", "/v1/images/restore-cancel") not in methods_since(point):
                time.sleep(0.02)
            assert ("DELETE", "/v1/images/restore-cancel") in methods_since(point)

    saved = profile / "image-generation.json"
    stored = json.loads(saved.read_bytes())
    if package:
        assert stored["jobs"][0]["state"] == "cancelled", stored["jobs"][0]
    stored["jobs"][0].update(state="running", remoteId="foreign-stored-id")
    saved.write_text(json.dumps(stored))
    point = len(calls)
    with application() as port:
        restored = call(port, "state")["jobs"][0]
        assert restored["state"] == "failed" and "interrupted" in restored["error"] and "remoteId" not in restored
    assert len(calls) == point and not secondary


if __name__ == "__main__":
    parser = ArgumentParser(description=__doc__)
    parser.add_argument("--package", type=Path)
    parser.add_argument("--full-size-response", action="store_true")
    options = parser.parse_args()
    package = options.package.resolve(strict=True) if options.package else None
    with tempfile.TemporaryDirectory(prefix="beholdd-image-fixture-") as directory:
        trace, secondary = [], []
        gates = {label: (Event(), Event()) for label in ("snapshot-post", "cancel-receipt-post", "cancel-content-content")}
        pixels = png(options.full_size_response)
        with (http_server(isolated_handler(secondary, pixels, {})) as alternative,
              http_server(isolated_handler(trace, pixels, gates, alternative)) as origin):
            try:
                verify(Path(directory), package, pixels, origin, alternative, trace, secondary, gates)
            finally:
                for _, release in gates.values():
                    release.set()
    print("Beholdd Image verified scoped discovery, submission, polling, PNG delivery, cancellation, and interrupted history.")
