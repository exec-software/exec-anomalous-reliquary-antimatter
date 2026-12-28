#!/usr/bin/env python3
"""Verify opt-in request compaction against disposable Chat and Memory fixtures."""

import argparse
from http.server import BaseHTTPRequestHandler
import json
from pathlib import Path
import tempfile
import time

from assistant_setup import DEFAULT_IDENTITY
from elf_package import packaged_server, private_env
from hosted_chat import KEY, tls_server
from local_chat import MODEL
from memory import save
from memory_tools import call, provider
from smoke import bridge, serve
from workspace_bridge import pick

# Keep room for the default assistant alongside both mandatory Memory exchanges.
WINDOW = 2240
REPLY = 96
SETTINGS = {"contextTokens": WINDOW, "maxOutputTokens": REPLY}
PLAIN = "plain"
MEMORY = "memory"
SYSTEM = "Retain these system instructions 🧭."
SEED = "The user's initial request sets the fixture goal."
CURRENT = "Keep this latest assistant text in the same user turn."
SHORT = "Small transcript."
DEFAULT = "Use the default profile."
DROP = "Use the opted-in profile."
TIGHT = "A mandatory turn can still exceed its window."
TOOLS = "Read both fixture Memory notes."
LARGE = "Earlier fixture history " * 405
LONG_NOTE = ("Follow-up evidence in the fixture. " * 103).strip()
SMALL_NOTE = "A second independent Memory result."


def conversation(prompt, *, old=LARGE, latest=CURRENT):
    entries = [
        ("system", SYSTEM),
        ("user", SEED),
        ("assistant", old + "Initial answer."),
        ("user", "This prior turn should go away when needed."),
        ("assistant", old + "Earlier answer."),
        ("user", prompt),
        ("assistant", latest),
    ]
    return [{"id": f"entry-{offset}", "role": role, "content": content}
            for offset, (role, content) in enumerate(entries)]


def wire_messages(messages):
    wire = [{"role": row["role"], "content": row["content"]} for row in messages]
    if wire and wire[0]["role"] == "system":
        wire[0]["content"] = DEFAULT_IDENTITY + "\n\n" + wire[0]["content"]
    return wire


def text_tokens(value):
    if value is None:
        return 0
    if not isinstance(value, str):
        value = json.dumps(value, ensure_ascii=False, separators=(",", ":"))
    units = len(value.encode("utf-16-le")) // 2
    return (units * 5 + 15) // 16


def check_report(report, body, run, compacted, *, origin):
    estimate = sum(4 + sum(text_tokens(row.get(field)) for field in ("content", "tool_calls", "reasoning_content"))
                   for row in body["messages"])
    tools = 4 + text_tokens(body["tools"]) if body.get("tools") else 0
    budget = max(0, WINDOW - REPLY - tools) * 9 // 10
    expected = {
        "runId": run, "modelId": MODEL, "contextTokens": WINDOW, "contextSource": origin,
        "maxOutputTokens": REPLY, "budgetTokens": budget, "estimatedTokens": estimate,
        "overflowTokens": max(0, estimate - budget), "compacted": compacted, "summarized": False,
    }
    assert {key: report.get(key) for key in expected} == expected, (report, expected)


def turn(port, source, run, rows, thread=PLAIN, *, tools=False):
    token = bridge(port, "chat:stream", {
        "providerId": source, "model": MODEL, "messages": rows, "requestId": run,
        "threadId": thread, "maxTokens": REPLY, "accessMode": "read", "useTools": tools,
    })
    reports, events, cursor = [], [], 0
    end = time.monotonic() + 12
    while time.monotonic() < end:
        update = bridge(port, "chat:drain", token["id"], token["receipt"], cursor)
        cursor = update["cursor"]
        reports.extend(update.get("contextReports", []))
        events.extend(update["events"])
        if update["phase"] != "running":
            assert update["phase"] == "complete", update
            return reports, events
        time.sleep(0.03)
    raise AssertionError(f"Timed out on {run}")


