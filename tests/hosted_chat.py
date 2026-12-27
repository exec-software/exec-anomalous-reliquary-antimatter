"""Exercise HTTPS trust, session credentials, and hosted Chat and Responses sources."""

import argparse
import contextlib
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
import json
from pathlib import Path
import ssl
import subprocess
import tempfile
from threading import Thread
import time

from assistant_setup import DEFAULT_IDENTITY
from elf_package import packaged_server, private_env
from local_chat import wait_for_update
from smoke import bridge, serve

KEY = "fixture-session-token"
ROTATED = "fixture-replacement-token"
MODEL = "hosted-test-model"
ZEN_SOURCE = "hosted-zen"
ZEN_MODEL = "zen-custom-gpt"
ZEN_LISTED_MODELS = ("zen-listed-gpt", "zen-listed-claude")


def create_certificate(directory, subject_alt_name="DNS:localhost"):
    """Create a private trust root and loopback certificate for this process."""
    def openssl(*args):
        subprocess.run(
            ["openssl", *args], cwd=directory, check=True,
            stdout=subprocess.DEVNULL, stderr=subprocess.PIPE,
        )

    (directory / "server.ext").write_text(
        "basicConstraints=critical,CA:FALSE\n"
        f"subjectAltName={subject_alt_name}\n"
        "extendedKeyUsage=serverAuth\n",
        encoding="utf-8",
    )
    openssl(
        "req", "-x509", "-newkey", "rsa:2048", "-nodes", "-days", "2",
        "-keyout", "root.key", "-out", "root.pem", "-subj", "/CN=Antimatter HTTPS Test Root",
        "-addext", "basicConstraints=critical,CA:TRUE",
        "-addext", "keyUsage=critical,keyCertSign,cRLSign",
    )
    openssl(
        "req", "-new", "-newkey", "rsa:2048", "-nodes", "-keyout", "server.key",
        "-out", "server.csr", "-subj", "/CN=localhost",
    )
    openssl(
        "x509", "-req", "-in", "server.csr", "-CA", "root.pem", "-CAkey", "root.key",
        "-CAcreateserial", "-days", "1", "-out", "server.pem", "-extfile", "server.ext",
    )


@contextlib.contextmanager
def tls_server(directory, handler, subject_alt_name="DNS:localhost"):
    create_certificate(directory, subject_alt_name)
    server_names = []
    certificate = ssl.SSLContext(ssl.PROTOCOL_TLS_SERVER)
    certificate.minimum_version = ssl.TLSVersion.TLSv1_2
    certificate.load_cert_chain(directory / "server.pem", directory / "server.key")
    certificate.set_alpn_protocols(["http/1.1"])
    certificate.sni_callback = lambda _socket, name, _context: server_names.append(name)
    with ThreadingHTTPServer(("127.0.0.1", 0), handler) as server:
        server.socket = certificate.wrap_socket(server.socket, server_side=True)
        worker = Thread(target=server.serve_forever, daemon=True)
        worker.start()
        try:
            yield server.server_port, server_names
        finally:
            server.shutdown()
            worker.join(timeout=5)


