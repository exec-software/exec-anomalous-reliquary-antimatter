#!/usr/bin/env python3
"""Exercise packaged Chat's per-turn overrides over isolated loopback HTTPS."""
from argparse import ArgumentParser
from http.server import BaseHTTPRequestHandler
import json
from pathlib import Path
from tempfile import TemporaryDirectory

from elf_package import bridge, packaged_server, private_env
from hosted_chat import KEY, tls_server
from local_chat import wait_for_update


def verify(package, root):
    requests = []

    class Provider(BaseHTTPRequestHandler):
        def log_message(self, *_args):
            pass

        def do_POST(self):
            requests.append(json.loads(self.rfile.read(int(self.headers["Content-Length"]))))
            if self.path.endswith("/chat/completions"):
                events = [{"choices": [{"delta": {"content": "OK"}, "finish_reason": "stop"}]}]
                if requests[-1].get("stream_options") == {"include_usage": True}:
                    events.append({"choices": [], "usage": {
                        "prompt_tokens": 41, "prompt_tokens_details": {"cached_tokens": 17},
                        "completion_tokens": 13, "completion_tokens_details": {"reasoning_tokens": 4},
                    }})
            elif self.path.endswith("/responses"):
                events = [{"type": "response.output_text.delta", "delta": "OK"},
                          {"type": "response.completed", "response": {"status": "completed", "output": []}}]
            else:
                assert self.path.endswith("/messages")
                events = [{"type": "message_start", "message": {"type": "message", "role": "assistant", "content": []}},
                          {"type": "content_block_start", "index": 0, "content_block": {"type": "text", "text": ""}},
                          {"type": "content_block_delta", "index": 0, "delta": {"type": "text_delta", "text": "OK"}},
                          {"type": "content_block_stop", "index": 0},
                          {"type": "message_delta", "delta": {"stop_reason": "end_turn"}}, {"type": "message_stop"}]
            data = b"".join(b"data: " + json.dumps(event).encode() + b"\n\n" for event in events)
            self.send_response(200)
            self.send_header("Content-Type", "text/event-stream")
            self.send_header("Content-Length", str(len(data)))
            self.end_headers()
            self.wfile.write(data)

    with tls_server(root, Provider) as (endpoint, _):
        env = private_env(root) | {"ANTIMATTER_STATE_DIR": str(root / "profile"), "ANTIMATTER_CA_FILE": str(root / "root.pem")}
        with packaged_server(package, root, env) as port:
            for kind, protocol, model, limit, field, raised, normal in [
                ("openai-compatible", "openai-chat", "gpt-5.4", "max_completion_tokens", "reasoning_effort", "xhigh", "low"),
                ("openai", "openai-chat", "gpt-6.3-astra", "max_completion_tokens", "reasoning_effort", "xhigh", "low"),
                ("openai", "openai-chat", "gpt-4o", "max_tokens", None, None, None),
                ("openai", "openai-responses", "gpt-6.3-astra", "max_output_tokens", "reasoning", {"effort": "max"}, {"effort": "low"}),
                ("anthropic", "anthropic-messages", "claude-opus-4-8", "max_tokens", "output_config", {"effort": "max"}, {"effort": "low"}),
            ]:
                source_id = f"provider-{len(requests)}"
                source = bridge(port, "providers:add", {
                    "id": source_id, "name": source_id, "kind": kind, "protocol": protocol, "apiKey": KEY,
                    "baseUrl": f"https://localhost:{endpoint}/{source_id}/v1", "supportsStreaming": True,
                    "models": [{"id": model, "name": model}],
                })
                profile = bridge(port, "model-workloads:setDefaultSettings", source["id"], model,
                                 {"maxOutputTokens": 2048, "thinkingLevel": "low"})
                for choice, expected in (("ultra", raised), (None, normal)):
                    request = {"requestId": f"turn-{len(requests)}", "threadId": f"chat-{len(requests)}",
                               "providerId": source["id"], "model": model, "useTools": False,
                               "messages": [{"role": "user", "id": "prompt", "content": "Hi"}]}
                    if choice:
                        request["thinkingLevel"] = choice
                    receipt = bridge(port, "chat:stream", request)
                    result = wait_for_update(port, receipt, 0, lambda state: state["phase"] != "running")
                    assert result["phase"] == "complete", result
                    body = requests[-1]
                    assert "thinkingLevel" not in body and "cache_prompt" not in body and "return_progress" not in body
                    if field:
                        assert body[field] == expected, body
                    else:
                        assert "reasoning_effort" not in body, body
                    assert {k: body[k] for k in ("max_output_tokens", "max_tokens", "max_completion_tokens")
                            if k in body} == {limit: 2048}, body
                    if kind == "openai" and protocol == "openai-chat":
                        assert body["stream_options"] == {"include_usage": True}
                        metrics = result["inferenceMetrics"][-1]["metrics"]
                        assert [metrics.get(key) for key in ("promptTokens", "cachedPromptTokens", "completionTokens",
                                                             "reasoningTokens")] == [41, 17, 13, 4], metrics
                    else:
                        assert "stream_options" not in body
                assert bridge(port, "model-workloads:resolve", source["id"], model) == profile
        assert len(requests) == 10


if __name__ == "__main__":
    parser = ArgumentParser(description=__doc__)
    parser.add_argument("--package", type=Path, required=True)
    with TemporaryDirectory(prefix="antimatter-thinking-hosted-") as temp:
        verify(parser.parse_args().package.resolve(strict=True), Path(temp))
    print("PASS packaged Chat, Responses and Messages thinking overrides and unchanged profiles")
