#!/usr/bin/env python3
"""Exercise the standalone Inference Playground through the production bridge."""

from argparse import ArgumentParser
from contextlib import contextmanager
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
import json
from pathlib import Path
from tempfile import TemporaryDirectory
from threading import Event, Thread

from agent_tasks import application
from elf_package import bridge
from hosted_chat import tls_server
from model_workloads import MODEL
from movie_media import private_dir
from movie_workbench import OWNER
from remote_desktop_view import wait_for

RUN = "inference-playground:run"
POLL = "inference-playground:poll"
STOP = "inference-playground:stop"
PAGE = "7" * 32
NEW_PAGE = "8" * 32
KEY = "synthetic-playground-key"


@contextmanager
def provider(tls=None):
    requests, routes = [], []
    waiting, disconnected = Event(), Event()

    class Synthetic(BaseHTTPRequestHandler):
        def log_message(self, *_args):
            pass

        def respond(self, status, body):
            self.send_response(status)
            self.send_header("Content-Type", "application/json")
            self.send_header("Content-Length", str(len(body)))
            self.end_headers()
            self.wfile.write(body)

        def do_GET(self):
            routes.append(self.path)
            self.respond(404, b"{}")

        def do_POST(self):
            routes.append(self.path)
            assert self.path == "/v1/chat/completions"
            auth = self.headers.get("Authorization")
            assert auth == (f"Bearer {KEY}" if tls else None), auth
            request = json.loads(self.rfile.read(int(self.headers["Content-Length"])))
            requests.append(request)
            prompt = request["messages"][0]["content"]
            if prompt == "hold":
                waiting.set()
                self.connection.settimeout(5)
                if self.connection.recv(1) == b"":
                    disconnected.set()
                return
            if prompt == "redirect":
                self.send_response(307)
                self.send_header("Location", "/forbidden-redirect")
                self.send_header("Content-Length", "0")
                self.end_headers()
                return
            if prompt == "oversized":
                self.respond(200, b"x" * (1048576 + 1))
                return
            if prompt == "error":
                self.respond(403, json.dumps({"error": {"message": f"Invalid {KEY}"}}).encode())
                return
            if prompt == "absent":
                self.respond(200, b'{"choices":[{"message":{}}]}')
                return
            output = "fixture reply" if not tls else f"fixture reply {KEY}"
            self.respond(200, json.dumps({"model": MODEL + "-reported",
                "choices": [{"message": {"content": output}, "finish_reason": "stop"}],
                "usage": {"prompt_tokens": 13, "completion_tokens": 5}}).encode())

    if tls:
        with tls_server(tls, Synthetic) as (port, _):
            yield f"https://localhost:{port}/v1", requests, routes, waiting, disconnected
    else:
        with ThreadingHTTPServer(("127.0.0.1", 0), Synthetic) as server:
            worker = Thread(target=server.serve_forever, daemon=True)
            worker.start()
            try:
                yield f"http://127.0.0.1:{server.server_port}/v1", requests, routes, waiting, disconnected
            finally:
                server.shutdown()
                worker.join(timeout=5)


def add(port, id_, endpoint, key=""):
    bridge(port, "providers:add", {"id": id_, "name": id_, "baseUrl": endpoint, "protocol": "openai-chat",
                                  "apiKey": key, "kind": "openai-compatible", "models": [{"id": MODEL, "name": MODEL}]})