@contextlib.contextmanager
def hosted_fixture(directory):
    requests = []

    class Hosted(BaseHTTPRequestHandler):
        protocol_version = "HTTP/1.1"

        def log_message(self, _format, *_arguments):
            pass

        def output(self, status, kind, body, headers=None):
            self.send_response(status)
            self.send_header("Content-Type", kind)
            self.send_header("Content-Length", str(len(body)))
            for name, value in (headers or {}).items():
                self.send_header(name, value)
            self.end_headers()
            self.wfile.write(body)

        def document(self, status, body):
            self.output(status, "application/json", json.dumps(body).encode())

        def events(self, events, *, delay_after_first=0):
            chunks = [b"data: " + json.dumps(item).encode() + b"\n\n" for item in events]
            if delay_after_first:
                self.send_response(200)
                self.send_header("Content-Type", "text/event-stream")
                self.send_header("Content-Length", str(sum(map(len, chunks))))
                self.end_headers()
                self.wfile.write(chunks[0])
                self.wfile.flush()
                time.sleep(delay_after_first)
                self.wfile.write(b"".join(chunks[1:]))
                return
            self.output(200, "text/event-stream", b"".join(chunks))

        def do_GET(self):
            requests.append((self.path, self.headers.get("Authorization"), self.headers.get("Host")))
            if self.path == "/redirect/models":
                self.output(302, "text/plain", b"", {"Location": "/unexpected/models"})
                return
            if self.path not in ("/chat/v1/models", "/responses/v1/models", "/zen/v1/models"):
                self.document(404, {})
            elif self.headers.get("Authorization") not in (f"Bearer {KEY}", f"Bearer {ROTATED}"):
                self.document(401, {"error": "Invalid key"})
            else:
                models = ZEN_LISTED_MODELS if self.path == "/zen/v1/models" else (MODEL,)
                self.document(200, {"data": [{"id": model} for model in models]})

        def do_POST(self):
            requests.append((self.path, self.headers.get("Authorization"), self.headers.get("Host")))
            length = int(self.headers["Content-Length"])
            payload = json.loads(self.rfile.read(length))
            zen = self.path == "/zen/v1/responses"
            key, model = (ROTATED, ZEN_MODEL) if zen else (KEY, MODEL)
            assert self.headers.get("Authorization") == f"Bearer {key}"
            assert payload["model"] == model and payload["stream"] is True
            assert "tools" not in payload
            assert "return_progress" not in payload and "cache_prompt" not in payload
            expected = [
                {"role": "system", "content": DEFAULT_IDENTITY},
                {"role": "user", "content": "Say hello"},
            ]
            if self.path == "/chat/v1/chat/completions":
                assert payload["messages"] == expected
                self.events([
                    {"choices": [{"delta": {"role": "assistant"}, "finish_reason": None}],
                     "prompt_progress": {"total": 19, "cache": 3, "processed": 7, "time_ms": 10}},
                    {"choices": [{"delta": {"content": "Chat over TLS"}, "finish_reason": "stop"}]},
                    {"choices": [], "usage": {
                        "prompt_tokens": 19, "completion_tokens": 4,
                        "prompt_tokens_details": {"cached_tokens": 3},
                        "completion_tokens_details": {"reasoning_tokens": 1},
                    }, "timings": {
                        "prompt_n": 99, "cache_n": 10, "predicted_n": 10, "prompt_ms": 105,
                        "predicted_ms": 102, "prompt_per_second": 5, "predicted_per_second": 3,
                    }},
                ], delay_after_first=0.18)
                return
            assert self.path in ("/responses/v1/responses", "/zen/v1/responses")
            assert payload["input"] == expected
            assert "messages" not in payload
            assert payload["max_output_tokens"] == 16 and payload["store"] is False
            self.events([
                {"type": "response.reasoning_summary_text.delta", "delta": "Separate reasoning"},
                {"type": "response.output_text.delta", "delta": "Responses over TLS"},
                {"type": "response.completed", "response": {
                    "status": "completed",
                    "output": [{"type": "message", "content": [{"type": "output_text", "text": "Responses over TLS"}]}],
                }},
            ])

    with tls_server(directory, Hosted) as (port, server_names):
        yield port, requests, server_names


def probe_input(base_url, protocol="openai-chat", key=KEY):
    return {"baseUrl": base_url, "protocol": protocol, "apiKey": key}


def add_hosted(app, base_url, protocol, source_id):
    probe = probe_input(base_url, protocol)
    discovered = bridge(app, "providers:probe", probe)
    assert discovered["ok"], discovered
    saved = bridge(app, "providers:add", {
        **probe,
        "id": source_id,
        "kind": "openai" if protocol == "openai-responses" else "openai-compatible",
        "name": source_id,
        "models": discovered["models"],
        "supportsStreaming": True,
    })
    assert saved["credentialConfigured"] is True and "apiKey" not in saved
    return saved


def complete_model(app, source, model=MODEL):
    turn = bridge(app, "chat:stream", {
        "requestId": source["id"] + "-turn",
        "threadId": source["id"] + "-thread",
        "providerId": source["id"],
        "model": model,
        "messages": [{"id": "question", "role": "user", "content": "Say hello"}],
        "maxTokens": 16,
    })
    terminal = wait_for_update(app, turn, 0, lambda update: update["phase"] != "running")
    assert terminal["phase"] == "complete", terminal
    return terminal


