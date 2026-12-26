#!/usr/bin/env python3
"""Keep a human correction in the provider request as real tool rounds fill its window."""

from argparse import ArgumentParser
from http.server import BaseHTTPRequestHandler
import json
from pathlib import Path
from tempfile import TemporaryDirectory
from threading import Event

from agent_tasks import application
from anthropic_memory_tools import usage
from chat_partial_recovery import prepare
from desktop_window_actions import until
from elf_package import bridge
from hosted_chat import tls_server
from image_preview import choose
from local_chat import MODEL, wait_for_update
from memory_tools import call
from movie_media import private_dir
from movie_workbench import OWNER
from responses_memory_tools import answer, call as responses_call, response
from workspace_bridge import create_threads

ORIGINAL = "Work on the fixture and test live."
EARLIER = 'Use the "offline" workspace only.\nKeep the project local.'
CURRENT = "Hold live testing and inspect the saved text instead."
RUNTIME = "Peer report must never become a human instruction."
PROTOCOLS = {
    "/chat/v1/chat/completions": ("openai-compatible", "openai-chat"),
    "/responses/v1/responses": ("openai", "openai-responses"),
    "/messages/v1/messages": ("anthropic", "anthropic-messages"),
}


def exchange(protocol, index):
    if index == 0:
        return result(protocol, "Ready for the correction.")
    if index == 10:
        return result(protocol, "Inspected the saved text.")
    identifier = f"read-{index}"
    path = f"example-{index}.txt"
    if protocol == "openai-responses":
        return response([{"type": "reasoning", "id": f"reasoning-{index}", "summary": []},
                         responses_call(identifier, "read_file", path=path)])
    if protocol == "anthropic-messages":
        return {"type": "message", "content": [usage(identifier, "read_file", path=path)], "stop_reason": "tool_use"}
    return {"choices": [{"message": {"tool_calls": [call(identifier, "read_file", path=path)]}, "finish_reason": "tool_calls"}]}


def result(protocol, text):
    if protocol == "openai-responses":
        return response([answer(text, "completed")])
    if protocol == "anthropic-messages":
        return {"type": "message", "content": [{"type": "text", "text": text}], "stop_reason": "end_turn"}
    return {"choices": [{"message": {"content": text}, "finish_reason": "stop"}]}


def verify_round(protocol, request):
    rows = request.get("messages", request.get("input"))
    raw = json.dumps(rows, ensure_ascii=False)
    assert raw.count(CURRENT) == 1 and ORIGINAL in raw
    assert "userOrigin" not in raw and "prefixSha" not in raw
    if protocol == "openai-chat":
        calls = [call["id"] for row in rows for call in row.get("tool_calls", [])]
        results = [row["tool_call_id"] for row in rows if row["role"] == "tool"]
    elif protocol == "openai-responses":
        calls = [row["call_id"] for row in rows if row.get("type") == "function_call"]
        results = [row["call_id"] for row in rows if row.get("type") == "function_call_output"]
        assert len([row for row in rows if row.get("type") == "reasoning"]) == len(calls)
    else:
        assert all(left["role"] != right["role"] for left, right in zip(rows, rows[1:]))
        blocks = [block for row in rows for block in row["content"]]
        calls = [block["id"] for block in blocks if block["type"] == "tool_use"]
        results = [block["tool_use_id"] for block in blocks if block["type"] == "tool_result"]
    assert calls == results and calls and raw.index(CURRENT) < raw.index(calls[-1]), (protocol, calls, results)
    assert "Human instructions from the compacted conversation" in raw
    opening = next(row for row in rows if row.get("role") == "user")["content"]
    digest = opening if isinstance(opening, str) else "\n".join(block["text"] for block in opening)
    quotes = [json.loads(line[2:]) for line in digest.splitlines() if line.startswith("- ")]
    assert quotes == [EARLIER] and RUNTIME not in digest, (protocol, quotes)
    assert "private file data" not in digest and "example-" not in digest


