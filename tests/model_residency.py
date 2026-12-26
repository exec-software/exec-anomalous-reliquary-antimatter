#!/usr/bin/env python3
"""Exercise Model Residency exclusively against private loopback fixture engines."""

from argparse import ArgumentParser
from concurrent.futures import ThreadPoolExecutor
from contextlib import ExitStack, contextmanager
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
import json
from pathlib import Path
from threading import Event, Thread
import tempfile
from urllib.parse import quote

from elf_package import packaged_server, private_env
from local_chat import start_payload
from smoke import bridge, request, serve


NATIVE_ID = "library/Blue λ:latest"
OLLAMA_ID = "fixture:latest"
NATIVE_INFO = {
    "schema_version": 1, "service": "beholdd", "generation": 2, "runtime": "native",
    "execution_backends": ["cpu"], "architectures": ["llama"], "model_formats": ["gguf"],
    "operations": {"unload": True},
}


@contextmanager
def engine(kind, catalog, info=(200, NATIVE_INFO)):
    class Handler(BaseHTTPRequestHandler):
        protocol_version = "HTTP/1.0"

        def log_message(self, *args):
            pass

        def send_json(self, status, payload):
            encoded = json.dumps(payload).encode()
            self.send_response(status)
            self.send_header("Content-Type", "application/json")
            self.send_header("Content-Length", str(len(encoded)))
            self.end_headers()
            try:
                self.wfile.write(encoded)
            except (BrokenPipeError, ConnectionResetError):
                pass

        def do_GET(self):
            self.server.gets.append(self.path)
            if self.path == "/v1/beholdd/info":
                self.server.info_started.set()
                if self.server.block_info:
                    self.server.info_release.wait(3)
                self.send_json(*self.server.info)
            elif kind == "ollama" and self.path == "/api/ps":
                self.send_json(200, self.server.catalog)
            elif kind == "redirect" and self.path == "/api/ps":
                self.send_response(302)
                self.send_header("Location", "/never-follow")
                self.send_header("Content-Length", "0")
                self.end_headers()
            elif kind != "ollama" and self.path == "/v1/models":
                self.send_json(200, self.server.catalog)
            else:
                self.send_json(404, {"other": "unexpected path"})

        def do_POST(self):
            raw = self.rfile.read(int(self.headers.get("Content-Length", "0")))
            body = json.loads(raw) if raw else None
            self.server.posts.append((self.path, body))
            if self.path == "/v1/chat/completions":
                self.send_response(200)
                self.send_header("Content-Type", "text/event-stream")
                self.end_headers()
                self.server.chat_started.set()
                self.server.chat_release.wait(5)
                return
            if kind == "ollama" and self.path == "/api/generate":
                if body == {"model": OLLAMA_ID, "keep_alive": 0}:
                    self.server.catalog["models"] = [item for item in self.server.catalog["models"] if item.get("model") != OLLAMA_ID]
                    self.send_json(200, {"done": True, "done_reason": "unload"})
                else:
                    self.send_json(400, {"error": "Not an empty lease"})
                return
            if kind == "beholdd" and self.path.startswith("/v1/models/") and self.path.endswith("/unload"):
                self.server.unload_started.set()
                if self.server.block_unload:
                    self.server.unload_release.wait(3)
                self.send_json(200, {"ok": True})
                return
            self.send_json(404, {"other": "unexpected path"})

    with ThreadingHTTPServer(("127.0.0.1", 0), Handler) as server:
        server.catalog, server.info = catalog, info
        server.gets, server.posts = [], []
        server.block_info = server.block_unload = False
        server.chat_started, server.chat_release = Event(), Event()
        server.info_started, server.info_release = Event(), Event()
        server.unload_started, server.unload_release = Event(), Event()
        thread = Thread(target=server.serve_forever, daemon=True)
        thread.start()
        try:
            yield server
        finally:
            server.chat_release.set()
            server.info_release.set()
            server.unload_release.set()
            server.shutdown()
            thread.join(5)