def add_zen(app, base_url, requests):
    candidate = {
        **probe_input(base_url, "openai-responses"),
        "id": ZEN_SOURCE,
        "kind": "opencode-zen",
        "name": "OpenCode Zen (Responses)",
        "models": [],
        "supportsStreaming": True,
    }
    existing = bridge(app, "providers:list")
    before = list(requests)
    bridge(app, "providers:add", candidate | {"protocol": "openai-chat"}, status=422)
    bridge(app, "providers:add", candidate | {"apiKey": ""}, status=422)
    assert requests == before and bridge(app, "providers:list") == existing

    observed = bridge(app, "providers:probe", probe_input(base_url, "openai-responses"))
    assert observed["ok"] and {item["id"] for item in observed["models"]} == set(ZEN_LISTED_MODELS), observed
    saved = bridge(app, "providers:add", candidate)
    assert saved["kind"] == "opencode-zen" and saved["protocol"] == "openai-responses"
    assert saved["credentialConfigured"] and "apiKey" not in saved
    assert saved["models"] == []

    refreshed = bridge(app, "providers:refresh", ZEN_SOURCE)
    assert refreshed["ok"] and {item["id"] for item in refreshed["models"]} == set(ZEN_LISTED_MODELS), refreshed
    assert bridge(app, "providers:list") == [*existing, saved]
    manual = {"id": ZEN_MODEL, "name": "Manually selected Zen model", "contextWindow": 32768}
    declared = bridge(app, "providers:model-declare", ZEN_SOURCE, manual)
    assert declared["models"] == [manual | {"manuallyDeclared": True}], declared
    choice = {"providerId": ZEN_SOURCE, "modelId": ZEN_MODEL}
    assert bridge(app, "model:set", ZEN_SOURCE, ZEN_MODEL) == choice
    store_path = Path(bridge(app, "providers:storeInfo")["path"])
    stored = store_path.read_bytes()
    assert KEY.encode() not in stored
    assert bridge(app, "providers:refresh", ZEN_SOURCE)["ok"]
    assert store_path.read_bytes() == stored
    assert bridge(app, "providers:list") == [*existing, declared]
    assert bridge(app, "model:get") == choice
    return declared


def verify_zen_after_restart(app, source, requests):
    assert bridge(app, "model:get") == {"providerId": ZEN_SOURCE, "modelId": ZEN_MODEL}
    before = list(requests)
    blocked = bridge(app, "providers:readiness", ZEN_SOURCE)
    assert blocked["state"] == "unreachable" and "key" in blocked["detail"].lower(), blocked
    assert requests == before
    replacement = bridge(app, "providers:credential-replace", {"id": ZEN_SOURCE, "apiKey": ROTATED})
    assert replacement == source
    result = complete_model(app, source, ZEN_MODEL)
    assert result["events"] == [
        {"kind": "reasoning", "content": "Separate reasoning"},
        {"kind": "content", "content": "Responses over TLS"},
    ], result
    assert [(path, key) for path, key, _host in requests if path.startswith("/zen/")] == [
        ("/zen/v1/models", f"Bearer {KEY}"),
        ("/zen/v1/models", f"Bearer {KEY}"),
        ("/zen/v1/models", f"Bearer {KEY}"),
        ("/zen/v1/responses", f"Bearer {ROTATED}"),
    ]
    assert ROTATED.encode() not in Path(bridge(app, "providers:storeInfo")["path"]).read_bytes()


