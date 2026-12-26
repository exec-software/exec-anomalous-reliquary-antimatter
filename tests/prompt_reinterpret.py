#!/usr/bin/env python3
"""Exercise tool-free Prompt Studio rewrites with disposable HTTPS sources."""

import argparse
from concurrent.futures import ThreadPoolExecutor
from http.server import BaseHTTPRequestHandler
import json
from pathlib import Path
import tempfile
from threading import Event

from elf_package import packaged_server, private_env
from hosted_chat import tls_server
from smoke import bridge, serve
from workspace_bridge import create_threads

MODEL = "fixture-prompt-model"
REWRITTEN = "## Goal\n\nPreserve {{feature}}.\n\n```text\nAn inner fence\n```"
TOOLS = [
    {"id": "fictional", "type": "function", "function": {"name": "remember", "arguments": "{}"}},
]
PROTOCOLS = {
    "chat": ("openai-chat", "openai-compatible", "chat/completions"),
    "responses": ("openai-responses", "openai", "responses"),
    "messages": ("anthropic-messages", "anthropic", "messages"),
}


def completion(provider, text, calls=False):
    if provider == "chat":
        message = {"content": text, "reasoning_content": "Private reasoning"}
        if calls:
            message["tool_calls"] = TOOLS
        return {"choices": [{"message": message, "finish_reason": "tool_calls" if calls else "stop"}]}
    if provider == "responses":
        output = [{"type": "message", "content": [{"type": "output_text", "text": text}]}]
        if calls:
            output.append({"type": "function_call", "name": "remember", "call_id": "fictional", "arguments": "{}"})
        return {"object": "response", "status": "completed", "output": output}
    content = [{"type": "thinking", "thinking": "Private reasoning"}, {"type": "text", "text": text}]
    if calls:
        content.append({"type": "tool_use", "id": "fictional", "name": "remember", "input": {}})
    return {"type": "message", "content": content, "stop_reason": "tool_use" if calls else "end_turn"}


def check(root, package):
    received = []
    slow_request = Event()
    release_request = Event()

    class Source(BaseHTTPRequestHandler):
        def log_message(self, *_args):
            pass

        def reply(self, status, payload):
            data = json.dumps(payload).encode()
            self.send_response(status)
            self.send_header("Content-Type", "application/json")
            self.send_header("Content-Length", str(len(data)))
            self.end_headers()
            self.wfile.write(data)

        def do_GET(self):
            assert self.path.endswith("/models"), self.path
            self.reply(200, {"data": [{"id": MODEL, "display_name": MODEL}], "has_more": False})

        def do_POST(self):
            provider = self.path.split("/")[1]
            protocol, _, suffix = PROTOCOLS[provider]
            assert self.path == f"/{provider}/v1/{suffix}"
            assert self.headers.get("Accept") == "application/json"
            assert self.headers.get("x-api-key" if provider == "messages" else "Authorization")
            request = json.loads(self.rfile.read(int(self.headers["Content-Length"])))
            received.append((provider, request))
            assert request["model"] == MODEL and request["stream"] is False and request["temperature"] == 0.2
            assert not ({"tools", "tool_choice", "previous_response_id"} & set(request))
            assert request["max_output_tokens" if provider == "responses" else "max_tokens"] == 2048
            assert "stream_options" not in request and "return_progress" not in request
            if protocol == "openai-responses":
                assert request["store"] is False
            if provider == "messages":
                assert "Preserve every {{field}} placeholder" in request["system"]
                prompt = request["messages"][0]["content"][0]["text"]
            else:
                messages = request["input" if provider == "responses" else "messages"]
                assert messages[-2]["role"] == "system"
                assert "Preserve every {{field}} placeholder" in messages[-2]["content"]
                prompt = messages[-1]["content"]
            assert prompt == prompt.strip()
            if prompt == "hold the editor":
                slow_request.set()
                assert release_request.wait(timeout=6)
            if prompt == "provider rejected":
                self.reply(503, {"error": {"message": "fixture private example"}})
            elif prompt == "unsolicited tool":
                self.reply(200, completion(provider, "", calls=True))
            else:
                fenced = "\ufeff```markdown\r\n" + REWRITTEN + "\r\n```"
                self.reply(200, completion(provider, "  " if prompt == "empty answer" else fenced))

    profile = root / "profile"
    env = private_env(root / "runtime") | {"ANTIMATTER_STATE_DIR": str(profile), "ANTIMATTER_CA_FILE": str(root / "root.pem")}
    service = packaged_server(package, root, env) if package else serve(profile, env)

    with tls_server(root, Source) as (port, _), service as app:
        create_threads(app, "primary")
        original = bridge(app, "conversations:load")
        original_library = bridge(app, "prompt-library:get")
        original_memory = bridge(app, "memory:state", {})
        for provider, (protocol, kind, _) in PROTOCOLS.items():
            configuration = {
                "apiKey": "fixture-private-prompt-key",
                "baseUrl": f"https://localhost:{port}/{provider}/v1",
                "protocol": protocol,
            }
            models = bridge(app, "providers:probe", configuration)["models"]
            bridge(app, "providers:add", {
                **configuration, "id": provider, "name": provider, "kind": kind, "models": models,
            })

        def rewrite(text, provider="chat", *, status=200):
            return bridge(app, "prompt-library:reinterpret", {"providerId": provider, "modelId": MODEL, "text": text}, status=status)

        for provider in PROTOCOLS:
            result = rewrite("  Organize {{feature}}.  ", provider)
            assert result == {"text": REWRITTEN}, (provider, result)
            rewrite("unsolicited tool", provider, status=422)
            rewrite("empty answer", provider, status=422)
        rewrite("provider rejected", status=422)

        prior = len(received)
        rewrite("", status=422)
        rewrite("λ" * 32769, status=422)
        rewrite("valid prompt", "missing-provider", status=422)
        bridge(app, "prompt-library:reinterpret", [], status=422)
        bridge(app, "prompt-library:reinterpret", status=400)
        assert len(received) == prior

        with ThreadPoolExecutor(max_workers=1) as workers:
            pending = workers.submit(rewrite, "hold the editor")
            try:
                assert slow_request.wait(timeout=4)
                assert isinstance(bridge(app, "setup:get")["showOnStartup"], bool)
            finally:
                release_request.set()
            assert pending.result(timeout=6) == {"text": REWRITTEN}
        assert bridge(app, "conversations:load") == original
        assert bridge(app, "prompt-library:get") == original_library
        assert bridge(app, "memory:state", {}) == original_memory

    print("Prompt Studio rewrites passed on all three protocols without tools, notes, saved prompts or chat turns.")


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--package", type=Path, help="Test a relocated standalone ELF bundle")
    options = parser.parse_args()
    package = options.package.resolve() if options.package else None
    with tempfile.TemporaryDirectory(prefix="antimatter-prompt-reinterpret-") as temporary:
        check(Path(temporary), package)