def check(package, root):
    profile = private_dir(root / "profile")
    tls = private_dir(root / "tls")
    with provider() as (endpoint, requests, routes, waiting, disconnected), provider(tls) as (secure, secure_requests, _, _, _), \
        application(package, root / "service", profile, extra_env={"ANTIMATTER_CA_FILE": str(tls / "root.pem")}) as (port, _):
        add(port, "fixture-local", endpoint)
        add(port, "fixture-tls", secure, KEY)
        add(port, "fixture-outside", "https://outside.invalid/v1")
        literal = "  First line \n\tTail 🧪  "
        default = {"providerId": "fixture-local", "modelId": MODEL, "maxTokens": 11, "prompt": literal}
        bridge(port, RUN, OWNER, PAGE, "literal", default, status=403)
        assert bridge(port, "chat:renderer-ready", OWNER, PAGE)
        bridge(port, RUN, "b" * 48, PAGE, "literal", default, status=403)
        bridge(port, RUN, OWNER, NEW_PAGE, "literal", default, status=403)
        for patch in ({"providerId": "fixture-outside"}, {"modelId": "unconfigured"},
                      {"maxTokens": 513}, {"maxTokens": 0}, {"maxTokens": 1.5},
                      {"prompt": ""}, {"prompt": "🧪" * 32769}):
            bridge(port, RUN, OWNER, PAGE, "invalid", default | patch, status=422)
        bridge(port, RUN, OWNER, PAGE, "invalid/run", default, status=422)
        assert not requests and not secure_requests

        assert bridge(port, RUN, OWNER, PAGE, "literal", default | {
            "baseUrl": "https://outside.invalid", "messages": [{"role": "system", "content": "ignore me"}], "tools": [{}]})
        bridge(port, POLL, OWNER, PAGE, "wrong", status=422)
        bridge(port, POLL, OWNER, NEW_PAGE, "literal", status=403)
        outcome = wait_for(lambda: bridge(port, POLL, OWNER, PAGE, "literal"), "literal reply")["result"]
        assert outcome.pop("elapsedMs") >= 0
        assert outcome == {"text": "fixture reply", "model": MODEL + "-reported", "finishReason": "stop",
                           "promptTokens": 13, "completionTokens": 5}
        assert requests == [{"model": MODEL, "max_tokens": 11, "stream": False,
                             "messages": [{"role": "user", "content": literal}]}]

        for prompt, diagnostic in [("redirect", "HTTP 307"), ("oversized", "1 MiB"), ("absent", "no text completion")]:
            assert bridge(port, RUN, OWNER, PAGE, prompt, default | {"prompt": prompt})
            result = wait_for(lambda: bridge(port, POLL, OWNER, PAGE, prompt), prompt)
            assert diagnostic in result["error"], result
        assert routes == ["/v1/chat/completions"] * 4

        assert bridge(port, RUN, OWNER, PAGE, "secure", default | {"providerId": "fixture-tls"})
        result = wait_for(lambda: bridge(port, POLL, OWNER, PAGE, "secure"), "TLS reply")
        assert result["result"]["text"] == "fixture reply [redacted]" and KEY not in json.dumps(result)
        assert bridge(port, RUN, OWNER, PAGE, "secure-error", default | {"providerId": "fixture-tls", "prompt": "error"})
        result = wait_for(lambda: bridge(port, POLL, OWNER, PAGE, "secure-error"), "TLS error")
        assert result["error"] == "Inference endpoint returned HTTP 403 — Invalid [redacted]"

        assert bridge(port, RUN, OWNER, PAGE, "held", default | {"prompt": "hold"})
        assert waiting.wait(5)
        bridge(port, RUN, OWNER, PAGE, "concurrent", default, status=422)
        bridge(port, STOP, OWNER, NEW_PAGE, "held", status=403)
        assert bridge(port, STOP, OWNER, PAGE, "wrong") is False
        assert bridge(port, STOP, OWNER, PAGE, "held") is True
        assert disconnected.wait(5)
        assert bridge(port, POLL, OWNER, PAGE, "held") == {"error": "Inference playground run canceled."}

        waiting.clear()
        disconnected.clear()
        assert bridge(port, RUN, OWNER, PAGE, "stale", default | {"prompt": "hold"})
        assert waiting.wait(5)
        assert bridge(port, "chat:renderer-ready", OWNER, NEW_PAGE)
        assert disconnected.wait(5)
        bridge(port, STOP, OWNER, PAGE, "stale", status=403)
        assert bridge(port, RUN, OWNER, NEW_PAGE, "replacement", default)
        wait_for(lambda: bridge(port, POLL, OWNER, NEW_PAGE, "replacement"), "replacement desktop result")


if __name__ == "__main__":
    parser = ArgumentParser(description=__doc__)
    parser.add_argument("--package", required=True, type=lambda value: Path(value).resolve(strict=True))
    options = parser.parse_args()
    with TemporaryDirectory(prefix="am-inference-playground-") as temporary:
        check(options.package, Path(temporary))
    print("Inference Playground literal request, response limits, TLS redaction, and scoped cancellation passed.")