def check(root, package):
    profile = root / "profile"
    workspace = root / "confirmed workspace"
    workspace.mkdir()
    trust = root / "root.pem"
    env = private_env(root / "runtime") | {"ANTIMATTER_STATE_DIR": str(profile), "ANTIMATTER_CA_FILE": str(trust)}
    hosted_requests = []
    short = conversation(SHORT, old="Short earlier reply. ")
    oversized = conversation(DROP)
    baseline = conversation(DEFAULT)
    mandatory = conversation(TIGHT, latest=LARGE + CURRENT)
    memory = conversation(TOOLS, old="Prior details shape the fixture. " * 42)
    recall_calls = [
        call("first-proof", "recall", name="Large fixture note", scope="project"),
        call("second-proof", "recall", name="Small fixture note", scope="project"),
    ]

    class PrivateTLS(BaseHTTPRequestHandler):
        def log_message(self, *_args):
            pass

        def do_POST(self):
            assert self.path == "/v1/chat/completions" and self.headers.get("Authorization") == f"Bearer {KEY}"
            host_request = json.loads(self.rfile.read(int(self.headers["Content-Length"])))
            hosted_requests.append(host_request)
            body = b'{"choices":[{"message":{"content":"TLS fixture reply."},"finish_reason":"stop"}]}'
            self.send_response(200)
            self.send_header("Content-Type", "application/json")
            self.send_header("Content-Length", str(len(body)))
            self.end_headers()
            self.wfile.write(body)

    plans = {SHORT: [], DEFAULT: [], DROP: [], TIGHT: [], TOOLS: [[recall_calls[0]], [recall_calls[1]]]}
    service = packaged_server(package, root, env) if package else serve(profile, env, ready_timeout=30)
    with provider(plans) as (url, requests), tls_server(root, PrivateTLS) as (tls_port, _), service as port:
        model = {"id": MODEL, "name": "Synthetic context model", "contextWindow": WINDOW}
        for source, address, api_key in (
            ("local", url, ""), ("alias", url, ""), ("private-tls", f"https://localhost:{tls_port}/v1", KEY),
        ):
            bridge(port, "providers:add", {"id": source, "name": source, "kind": "openai-compatible",
                                           "baseUrl": address, "apiKey": api_key, "models": [model], "protocol": "openai-chat"})
        bridge(port, "conversations:save", {
            "version": 1, "threads": [
                {"id": PLAIN, "title": "Preserved transcript", "createdAt": 1, "messages": oversized},
                {"id": MEMORY, "title": "Preserved Memory transcript", "createdAt": 1, "messages": memory, "accessMode": "read"},
            ], "activeThreadId": PLAIN,
        })
        assert pick(port, str(workspace), MEMORY) == str(workspace)
        save(port, {"threadId": MEMORY}, "project", "Large fixture note", LONG_NOTE, "First synthetic note")
        save(port, {"threadId": MEMORY}, "project", "Small fixture note", SMALL_NOTE, "Second synthetic note")
        snapshot = bridge(port, "conversations:load")
        saved_bytes = (profile / "conversations.json").read_bytes()

        bridge(port, "memory:settings", {"enabled": False})
        bridge(port, "model-workloads:setDefaultSettings", "local", MODEL, SETTINGS)
        view = bridge(port, "model-workloads:create", "local", MODEL, {
            "name": "Drop older turns", "settings": {**SETTINGS, "compaction": "drop"},
        })
        selected = next(item["id"] for item in view["workloads"] if item["id"] != view["defaultId"])

        # A stored but inactive opt-in profile must not change the default model request.
        reports, _ = turn(port, "local", "default-context", baseline)
        assert len(reports) == 1
        assert requests[DEFAULT] == [{"model": MODEL, "stream": True, "max_tokens": REPLY,
                                     "messages": wire_messages(baseline)}]
        check_report(reports[0], requests[DEFAULT][0], "default-context", 0, origin="override")
        assert reports[0]["overflowTokens"] > 0

        bridge(port, "model-workloads:activate", "local", MODEL, selected)
        reports, _ = turn(port, "local", "small-context", short)
        assert len(reports) == 1
        assert requests[SHORT] == [{"model": MODEL, "stream": True, "max_tokens": REPLY,
                                   "messages": wire_messages(short)}]
        check_report(reports[0], requests[SHORT][0], "small-context", 0, origin="override")
        assert reports[0]["overflowTokens"] == 0

        reports, _ = turn(port, "local", "dropped-context", oversized)
        wanted = wire_messages(oversized[:2] + oversized[-2:])
        assert len(reports) == 1 and len(requests[DROP]) == 1
        assert requests[DROP][0] == {"model": MODEL, "stream": True, "max_tokens": REPLY, "messages": wanted}, (
            [row["role"] for row in requests[DROP][0]["messages"]], reports,
        )
        check_report(reports[0], requests[DROP][0], "dropped-context", len(oversized) - len(wanted), origin="override")
        assert reports[0]["overflowTokens"] == 0

        reports, _ = turn(port, "local", "mandatory-context", mandatory)
        wanted = wire_messages(mandatory[:2] + mandatory[-2:])
        assert len(reports) == 1 and requests[TIGHT][0]["messages"] == wanted
        check_report(reports[0], requests[TIGHT][0], "mandatory-context", len(mandatory) - len(wanted), origin="override")
        assert reports[0]["overflowTokens"] > 0

        reports, _ = turn(port, "alias", "alias-context", oversized)
        assert requests[DROP][-1]["messages"] == wire_messages(oversized)
        assert len(reports) == 1
        check_report(reports[0], requests[DROP][-1], "alias-context", 0, origin="server")

        reports, _ = turn(port, "private-tls", "tls-context", oversized)
        assert hosted_requests == [{"model": MODEL, "stream": True, "max_tokens": REPLY,
                                    "messages": wire_messages(oversized)}]
        assert len(reports) == 1
        check_report(reports[0], hosted_requests[0], "tls-context", 0, origin="server")
        assert reports[0]["overflowTokens"] > 0

        bridge(port, "memory:settings", {"enabled": True})
        reports, events = turn(port, "local", "memory-context", memory, MEMORY, tools=True)
        rounds = requests[TOOLS]
        assert len(rounds) == len(reports) == 3, (len(rounds), reports)
        assert rounds[0]["messages"][1:] == wire_messages(memory[1:])
        assert reports[0]["compacted"] == 0 and reports[0]["overflowTokens"] == 0, reports
        check_report(reports[0], rounds[0], "memory-context", 0, origin="override")

        # The first long tool result crosses the budget. Every continued request must retain
        # the opening, the latest user turn and the complete tool call/result pairs.
        opening = rounds[0]["messages"][:2]
        latest = wire_messages(memory[-2:])
        for index, (report, body) in enumerate(zip(reports[1:], rounds[1:]), 1):
            messages = body["messages"]
            assert messages[:2] == opening, messages[:2]
            assert messages[-(index * 2 + 2):-index * 2] == latest, (report, [row["role"] for row in messages])
            assert [row["role"] for row in messages[-index * 2:]] == ["assistant", "tool"] * index
            for call_index in range(index):
                sent, result = messages[-index * 2 + 2 * call_index:][:2]
                assert sent["tool_calls"] == [recall_calls[call_index]], sent
                assert result["tool_call_id"] == recall_calls[call_index]["id"], result
                note = [LONG_NOTE, SMALL_NOTE][call_index]
                assert note in result["content"], result
            dropped = len(rounds[0]["messages"]) + index * 2 - len(messages)
            assert dropped > 0, (report, [row["role"] for row in messages])
            check_report(report, body, "memory-context", dropped, origin="override")
            assert report["overflowTokens"] == 0, report
        assert [json.loads(event["content"])["status"] for event in events if event["kind"] == "tool"] == [
            "running", "done", "running", "done",
        ]

        assert bridge(port, "conversations:load") == snapshot
        assert (profile / "conversations.json").read_bytes() == saved_bytes


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--package", type=Path)
    options = parser.parse_args()
    with tempfile.TemporaryDirectory(prefix="antimatter-compaction-") as directory:
        check(Path(directory), options.package.resolve() if options.package else None)
    print("Opt-in context compaction passed with unchanged/default/TLS controls, preserved transcript, and live Memory replays.")
