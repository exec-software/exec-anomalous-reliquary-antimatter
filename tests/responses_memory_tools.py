#!/usr/bin/env python3
"""Exercise native Responses Memory calls over disposable loopback HTTPS."""

import argparse
from http.server import BaseHTTPRequestHandler
import json
from pathlib import Path
import tempfile
from threading import Event

from elf_package import packaged_server, private_env
from hosted_chat import KEY, MODEL, add_hosted, tls_server
from memory_tools import TOOLS, Turn
from smoke import bridge, serve
from workspace_bridge import create_threads, pick


def call(identifier, operation, **arguments):
    return {
        "type": "function_call", "id": f"fc_{identifier}", "call_id": f"call_{identifier}",
        "name": operation, "status": "completed", "arguments": json.dumps(arguments),
    }


def answer(text, identifier):
    return {
        "type": "message", "id": identifier, "status": "completed", "role": "assistant",
        "content": [{"type": "output_text", "text": text, "annotations": []}],
    }


def response(output, status="completed"):
    return {"object": "response", "status": status, "output": output}


def event(kind, **data):
    return ("data: " + json.dumps({"type": kind, **data}) + "\n\n").encode()


def run(root, package=None):
    received = {}
    prefix_sent = Event()
    release_terminal = Event()
    reasoning = {"type": "reasoning", "id": "rs_opaque", "encrypted_content": "synthetic-opaque", "summary": [
        {"type": "summary_text", "text": "Fixture reasoning"},
    ]}
    remember = call("save", "remember", name="Plan", content="Saved through native Responses.")
    recall = call("read", "recall", name="Plan")
    delete = call("delete", "forget", name="Plan")
    message = answer("Before Memory.", "msg_before")

    class Source(BaseHTTPRequestHandler):
        protocol_version = "HTTP/1.1"

        def log_message(self, *_args):
            pass

        def headers_for(self, size, kind):
            self.send_response(200)
            self.send_header("Content-Type", kind)
            self.send_header("Content-Length", str(size))
            self.end_headers()

        def document(self, data):
            content = json.dumps(data).encode()
            self.headers_for(len(content), "application/json")
            self.wfile.write(content)

        def do_GET(self):
            assert self.path == "/v1/models"
            assert self.headers.get("Authorization") == f"Bearer {KEY}"
            self.document({"data": [{"id": MODEL}]})

        def do_POST(self):
            assert self.path == "/v1/responses"
            assert self.headers.get("Authorization") == f"Bearer {KEY}"
            body = json.loads(self.rfile.read(int(self.headers["Content-Length"])))
            assert body["model"] == MODEL and body["stream"] is True and body["store"] is False
            assert "previous_response_id" not in body
            name = next(item["content"] for item in body["input"] if item.get("role") == "user")
            received.setdefault(name, []).append(body)
            if len(received[name]) > 1 or name == "without-tools":
                self.document(response([answer("Fixture finished.", "msg_finished")]))
                return
            if name == "stream":
                pending = remember | {"status": "in_progress", "arguments": ""}
                prefix = event("response.reasoning_summary_text.delta", delta="Fixture reasoning")
                prefix += event("response.output_text.delta", delta="Before Memory.")
                prefix += event("response.output_item.added", output_index=2, item=pending)
                prefix += event("response.function_call_arguments.delta", output_index=2, item_id=pending["id"], delta='{"name":')
                terminal = event("response.completed", response=response([reasoning, message, remember, recall]))
                self.headers_for(len(prefix) + len(terminal), "text/event-stream")
                self.wfile.write(prefix)
                self.wfile.flush()
                prefix_sent.set()
                assert release_terminal.wait(timeout=5)
                self.wfile.write(terminal)
                return
            if name == "missing-terminal-call":
                prefix = event("response.function_call_arguments.delta", output_index=0, item_id=delete["id"], delta="{}")
                terminal = event("response.completed", response=response([message]))
                self.headers_for(len(prefix) + len(terminal), "text/event-stream")
                self.wfile.write(prefix + terminal)
                return
            if name == "incomplete":
                self.document(response([delete], status="incomplete"))
                return
            if name == "unsupported":
                self.document(response([delete, {"type": "computer_call", "id": "unsupported"}]))
                return
            self.document(response([recall if name == "read-only" else delete]))

    profile = root / "profile"
    env = private_env(root / "runtime") | {"ANTIMATTER_STATE_DIR": str(profile), "ANTIMATTER_CA_FILE": str(root / "root.pem")}
    service = packaged_server(package, root, env) if package else serve(profile, env)
    with tls_server(root, Source) as (endpoint, _), service as port:
        source = add_hosted(port, f"https://localhost:{endpoint}/v1", "openai-responses", "memory-responses")
        workspace = root / "workspace"
        workspace.mkdir()
        create_threads(port, "primary")
        assert pick(port, str(workspace), "primary") == str(workspace)

        def notes():
            return bridge(port, "memory:state", {"threadId": "primary"})["project"]["notes"]

        active = Turn(port, source, "stream")
        try:
            assert prefix_sent.wait(timeout=4)
            active.poll_until(lambda _state: any(item["kind"] == "content" for item in active.events))
            assert not active.activities() and notes() == []
        finally:
            release_terminal.set()
        approval = active.approval("remember")
        assert notes() == []
        assert [(event["round"], event["metrics"]["phase"]) for event in active.inference_metrics] == [
            (1, "started"), (1, "streaming"), (1, "complete"),
        ]
        assert active.invoke("tools:approve", approval["approvalId"], True)
        active.finish()
        assert [(event["round"], event["metrics"]["phase"]) for event in active.inference_metrics[3:]] == [
            (2, "started"), (2, "complete"),
        ]
        assert active.inference_metrics[1]["metrics"]["firstTokenKind"] == "reasoning"
        assert "firstTokenMs" not in active.inference_metrics[-1]["metrics"]
        assert notes()[0]["content"] == "Saved through native Responses."
        initial, continued = received["stream"]
        assert {item["name"] for item in initial["tools"]} == TOOLS
        assert all(item["type"] == "function" and "parameters" in item and "function" not in item for item in initial["tools"])
        assert initial["include"] == ["reasoning.encrypted_content"]
        assert continued["input"][-6:-2] == [reasoning, message, remember, recall]
        assert [item["call_id"] for item in continued["input"][-2:]] == ["call_save", "call_read"]
        assert all(item["type"] == "function_call_output" for item in continued["input"][-2:])
        assert "Saved through native Responses." in continued["input"][-1]["output"]
        assert [item["content"] for item in active.events if item["kind"] == "reasoning"] == ["Fixture reasoning"]
        assert "".join(item["content"] for item in active.events if item["kind"] == "content") == "Before Memory.Fixture finished."

        active = Turn(port, source, "denied")
        approval = active.approval("forget")
        assert active.invoke("tools:approve", approval["approvalId"], False)
        active.finish()
        assert received["denied"][1]["input"][-1]["call_id"] == "call_delete"
        assert "not approved" in received["denied"][1]["input"][-1]["output"]
        assert len(notes()) == 1

        active = Turn(port, source, "read-only", mode="read")
        active.finish()
        assert [item["name"] for item in received["read-only"][0]["tools"]] == ["recall"]
        assert received["read-only"][1]["input"][-1]["call_id"] == "call_read"

        for case in ("incomplete", "missing-terminal-call", "unsupported"):
            active = Turn(port, source, case)
            active.finish("failed")
            assert not active.activities() and len(received[case]) == 1 and len(notes()) == 1
            if case == "missing-terminal-call":
                phases = [item["metrics"] for item in active.inference_metrics]
                assert [metrics["phase"] for metrics in phases] == ["started", "streaming"]
                assert phases[-1]["firstTokenKind"] == "tool"
        Turn(port, source, "without-tools", tools=False).finish()
        assert "tools" not in received["without-tools"][0] and "include" not in received["without-tools"][0]


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--package", type=Path, help="Test a relocated standalone ELF bundle.")
    options = parser.parse_args()
    package = options.package.resolve() if options.package else None
    with tempfile.TemporaryDirectory(prefix="antimatter-responses-memory-") as temporary:
        run(Path(temporary), package)
    print("OpenAI Responses Memory approvals, stateless native replay, and completed-call checks passed")