def add_source(port, source_id, kind, endpoint, model):
    return bridge(port, "providers:add", {
        "id": source_id, "name": source_id, "kind": kind,
        "baseUrl": f"http://127.0.0.1:{endpoint.server_port}/v1", "protocol": "openai-chat",
        "apiKey": "", "supportsStreaming": True,
        "models": [{"id": model, "name": model}],
    })


def list_sources(port):
    return {source["sourceId"]: source for source in bridge(port, "residency:list")}


def unload_status(port, source, model):
    code, response = request(port, "POST", "/api/bridge", {
        "Origin": f"http://127.0.0.1:{port}", "Content-Type": "application/json",
    }, json.dumps({"channel": "residency:unload", "args": [source, model]}))
    return code, json.loads(response)


def native_catalog():
    return {"data": [{"id": NATIVE_ID, "loaded": True, "host_rss_bytes": 41}], "memory": {"vram_used_bytes": 87}}


def main():
    parser = ArgumentParser(description=__doc__)
    parser.add_argument("--package", type=Path)
    package = parser.parse_args().package
    with ExitStack() as fixtures:
        temp = Path(fixtures.enter_context(tempfile.TemporaryDirectory(prefix="antimatter-residency-")))
        ollama = fixtures.enter_context(engine("ollama", {"models": [
            {"model": OLLAMA_ID, "size": 100, "size_vram": 70},
            {"name": "unconfigured:other", "size": 200, "size_vram": 20},
        ]}))
        native = fixtures.enter_context(engine("beholdd", native_catalog()))
        replacement = fixtures.enter_context(engine("beholdd", native_catalog()))
        legacy = fixtures.enter_context(engine("beholdd", {"data": [
            {"id": "stuck", "residency": "dead", "residency_detail": "Worker has stopped responding", "host_rss_bytes": 42},
            {"id": "free", "residency": "absent"}, {"id": "old", "loaded": True},
        ], "memory": {"vram_used_bytes": 100}}, info=(404, {})))
        ambiguous = fixtures.enter_context(engine("beholdd", native_catalog(), info=(501, {})))
        redirect = fixtures.enter_context(engine("redirect", {}))
        state = temp / "profile"
        env = private_env(temp)
        host = packaged_server(package.resolve(), temp, env | {"ANTIMATTER_STATE_DIR": str(state)}) if package else serve(state, env)
        port = fixtures.enter_context(host)
        assert list_sources(port) == {}
        add_source(port, "ollama", "ollama", ollama, OLLAMA_ID)
        native_config = add_source(port, "native", "beholdd", native, NATIVE_ID)
        add_source(port, "legacy", "beholdd", legacy, "stuck")
        add_source(port, "ambiguous", "beholdd", ambiguous, NATIVE_ID)
        add_source(port, "unsupported", "llama-cpp", native, NATIVE_ID)
        add_source(port, "redirect", "ollama", redirect, OLLAMA_ID)
        reports = list_sources(port)
        assert set(reports) == {"ollama", "native", "legacy", "ambiguous", "redirect"}, reports
        assert reports["ollama"] == {
            "sourceId": "ollama", "supported": True, "canUnload": True, "vramBytes": 90,
            "models": [{"id": OLLAMA_ID, "state": "live", "hostBytes": 100},
                       {"id": "unconfigured:other", "state": "live", "hostBytes": 200}],
        }, reports["ollama"]
        assert reports["native"] == {
            "sourceId": "native", "supported": True, "canUnload": True, "unloadRequiresIdle": True,
            "vramBytes": 87, "models": [{"id": NATIVE_ID, "state": "live", "hostBytes": 41}],
        }, reports["native"]
        assert reports["legacy"]["canUnload"] and "unloadRequiresIdle" not in reports["legacy"]
        assert reports["legacy"]["models"] == [
            {"id": "stuck", "state": "dead", "detail": "Worker has stopped responding", "hostBytes": 42},
            {"id": "old", "state": "live"},
        ], reports["legacy"]
        assert not reports["ambiguous"]["canUnload"] and "does not advertise" in reports["ambiguous"]["unloadUnavailableReason"]
        assert "HTTP 302" in reports["redirect"]["error"] and "/never-follow" not in redirect.gets
        for src, model, bad in (("unsupported", "one", 422), ("unconfigured", "one", 422),
                                ("native", "..", 400), ("native", "invalid\nmodel", 400)):
            bridge(port, "residency:unload", src, model, status=bad)
        assert ambiguous.posts == []
        bridge(port, "residency:unload", "ambiguous", NATIVE_ID, status=422)
        assert ambiguous.posts == []

        reported = bridge(port, "residency:unload", "ollama", OLLAMA_ID)
        assert reported is None
        assert ollama.posts == [("/api/generate", {"model": OLLAMA_ID, "keep_alive": 0})]
        assert [entry["id"] for entry in list_sources(port)["ollama"]["models"]] == ["unconfigured:other"]
        assert bridge(port, "residency:unload", "ollama", OLLAMA_ID) is None
        assert bridge(port, "residency:unload", "legacy", "stuck") is None
        assert legacy.posts == [("/v1/models/stuck/unload", None)]

        ambiguous.info = (200, {**NATIVE_INFO, "operations": {"unload": False}})
        assert list_sources(port)["ambiguous"]["unloadRequiresIdle"]
        bridge(port, "residency:unload", "ambiguous", NATIVE_ID, status=422)
        ambiguous.info = (200, {**NATIVE_INFO, "execution_backends": ["cpu", "cpu"]})
        rejected = list_sources(port)["ambiguous"]
        assert not rejected["canUnload"] and rejected["models"] and "Could not verify" in rejected["unloadUnavailableReason"]
        bridge(port, "residency:unload", "ambiguous", NATIVE_ID, status=422)
        assert ambiguous.posts == []

        turn = bridge(port, "chat:stream", start_payload(native_config, "residency-turn", "Hold this turn"))
        assert native.chat_started.wait(2)
        assert list_sources(port)["native"]["models"][0]["turns"] == 1
        add_source(port, "same-engine", "beholdd", native, NATIVE_ID)
        code, denied = unload_status(port, "native", NATIVE_ID)
        assert code == 422 and "active turns" in denied["error"]
        code, denied = unload_status(port, "same-engine", NATIVE_ID)
        assert code == 422 and "active turns" in denied["error"]
        assert all(not path.endswith("/unload") for path, body in native.posts)
        bridge(port, "chat:cancel", turn["id"], turn["receipt"])
        native.chat_release.set()
        assert "turns" not in list_sources(port)["native"]["models"][0]
        bridge(port, "providers:delete", "same-engine")

        with ThreadPoolExecutor(1) as caller:
            native.info_started.clear()
            native.block_info = True
            pending = caller.submit(unload_status, port, "native", NATIVE_ID)
            assert native.info_started.wait(2)
            bridge(port, "providers:delete", "native")
            replacement_config = add_source(port, "native", "beholdd", replacement, NATIVE_ID)
            native.info_release.set()
            code, stale = pending.result(timeout=5)
            assert code == 422 and "source changed" in stale["error"]
            assert all(not path.endswith("/unload") for path, body in native.posts) and not replacement.posts

            replacement.block_unload = True
            alias = add_source(port, "same-engine", "beholdd", replacement, NATIVE_ID)
            pending = caller.submit(unload_status, port, "native", NATIVE_ID)
            assert replacement.unload_started.wait(2)
            bridge(port, "residency:unload", "native", NATIVE_ID, status=422)
            bridge(port, "chat:stream", start_payload(replacement_config, "blocked-turn", "Do not start"), status=422)
            bridge(port, "chat:stream", start_payload(alias, "blocked-alias", "Do not start"), status=422)
            replacement.unload_release.set()
            assert pending.result(timeout=5) == (200, {"ok": True, "result": None})
            assert replacement.posts == [(f"/v1/models/{quote(NATIVE_ID, safe='')}/unload", None)]

    print("Model Residency list, Beholdd capability checks, active turns, and native and legacy unload passed.")


if __name__ == "__main__":
    main()