def verify(bundle, room):
    workspace = private_dir(room / "workspace")
    for index in range(1, 10):
        (workspace / f"example-{index}.txt").write_text(f"private file data {index} " * 425)
    calls = {protocol: [] for _, protocol in PROTOCOLS.values()}
    release = Event()
    passive = {}

    class Source(BaseHTTPRequestHandler):
        def log_message(self, *_):
            pass

        def do_POST(self):
            _, protocol = PROTOCOLS[self.path]
            request = json.loads(self.rfile.read(int(self.headers["Content-Length"])))
            if request.get("tools"):
                pending = calls[protocol]
                index = len(pending)
                pending.append(request)
                if index == 0:
                    assert release.wait(20)
                document = exchange(protocol, index)
            else:
                passive[protocol] = request
                document = result(protocol, "Old correction retained.")
            body = json.dumps(document).encode()
            self.send_response(200)
            self.send_header("Content-Type", "application/json")
            self.send_header("Content-Length", str(len(body)))
            self.end_headers()
            self.wfile.write(body)

    with (tls_server(room, Source) as (endpoint, _),
          application(bundle, room / "app", private_dir(room / "profile"),
                      extra_env={"ANTIMATTER_CA_FILE": str(room / "root.pem")}) as (port, _)):
        create_threads(port, "primary")
        choose(port, room / "app/exchange", "primary", workspace)
        assert bridge(port, "chat:renderer-ready", OWNER, "page")
        for route, (kind, protocol) in PROTOCOLS.items():
            release.clear()
            source = bridge(port, "providers:add", {
                "id": protocol, "name": protocol, "kind": kind, "protocol": protocol,
                "baseUrl": f"https://localhost:{endpoint}/{route.split('/')[1]}/v1", "apiKey": "private-synthetic-key",
                "models": [{"id": MODEL, "name": MODEL, "contextWindow": 16384}],
            })
            bridge(port, "model-workloads:setDefaultSettings", protocol, MODEL, {
                "contextTokens": 16384, "maxOutputTokens": 128, "compaction": "drop",
            })
            # Both legacy runtime identifiers and explicit provenance follow the last human
            # direction. A long tool-free exchange between them pushes that row out of the tail.
            rows = [
                {"id": "task", "role": "user", "content": ORIGINAL},
                {"id": "reply", "role": "assistant", "content": "Starting."},
                {"id": "report_user", "role": "user", "userOrigin": "human", "content": CURRENT},
                {"id": "bulk", "role": "assistant", "content": "irrelevant bulk " * 4400},
                {"id": "auto_continue_1", "role": "user", "content": "Automatic continuation."},
                {"id": "reply2", "role": "assistant", "content": "Received."},
                {"id": "peer", "role": "user", "userOrigin": "runtime", "content": RUNTIME},
                {"id": "last", "role": "assistant", "content": "Latest result."},
            ]
            token = bridge(port, "chat:stream", {"providerId": protocol, "model": MODEL, "threadId": "primary",
                           "requestId": "runtime-" + protocol, "messages": rows, "useTools": False, "maxTokens": 128})
            frame = wait_for_update(port, token, 0, lambda update: update["phase"] != "running")
            assert frame["phase"] == "complete", frame
            raw = json.dumps(passive[protocol])
            assert raw.count(CURRENT) == 1 and "Latest result." in raw and "irrelevant bulk" not in raw
            assert "userOrigin" not in raw and raw.index(CURRENT) < raw.index(RUNTIME)

            payload = prepare(port, source, EARLIER, protocol)
            earlier = [{"id": "task", "role": "user", "content": ORIGINAL},
                       {"id": "answer", "role": "assistant", "content": "Understood."},
                       {"id": "background_peer", "role": "user", "content": RUNTIME},
                       {"id": "progress", "role": "assistant", "content": "Reading."}]
            token = bridge(port, "chat:stream", payload | {"messages": earlier + payload["messages"],
                "useTools": True, "accessMode": "read"}, OWNER, "page")
            pending = calls[protocol]
            try:
                until(lambda: pending, "initial provider request")
                assert bridge(port, "chat:steer", token["id"], token["receipt"], CURRENT, False)
            finally:
                release.set()
            reports = []
            cursor = 0

            def completed():
                nonlocal cursor
                frame = bridge(port, "chat:drain", token["id"], token["receipt"], cursor)
                assert frame["phase"] in {"running", "complete"}, frame
                cursor = frame["cursor"]
                reports.extend(frame.get("contextReports", []))
                return frame["phase"] == "complete"

            until(completed, "long steered tool turn", timeout=75)
            assert len(pending) == len(reports) == 11, (protocol, len(pending), reports)
            assert all(report["compacted"] and not report["overflowTokens"] for report in reports[-3:]), reports
            for request in pending[-3:]:
                verify_round(protocol, request)


if __name__ == "__main__":
    parser = ArgumentParser(description=__doc__)
    parser.add_argument("--package", type=Path, required=True)
    with TemporaryDirectory(prefix="antimatter-steering-compaction-") as temp:
        verify(parser.parse_args().package.resolve(strict=True), Path(temp))
    print("All three provider protocols retained the latest correction, bounded quotes and complete native tool groups.")
