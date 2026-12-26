#!/usr/bin/env python3
"""Keep native hosted tool calls and results attached during rolling context fitting."""

from argparse import ArgumentParser
from http.server import BaseHTTPRequestHandler
import json
from pathlib import Path
from tempfile import TemporaryDirectory

from anthropic_memory_tools import usage
from context_compaction import CURRENT, LONG_NOTE, REPLY, SEED, TOOLS, conversation, turn
from elf_package import bridge, packaged_server, private_env
from hosted_chat import tls_server
from local_chat import MODEL
from memory import save
from responses_memory_tools import answer, call, response
from workspace_bridge import pick


KEY = "private-rolling-context-fixture"
OLDER = "Discardable earlier tool fixture history. "
NOTE_NAME = "Active fixture note"
WINDOW = 2900


def verify(package, root):
    requests = {protocol: [] for protocol in ("openai-responses", "anthropic-messages")}

    class Source(BaseHTTPRequestHandler):
        def log_message(self, *_args):
            pass

        def do_POST(self):
            responses = self.path == "/v1/responses"
            assert responses or self.path == "/v1/messages", self.path
            protocol = "openai-responses" if responses else "anthropic-messages"
            if responses:
                assert self.headers.get("Authorization") == f"Bearer {KEY}"
            else:
                assert self.headers.get("x-api-key") == KEY
            request = json.loads(self.rfile.read(int(self.headers["Content-Length"])))
            assert request["model"] == MODEL and request["stream"] is True
            first = not requests[protocol]
            requests[protocol].append(request)
            if responses:
                item = call("rolling", "recall", name=NOTE_NAME, scope="project") if first else answer("Fixture finished.", "finished")
                result = response([item])
            else:
                item = usage("toolu_rolling", "recall", name=NOTE_NAME, scope="project") if first else {
                    "type": "text", "text": "Fixture finished.",
                }
                result = {"type": "message", "role": "assistant", "content": [item],
                          "stop_reason": "tool_use" if first else "end_turn"}
            data = json.dumps(result).encode()
            self.send_response(200)
            self.send_header("Content-Type", "application/json")
            self.send_header("Content-Length", str(len(data)))
            self.end_headers()
            self.wfile.write(data)

    env = private_env(root / "runtime") | {"ANTIMATTER_CA_FILE": str(root / "root.pem")}
    with tls_server(root, Source) as (endpoint, _), packaged_server(package, root, env) as port:
        rows = conversation(TOOLS, old=OLDER * 52)
        workspace = root / "workspace"
        workspace.mkdir()
        thread = {"id": "hosted-rolling", "title": "Rolling context", "createdAt": 1, "messages": rows}
        bridge(port, "conversations:save", {"version": 1, "threads": [thread], "activeThreadId": thread["id"]})
        assert pick(port, str(workspace), thread["id"]) == str(workspace)
        save(port, {"threadId": thread["id"]}, "project", NOTE_NAME, LONG_NOTE, "Synthetic follow-up evidence")
        stored = bridge(port, "conversations:load")
        for protocol, kind in (("openai-responses", "openai"), ("anthropic-messages", "anthropic")):
            source = bridge(port, "providers:add", {
                "id": protocol, "name": protocol, "kind": kind, "protocol": protocol,
                "baseUrl": f"https://localhost:{endpoint}/v1", "apiKey": KEY,
                "models": [{"id": MODEL, "name": MODEL, "contextWindow": WINDOW}],
            })
            bridge(port, "model-workloads:setDefaultSettings", source["id"], MODEL, {
                "contextTokens": WINDOW, "maxOutputTokens": REPLY, "compaction": "drop",
            })
            reports, events = turn(port, source["id"], protocol, rows, thread["id"], tools=True)
            first, continued = requests[protocol]
            serialized = json.dumps(continued)
            assert len(reports) == 2 and reports[0]["compacted"] == 0, reports
            assert OLDER in json.dumps(first) and OLDER not in serialized, reports
            assert all(text in serialized for text in (SEED, TOOLS, CURRENT, LONG_NOTE)), continued
            assert reports[1]["compacted"] > 0 and reports[1]["overflowTokens"] == 0, reports
            if protocol == "openai-responses":
                invocation, result = continued["input"][-2:]
                assert (invocation["type"], result["type"]) == ("function_call", "function_call_output")
                assert invocation["call_id"] == result["call_id"] == "call_rolling"
            else:
                invocation, result = continued["messages"][-2:]
                assert [invocation["role"], result["role"]] == ["assistant", "user"]
                assert invocation["content"][-1]["id"] == result["content"][0]["tool_use_id"] == "toolu_rolling"
            assert [json.loads(event["content"])["status"] for event in events if event["kind"] == "tool"] == ["running", "done"]
        assert bridge(port, "conversations:load") == stored


if __name__ == "__main__":
    parser = ArgumentParser(description=__doc__)
    parser.add_argument("--package", type=Path, required=True)
    args = parser.parse_args()
    with TemporaryDirectory(prefix="antimatter-hosted-context-") as room:
        verify(args.package.resolve(strict=True), Path(room))
    print("Hosted Responses and Messages fit older context and preserve complete live tool exchanges and saved history.")
