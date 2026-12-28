"""Check paginated model discovery and native Messages streaming over verified HTTPS."""

from http.server import BaseHTTPRequestHandler
import json
from pathlib import Path
import tempfile
from urllib.parse import parse_qs, urlsplit

from assistant_setup import DEFAULT_IDENTITY
from hosted_chat import tls_server
from local_chat import wait_for_update
from smoke import bridge, serve

KEY = "fixture-anthropic-key"
FIRST = "claude-fixture-one"
SECOND = "claude-fixture-two"
CURSOR = "opaque/+&=cursor"


def main():
    paths = []

    class Anthropic(BaseHTTPRequestHandler):
        protocol_version = "HTTP/1.1"

        def log_message(self, _format, *_arguments):
            pass

        def headers_arrived(self):
            assert self.headers.get("x-api-key") == KEY
            assert self.headers.get("anthropic-version") == "2023-06-01"
            assert self.headers.get("Authorization") is None
            paths.append(self.path)

        def body(self, payload, kind="application/json"):
            self.send_response(200)
            self.send_header("Content-Type", kind)
            self.send_header("Content-Length", str(len(payload)))
            self.end_headers()
            self.wfile.write(payload)

        def document(self, data):
            self.body(json.dumps(data).encode())

        def do_GET(self):
            self.headers_arrived()
            url = urlsplit(self.path)
            if url.path == "/cycle/models":
                self.document({"data": [], "has_more": True, "last_id": CURSOR})
                return
            assert url.path == "/v1/models"
            if not url.query:
                self.document({
                    "data": [{"id": FIRST, "display_name": "Fixture first"}],
                    "has_more": True,
                    "last_id": CURSOR,
                })
                return
            assert parse_qs(url.query) == {"after_id": [CURSOR]}, url.query
            self.document({"data": [{"id": SECOND, "display_name": "Fixture second"}], "has_more": False})

        def do_POST(self):
            self.headers_arrived()
            assert self.path == "/v1/messages"
            payload = json.loads(self.rfile.read(int(self.headers["Content-Length"])))
            assert payload["stream"] is True and payload["max_tokens"] == 32
            assert payload["model"] == SECOND and "tools" not in payload
            assert payload["system"] == DEFAULT_IDENTITY + "\n\nSystem guidance"
            assert all(message["role"] in ("user", "assistant") for message in payload["messages"])
            prompt = payload["messages"][-1]["content"][0]["text"]
            if prompt == "JSON":
                self.document({
                    "type": "message",
                    "role": "assistant",
                    "stop_reason": "end_turn",
                    "content": [{"type": "text", "text": "Whole answer"}],
                })
                return
            events = [
                {"type": "message_start", "message": {"type": "message", "role": "assistant", "content": []}},
                {"type": "content_block_start", "index": 0, "content_block": {"type": "thinking", "thinking": ""}},
                {"type": "content_block_delta", "index": 0, "delta": {"type": "thinking_delta", "thinking": "Separate thought"}},
                {"type": "content_block_delta", "index": 0, "delta": {"type": "signature_delta", "signature": "opaque"}},
                {"type": "content_block_stop", "index": 0},
                {"type": "ping"},
                {"type": "content_block_start", "index": 1, "content_block": {"type": "text", "text": ""}},
                {"type": "content_block_delta", "index": 1, "delta": {"type": "text_delta", "text": "Hello from Claude"}},
                {"type": "content_block_stop", "index": 1},
            ]
            if prompt == "Tool":
                events.append({"type": "content_block_start", "index": 2, "content_block": {"type": "tool_use", "name": "unavailable"}})
            elif prompt == "Stream":
                events.extend([
                    {"type": "message_delta", "delta": {"stop_reason": "end_turn"}},
                    {"type": "message_stop"},
                ])
            self.body(b"".join(
                f"event: {event['type']}\n".encode() + b"data: " + json.dumps(event).encode() + b"\n\n"
                for event in events
            ), "text/event-stream")

    with tempfile.TemporaryDirectory(prefix="antimatter-anthropic-") as folder:
        root = Path(folder)
        with tls_server(root, Anthropic) as (endpoint, _), serve(
            root / "profile", {"ANTIMATTER_CA_FILE": str(root / "root.pem")}
        ) as port:
            api = f"https://localhost:{endpoint}"
            probe = {"baseUrl": api + "/v1", "protocol": "anthropic-messages", "apiKey": KEY}
            bridge(port, "providers:probe", {**probe, "apiKey": ""}, status=422)
            cycle = bridge(port, "providers:probe", {**probe, "baseUrl": api + "/cycle"})
            assert not cycle["ok"] and "cursor" in cycle["error"], cycle
            models = bridge(port, "providers:probe", probe)
            assert models["ok"] and [(item["id"], item["name"]) for item in models["models"]] == [
                (FIRST, "Fixture first"), (SECOND, "Fixture second"),
            ], models
            source = bridge(port, "providers:add", {
                **probe, "id": "anthropic-fixture", "name": "Anthropic", "kind": "anthropic",
                "supportsStreaming": True, "models": models["models"],
            })
            assert source["credentialConfigured"] and "apiKey" not in source
            assert bridge(port, "providers:refresh", source["id"])["ok"]
            bridge(port, "model:set", source["id"], SECOND)
            for prompt, expected in (("Stream", "complete"), ("JSON", "complete"), ("Tool", "failed"), ("Truncated", "failed")):
                turn = bridge(port, "chat:stream", {
                    "requestId": prompt,
                    "providerId": source["id"],
                    "model": SECOND,
                    "messages": [
                        {"id": "system", "role": "system", "content": "System guidance"},
                        {"id": "prompt", "role": "user", "content": prompt},
                    ],
                    "maxTokens": 32,
                })
                terminal = wait_for_update(port, turn, 0, lambda update: update["phase"] != "running")
                assert terminal["phase"] == expected, terminal
                if prompt == "Stream":
                    assert terminal["events"] == [
                        {"kind": "reasoning", "content": "Separate thought"},
                        {"kind": "content", "content": "Hello from Claude"},
                    ], terminal
                if prompt == "JSON":
                    assert terminal["events"] == [{"kind": "content", "content": "Whole answer"}]
            assert paths.count("/v1/messages") == 4
    print("Anthropic catalog pagination, native streaming, separate reasoning and failure paths passed.")


if __name__ == "__main__":
    main()
