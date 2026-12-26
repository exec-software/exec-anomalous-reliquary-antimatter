#!/usr/bin/env python3
"""Exercise Anthropic's native tool blocks over disposable loopback HTTPS."""

import argparse
from http.server import BaseHTTPRequestHandler
import json
from pathlib import Path
import tempfile

from elf_package import packaged_server, private_env
from hosted_chat import tls_server
from memory_tools import TOOLS, Turn
from smoke import bridge, serve
from workspace_bridge import create_threads, pick

KEY = "fixture-messages-memory"
MODEL = "claude-memory-fixture"


def block(kind, index, **values):
    return {"type": kind, "index": index, **values}


def usage(identifier, tool, **parameters):
    return {"type": "tool_use", "id": identifier, "name": tool, "input": parameters}


def run(root, package=None):
    requests = {}

    class Source(BaseHTTPRequestHandler):
        protocol_version = "HTTP/1.1"

        def log_message(self, *_args):
            pass

        def body(self, content, kind="application/json"):
            self.send_response(200)
            self.send_header("Content-Type", kind)
            self.send_header("Content-Length", str(len(content)))
            self.end_headers()
            self.wfile.write(content)

        def document(self, contents):
            self.body(json.dumps(contents).encode())

        def events(self, contents):
            self.body(b"".join(
                f"event: {item['type']}\n".encode() + b"data: " + json.dumps(item).encode() + b"\n\n"
                for item in contents
            ), "text/event-stream")

        def do_GET(self):
            assert self.path == "/v1/models"
            assert self.headers.get("x-api-key") == KEY
            self.document({"data": [{"id": MODEL, "display_name": "Anthropic fixture"}], "has_more": False})

        def do_POST(self):
            assert self.path == "/v1/messages"
            assert self.headers.get("x-api-key") == KEY and self.headers.get("anthropic-version") == "2023-06-01"
            body = json.loads(self.rfile.read(int(self.headers["Content-Length"])))
            assert body["model"] == MODEL and body["stream"] is True
            name = body["messages"][0]["content"][0]["text"]
            requests.setdefault(name, []).append(body)
            if len(requests[name]) > 1 or name == "without-tools":
                self.document({"type": "message", "content": [{"type": "text", "text": "Fixture finished."}], "stop_reason": "end_turn"})
                return
            if name in {"json", "truncated", "downgrade"}:
                self.document({
                    "type": "message",
                    "content": [usage("toolu_delete", "forget", name="Plan")],
                    "stop_reason": "max_tokens" if name == "truncated" else "tool_use",
                })
                return
            args = json.dumps({"name": "Plan", "content": "Private Messages scope fixture."})
            call_start = block("content_block_start", 4, content_block=usage("toolu_save", "remember"))
            events = [
                {"type": "message_start", "message": {"type": "message", "content": []}},
                block("content_block_start", 0, content_block={"type": "thinking", "thinking": ""}),
                block("content_block_delta", 0, delta={"type": "thinking_delta", "thinking": "Fixture thinking"}),
                block("content_block_delta", 0, delta={"type": "signature_delta", "signature": "opaque-fixture"}),
                block("content_block_stop", 0),
                block("content_block_start", 1, content_block={"type": "redacted_thinking", "data": "opaque-redacted"}),
                block("content_block_stop", 1),
                block("content_block_start", 3, content_block={"type": "text", "text": "Before "}),
                block("content_block_delta", 3, delta={"type": "text_delta", "text": "Memory."}),
                block("content_block_stop", 3),
                call_start,
                block("content_block_delta", 4, delta={"type": "input_json_delta", "partial_json": args[:20]}),
                block("content_block_delta", 4, delta={"type": "input_json_delta", "partial_json": args[20:]}),
                block("content_block_stop", 4),
                block("content_block_start", 6, content_block=usage("toolu_read", "recall", name="Plan")),
                block("content_block_stop", 6),
                {"type": "message_delta", "delta": {"stop_reason": "tool_use"}},
                {"type": "message_stop"},
            ]
            if name == "unclosed":
                events = [item for item in events if not (item.get("index") == 4 and item["type"] == "content_block_stop")]
            self.events(events)

    profile = root / "profile"
    env = private_env(root / "runtime") | {"ANTIMATTER_STATE_DIR": str(profile), "ANTIMATTER_CA_FILE": str(root / "root.pem")}
    service = packaged_server(package, root, env) if package else serve(profile, env)
    with tls_server(root, Source) as (endpoint, _), service as port:
        config = {"baseUrl": f"https://localhost:{endpoint}/v1", "protocol": "anthropic-messages", "apiKey": KEY}
        models = bridge(port, "providers:probe", config)
        source = bridge(port, "providers:add", {
            **config, "id": "memory-messages", "name": "Messages fixture", "kind": "anthropic",
            "supportsStreaming": True, "models": models["models"],
        })
        work = root / "workspace"
        work.mkdir()
        create_threads(port, "primary")
        assert pick(port, str(work), "primary") == str(work)

        def notes():
            return bridge(port, "memory:state", {"threadId": "primary"})["project"]["notes"]

        active = Turn(port, source, "stream")
        approval = active.approval("remember")
        assert notes() == [] and len(requests["stream"]) == 1
        assert [(event["round"], event["metrics"]["phase"]) for event in active.inference_metrics] == [
            (1, "started"), (1, "streaming"), (1, "complete"),
        ]
        definitions = requests["stream"][0]["tools"]
        assert {item["name"] for item in definitions} == TOOLS
        assert all("input_schema" in item and "function" not in item for item in definitions)
        assert "Recall a saved Memory note" in requests["stream"][0]["system"]
        assert active.invoke("tools:approve", approval["approvalId"], True)
        active.finish()
        assert [(event["round"], event["metrics"]["phase"]) for event in active.inference_metrics[3:]] == [
            (2, "started"), (2, "complete"),
        ]
        assert active.inference_metrics[1]["metrics"]["firstTokenKind"] == "reasoning"
        assert "firstTokenMs" not in active.inference_metrics[-1]["metrics"]
        assert notes()[0]["content"] == "Private Messages scope fixture."
        assistant, results = requests["stream"][1]["messages"][-2:]
        assert assistant == {"role": "assistant", "content": [
            {"type": "thinking", "thinking": "Fixture thinking", "signature": "opaque-fixture"},
            {"type": "redacted_thinking", "data": "opaque-redacted"},
            {"type": "text", "text": "Before Memory."},
            usage("toolu_save", "remember", name="Plan", content="Private Messages scope fixture."),
            usage("toolu_read", "recall", name="Plan"),
        ]}
        assert results["role"] == "user"
        assert len(results["content"]) == 2
        assert [item["tool_use_id"] for item in results["content"]] == ["toolu_save", "toolu_read"]
        assert all(item["type"] == "tool_result" and not item["is_error"] for item in results["content"])
        assert "Private Messages scope fixture." in results["content"][1]["content"]
        assert [item["content"] for item in active.events if item["kind"] == "reasoning"] == ["Fixture thinking"]
        assert "".join(item["content"] for item in active.events if item["kind"] == "content") == "Before Memory.Fixture finished."

        for case in ("json", "downgrade"):
            active = Turn(port, source, case)
            approval = active.approval("forget")
            if case == "downgrade":
                assert active.invoke("chat:access", "read")
                assert active.invoke("tools:approve", approval["approvalId"], True) is False
            else:
                assert active.invoke("tools:approve", approval["approvalId"], False)
            active.finish()
            assert requests[case][1]["messages"][-1]["content"][0]["is_error"]
            assert len(notes()) == 1

        for case in ("unclosed", "truncated"):
            Turn(port, source, case).finish("failed")
            assert len(requests[case]) == 1 and len(notes()) == 1
        Turn(port, source, "without-tools", tools=False).finish()
        assert "tools" not in requests["without-tools"][0]


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--package", type=Path, help="Test a relocated standalone ELF bundle.")
    options = parser.parse_args()
    package = options.package.resolve() if options.package else None
    with tempfile.TemporaryDirectory(prefix="antimatter-anthropic-memory-") as temporary:
        run(Path(temporary), package)
    print("Anthropic Messages Memory approvals, ordered native replay, grouped results and text-only mode passed")
