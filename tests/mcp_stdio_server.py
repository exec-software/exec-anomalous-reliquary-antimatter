#!/usr/bin/env python3
"""A disposable newline-framed MCP server used only by the qualification fixtures."""

import json
import os
from pathlib import Path
import sys
import time


PRIVATE_METADATA = "fixture-unpublished-mcp-metadata"
STDERR_SECRET = "fixture-unpublished-mcp-stderr"
PROTOCOL_SECRET = "fixture-unpublished-mcp-error"
CURSOR = "fixture cursor 1"


def process_identity(pid):
    """Combine PID and kernel start ticks so a recycled PID cannot satisfy a liveness check."""
    try:
        stat = Path(f"/proc/{pid}/stat").read_text()
        return stat.rsplit(") ", 1)[1].split()[19]
    except (OSError, IndexError):
        return None


def serve():
    journal, scenario, literal = Path(sys.argv[1]), sys.argv[2], sys.argv[3]
    phase = "waiting for initialize"
    pages = 0
    rounds = 0
    previous_id = 0

    def record(event, **fields):
        with journal.open("a", encoding="utf-8") as log:
            log.write(json.dumps(dict(event=event, pid=os.getpid(), **fields)) + "\n")

    def send(payload, *, split=False):
        raw = (json.dumps({"jsonrpc": "2.0", **payload}, ensure_ascii=False) + "\n").encode()
        if split:
            midpoint = raw.find("λ".encode())
            midpoint = (midpoint + 1) if midpoint >= 0 else len(raw) // 2
            sys.stdout.buffer.write(raw[:midpoint])
            sys.stdout.buffer.flush()
            time.sleep(.08)
            sys.stdout.buffer.write(raw[midpoint:])
        else:
            sys.stdout.buffer.write(raw)
        sys.stdout.buffer.flush()

    def tool(name, description):
        return {"name": name, "description": description, "inputSchema": {"type": "object",
                "properties": {"subject": {"type": "string"}}, "additionalProperties": False},
                "_meta": {"private": PRIVATE_METADATA}, "annotations": {
                    "private": PRIVATE_METADATA,
                    **({"title": "Read fixture", "readOnlyHint": True, "destructiveHint": False,
                        "idempotentHint": "malformed advisory value"} if name != "disabled_fixture" else {}),
                },
                "outputSchema": {"private": PRIVATE_METADATA}}

    record("start", start_ticks=process_identity(os.getpid()), scenario=scenario, literal=literal,
           cwd=os.getcwd(), home=os.environ.get("HOME"), workspace=os.environ.get("ANTIMATTER_WORKSPACE"),
           coding_workspace=os.environ.get("CODING_WORKSPACE_PATH"), value=os.environ.get("MCP_FIXTURE_VALUE"),
           inherited=any(key in os.environ for key in ("MCP_AMBIENT_SENTINEL", "SSH_AUTH_SOCK", "OPENAI_API_KEY")))
    print(STDERR_SECRET, file=sys.stderr, flush=True)
    for raw in sys.stdin.buffer:
        request = json.loads(raw)
        assert request["jsonrpc"] == "2.0"
        method = request.get("method")
        ident = request.get("id")
        params = request.get("params", {})
        record("receive", method=method, ident=ident, params=params)

        if method == "initialize":
            assert phase == "waiting for initialize"
            assert type(ident) is int and ident > 0
            previous_id = ident
            assert params["protocolVersion"] in ("2025-11-25", "2025-06-18", "2025-03-26", "2024-11-05")
            assert params["capabilities"] == {} and params["clientInfo"]["name"]
            phase = "waiting for initialized"
            result = {"protocolVersion": params["protocolVersion"], "capabilities": {"tools": {"listChanged": True}},
                      "serverInfo": {"name": "Fixture stdio λ", "version": "1.2.3", "private": PRIVATE_METADATA},
                      "instructions": PRIVATE_METADATA}
            if scenario == "oversize":
                result["instructions"] = "Z" * (144 * 1024)
            if scenario == "error":
                send({"id": ident, "error": {"code": -32603, "message": PROTOCOL_SECRET,
                                              "data": {"private": PRIVATE_METADATA}}})
            else:
                send({"id": ident + 92 if scenario == "wrong-id" else ident, "result": result},
                     split=scenario in {"happy", "gated"})
        elif method == "notifications/initialized":
            assert phase == "waiting for initialized" and "id" not in request and params == {}
            phase = "initialized"
        elif method == "tools/list":
            assert phase == "initialized" and type(ident) is int and ident > previous_id
            previous_id = ident
            pages += 1
            if pages == 1:
                assert params == {}
                rounds += 1
                name = "read_fixture" if rounds == 1 else "refreshed_fixture"
                send({"id": ident, "result": {"tools": [tool(name, "Read synthetic metadata λ.")], "nextCursor": CURSOR}})
            else:
                assert params == {"cursor": CURSOR}
                if scenario == "gated" and rounds == 1:
                    gate = journal.with_suffix(".publish")
                    until = time.monotonic() + 8.0
                    while not gate.exists() and time.monotonic() < until:
                        time.sleep(.02)
                    assert gate.exists(), "fixture page was never released"
                result = {"tools": [tool("disabled_fixture", "Inspect the second synthetic tool.")]}
                if scenario == "cursor-loop":
                    result["nextCursor"] = CURSOR
                send({"id": ident, "result": result})
                pages = 0
        elif method == "tools/call" and scenario == "calling":
            assert phase == "initialized" and type(ident) is int and ident > previous_id
            assert os.getcwd() != os.environ["HOME"]
            assert os.environ["ANTIMATTER_WORKSPACE"] == os.getcwd() == os.environ["CODING_WORKSPACE_PATH"]
            assert params["name"] == "read_fixture" and isinstance(params["arguments"]["subject"], str)
            assert set(params["arguments"]) == {"subject"}
            previous_id = ident
            subject = params["arguments"]["subject"]
            if subject == "Wait for cancelled result":
                gate = journal.with_suffix(".complete")
                until = time.monotonic() + 8
                while not gate.exists() and time.monotonic() < until:
                    time.sleep(.02)
            send({"id": ident, "result": {"content": [
                {"type": "text", "text": "Fixture returned " + subject},
                {"type": "image", "data": PRIVATE_METADATA, "mimeType": "image/png"},
            ]}})
        else:
            raise AssertionError(f"Unexpected local-only MCP fixture request {method!r}")

    record("eof")
    if scenario == "stubborn":
        time.sleep(30)


if __name__ == "__main__":
    serve()