def main(package=None):
    with tempfile.TemporaryDirectory(prefix="antimatter-hosted-chat-") as temp:
        root = Path(temp)
        state = root / "profile"

        def application(profile, trust):
            if package:
                env = private_env(root) | trust | {"ANTIMATTER_STATE_DIR": str(profile)}
                return packaged_server(package, root, env)
            return serve(profile, trust, ready_timeout=25)

        with hosted_fixture(root) as (endpoint, requests, server_names):
            base = f"https://localhost:{endpoint}"
            chat_url = base + "/chat/v1"
            with application(root / "untrusted", {"ANTIMATTER_CA_FILE": ""}) as app:
                untrusted = bridge(app, "providers:probe", probe_input(chat_url))
                assert not untrusted["ok"] and untrusted["error"], untrusted
                assert requests == []
            trust = {"ANTIMATTER_CA_FILE": str(root / "root.pem")}
            with application(state, trust) as app:
                mismatch = bridge(app, "providers:probe", probe_input(f"https://127.0.0.1:{endpoint}/chat/v1"))
                assert not mismatch["ok"] and mismatch["error"], mismatch
                assert requests == []
                bridge(app, "providers:probe", probe_input(f"http://127.0.0.1:{endpoint}/chat/v1"), status=422)
                redirect = bridge(app, "providers:probe", probe_input(base + "/redirect"))
                assert not redirect["ok"] and redirect["error"], redirect
                assert [entry[0] for entry in requests] == ["/redirect/models"]
                chat = add_hosted(app, chat_url, "openai-chat", "hosted-chat")
                native = add_hosted(app, base + "/responses/v1", "openai-responses", "hosted-native")
                assert bridge(app, "providers:readiness", chat["id"])["state"] == "ready"
                terminal = complete_model(app, chat)
                assert terminal["events"] == [{"kind": "content", "content": "Chat over TLS"}]
                observed = terminal["inferenceMetrics"]
                assert all(
                    (item["id"], item["providerId"], item["model"], item["round"])
                    == (chat["id"] + "-turn", chat["id"], MODEL, 1) for item in observed
                ), observed
                started, streaming, completed = [item["metrics"] for item in observed]
                assert [item["phase"] for item in (started, streaming, completed)] == ["started", "streaming", "complete"]
                assert all("promptProgress" not in item for item in (started, streaming, completed))
                assert "firstTokenMs" not in started and streaming["firstTokenKind"] == "text"
                assert 120 <= streaming["firstTokenMs"] == completed["firstTokenMs"] <= completed["requestDurationMs"]
                assert tuple(completed[key] for key in ("promptTokens", "completionTokens", "cachedPromptTokens", "reasoningTokens")) == (19, 4, 3, 1)
                assert not {"prefillTokens", "promptMs", "decodeMs", "promptTokensPerSecond", "decodeTokensPerSecond"} & completed.keys()
                assert complete_model(app, native)["events"] == [
                    {"kind": "reasoning", "content": "Separate reasoning"},
                    {"kind": "content", "content": "Responses over TLS"},
                ]
                zen = add_zen(app, base + "/zen/v1", requests)
                store = bridge(app, "providers:storeInfo")
                assert store["credentialStorage"] == "session"
                stored = Path(store["path"]).read_text(encoding="utf-8")
                assert KEY not in stored
                assert server_names.count("localhost") >= 6, server_names
                assert all(entry[2] == f"localhost:{endpoint}" for entry in requests)
            with application(state, trust) as app:
                loaded = bridge(app, "providers:list")
                assert len(loaded) == 3 and not any(source["credentialConfigured"] for source in loaded)
                assert loaded[-1] == zen | {"credentialConfigured": False}
                verify_zen_after_restart(app, zen, requests)
                attempted = len(requests)
                blocked = bridge(app, "providers:readiness", chat["id"])
                assert blocked["state"] == "unreachable" and "key" in blocked["detail"].lower(), blocked
                assert len(requests) == attempted
                replacement = bridge(app, "providers:credential-replace", {"id": chat["id"], "apiKey": ROTATED})
                assert replacement["credentialConfigured"] is True and "apiKey" not in replacement
                assert bridge(app, "providers:test", chat["id"])["ok"]
                assert requests[-1][1] == f"Bearer {ROTATED}"
                assert ROTATED not in Path(bridge(app, "providers:storeInfo")["path"]).read_text(encoding="utf-8")
    print("HTTPS trust, session credentials, Chat and Responses including custom OpenCode Zen models passed.")


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--package", type=Path)
    options = parser.parse_args()
    main(options.package.resolve(strict=True) if options.package else None)
