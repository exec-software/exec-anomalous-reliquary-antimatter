"""Verify oversized native streams stop before their unused tool calls."""

from argparse import ArgumentParser
from contextlib import contextmanager, suppress
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
import json
from pathlib import Path
from ssl import SSLEOFError
from tempfile import TemporaryDirectory
from threading import Event, Thread

from agent_tasks import application
from anthropic_memory_tools import block, usage
from chat_thinking_retries import named_events
from chat_turn_budget import OWNER, PAGE, start
from elf_package import bridge
from hosted_chat import tls_server
from image_preview import choose
from local_chat import MODEL, add_source
from memory_tools import call, tool_results
from movie_media import private_dir
from responses_memory_tools import answer, call as response_call, response
from workspace_bridge import create_threads


def event(calls=(), finish=None):
    return ("data: " + json.dumps({"choices": [{"delta": {"tool_calls": list(calls)},
                                                "finish_reason": finish}]}) + "\n\n").encode()


@contextmanager
def source():
    requests, begun, released, closed = {}, Event(), Event(), Event()

    class Provider(BaseHTTPRequestHandler):
        def log_message(self, *_):
            pass

        def document(self, payload):
            data = json.dumps(payload).encode()
            self.send_response(200)
            self.send_header("Content-Type", "application/json")
            self.send_header("Content-Length", str(len(data)))
            self.end_headers()
            self.wfile.write(data)

        def do_GET(self):
            assert self.path == "/v1/models"
            self.document({"data": [{"id": MODEL}]})

        def do_POST(self):
            assert self.path == "/v1/chat/completions"
            incoming = json.loads(self.rfile.read(int(self.headers["Content-Length"])))
            case = next(row["content"] for row in incoming["messages"] if row["role"] == "user")
            seen = requests.setdefault(case, [])
            seen.append(incoming)
            if len(seen) > 1:
                self.document({"choices": [{"message": {"content": "Fixture finished."}, "finish_reason": "stop"}]})
                return
            approved = {"index": 0, **call("kept", "read_file", path="note.txt")}
            ignored = {"index": 1, **call("tail", "write_file", path="unused.txt", content="Never runs.")}
            if case == "prefix-in-flight":
                approved["function"]["arguments"] = "{"
            prefix = event([approved]) + event([ignored])
            suffix = event(finish="tool_calls") + b"data: [DONE]\n\n"
            if case == "prefix-in-flight":
                suffix = event([{"index": 0, "function": {"arguments": '"path":"note.txt"}'}}]) + suffix
            self.send_response(200)
            self.send_header("Content-Type", "text/event-stream")
            self.send_header("Content-Length", str(len(prefix) + len(suffix)))
            self.end_headers()
            self.wfile.write(prefix)
            self.wfile.flush()
            begun.set()
            if case == "early-stop":
                self.connection.settimeout(8)
                with suppress(ConnectionError, TimeoutError):
                    if not self.connection.recv(1):
                        closed.set()
                return
            assert released.wait(8)
            with suppress(ConnectionError):
                self.wfile.write(suffix)

    with ThreadingHTTPServer(("127.0.0.1", 0), Provider) as server:
        worker = Thread(target=server.serve_forever, daemon=True)
        worker.start()
        try:
            yield f"http://127.0.0.1:{server.server_port}/v1", requests, begun, released, closed
        finally:
            released.set()
            server.shutdown()
            worker.join(timeout=4)


def verify(bundle, room):
    workspace = private_dir(room / "workspace")
    (workspace / "note.txt").write_text("Private early cutoff fixture.")
    with (source() as (url, requests, begun, released, closed),
          application(bundle, room / "server", private_dir(room / "profile")) as (port, _)):
        provider = add_source(port, url, MODEL)
        create_threads(port, "primary")
        choose(port, room / "server/exchange", "primary", workspace)
        bridge(port, "model-workloads:setDefaultSettings", provider["id"], MODEL, {"maxToolCallsPerMessage": 1})
        assert bridge(port, "chat:renderer-ready", OWNER, PAGE)

        def assert_prefix(turn, label):
            turn.finish()
            executed = [row["callId"] for row in turn.activities() if row["toolName"] == "read_file" and row["status"] == "done"]
            assert executed == ["kept"] and not (workspace / "unused.txt").exists()
            assert len([row for row in turn.activities() if row["toolName"] == "tool_batch_limit"]) == 1
            assert [row["tool_call_id"] for row in tool_results(requests[label][-1])] == ["kept"]
            replayed = [entry["id"] for row in requests[label][-1]["messages"] for entry in row.get("tool_calls", [])]
            assert replayed == ["kept"]

        assert_prefix(start(port, provider, "early-stop", wait_seconds=10), "early-stop")
        assert closed.wait(2), "The tool ran without actually retiring the oversized stream."
        begun.clear()
        in_flight = start(port, provider, "prefix-in-flight", wait_seconds=10)
        assert begun.wait(3)
        state = in_flight.invoke("chat:drain", 0)
        assert state["phase"] == "running" and not any(row["kind"] == "tool" for row in state["events"])
        released.set()
        assert_prefix(in_flight, "prefix-in-flight")

        begun.clear()
        released.clear()
        bridge(port, "chat-turn-budget:set", OWNER, {"enabled": True, "limit": 1})
        strict = start(port, provider, "strict-budget", wait_seconds=10)
        assert begun.wait(3)
        assert strict.invoke("chat:drain", 0)["phase"] == "running"
        released.set()
        result = strict.finish("failed")
        assert "0 of 1 used" in result["error"] and not strict.activities()
        assert len(requests["strict-budget"]) == 1 and not (workspace / "unused.txt").exists()


def provider_blocks(protocol, names):
    if protocol == "openai-responses":
        reasoning = {"type": "reasoning", "id": "reasoning-fixture", "summary": [], "encrypted_content": "exact-prefix-signature"}
        packets = [
            {"type": "response.output_item.added", "output_index": 0, "item": reasoning | {"encrypted_content": None}},
            {"type": "response.output_item.done", "output_index": 0, "item": reasoning},
        ]
        for index, name in enumerate(names, 1):
            item = response_call(name, "read_file", path="note.txt")
            packets.append({"type": "response.output_item.added", "output_index": index,
                            "item": item | {"arguments": "", "status": "in_progress"}})
            packets.append({"type": "response.output_item.done", "output_index": index, "item": item})
        packets.append({"type": "response.output_item.added", "output_index": len(names) + 1,
                        "item": response_call("tail", "write_file") | {"arguments": "", "status": "in_progress"}})
        return packets
    packets = [
        {"type": "message_start", "message": {"role": "assistant", "content": []}},
        block("content_block_start", 0, content_block={"type": "thinking", "thinking": ""}),
        block("content_block_delta", 0, delta={"type": "thinking_delta", "thinking": "Private reasoning fixture."}),
        block("content_block_delta", 0, delta={"type": "signature_delta", "signature": "exact-prefix-signature"}),
        block("content_block_stop", 0),
    ]
    for index, name in enumerate(names, 1):
        packets.append(block("content_block_start", index, content_block=usage(name, "read_file", path="note.txt")))
        packets.append(block("content_block_stop", index))
    packets.append(block("content_block_start", len(names) + 1, content_block=usage("tail", "write_file")))
    return packets


def verify_native_blocks(bundle, room, protocol):
    workspace = private_dir(room / "workspace")
    (workspace / "note.txt").write_text("Private Messages cutoff fixture.")
    requested, closed = [], Event()
    names = [f"kept_{index}" for index in range(32)]

    class Provider(BaseHTTPRequestHandler):
        def log_message(self, *_):
            pass

        def do_POST(self):
            assert self.path == ("/v1/responses" if protocol == "openai-responses" else "/v1/messages")
            requested.append(json.loads(self.rfile.read(int(self.headers["Content-Length"]))))
            if len(requested) > 1:
                packet = response([answer("Fixture finished.", "answer")]) if protocol == "openai-responses" else {
                    "type": "message", "content": [{"type": "text", "text": "Fixture finished."}], "stop_reason": "end_turn",
                }
                body = json.dumps(packet).encode()
                self.send_response(200)
                self.send_header("Content-Type", "application/json")
                self.send_header("Content-Length", str(len(body)))
                self.end_headers()
                self.wfile.write(body)
                return
            content_type, prefix = named_events(provider_blocks(protocol, names))
            self.send_response(200)
            self.send_header("Content-Type", content_type)
            self.send_header("Content-Length", str(len(prefix) + 1024))
            self.end_headers()
            self.wfile.write(prefix)
            self.wfile.flush()
            self.connection.settimeout(8)
            try:
                if not self.connection.recv(1):
                    closed.set()
            except (ConnectionError, SSLEOFError):
                closed.set()
            except TimeoutError:
                pass

    with (tls_server(room, Provider, "IP:127.0.0.1") as (model_port, _),
          application(bundle, room / "server", private_dir(room / "profile"),
                      extra_env={"ANTIMATTER_CA_FILE": str(room / "root.pem")}) as (port, _)):
        provider = bridge(port, "providers:add", {
            "id": "native-block-cutoff-fixture", "baseUrl": f"https://127.0.0.1:{model_port}/v1",
            "name": "Private native cutoff fixture", "protocol": protocol, "apiKey": "fixture-only",
            "kind": "openai" if protocol == "openai-responses" else "anthropic",
            "models": [{"id": MODEL, "name": MODEL}], "supportsStreaming": True,
        })
        create_threads(port, "primary")
        choose(port, room / "server/exchange", "primary", workspace)
        assert bridge(port, "chat:renderer-ready", OWNER, PAGE)
        turn = start(port, provider, "native-block-early-stop", wait_seconds=15)
        turn.finish()
        assert closed.wait(2) and len(requested) == 2
        events = turn.activities()
        assert len([row for row in events if row["toolName"] == "tool_batch_limit"]) == 1
        admitted = [row["callId"] for row in events if row["toolName"] == "read_file" and row["status"] == "done"]
        if protocol == "openai-responses":
            identifiers = ["call_" + name for name in names]
            assert admitted == identifiers
            items = requested[-1]["input"]
            assert [part["call_id"] for part in items if part.get("type") == "function_call"] == identifiers
            assert [part["call_id"] for part in items if part.get("type") == "function_call_output"] == identifiers
            assert [part["encrypted_content"] for part in items if part.get("type") == "reasoning"] == ["exact-prefix-signature"]
        else:
            assert admitted == names
            items = [part for row in requested[-1]["messages"] for part in row["content"]]
            assert [part["id"] for part in items if part.get("type") == "tool_use"] == names
            assert [part["tool_use_id"] for part in items if part.get("type") == "tool_result"] == names
            assert [part["signature"] for part in items if part.get("type") == "thinking"] == ["exact-prefix-signature"]


if __name__ == "__main__":
    parser = ArgumentParser(description=__doc__)
    parser.add_argument("--package", type=lambda value: Path(value).resolve(strict=True), required=True)
    args = parser.parse_args()
    with TemporaryDirectory(prefix="am-chat-stream-cutoff-") as scratch:
        verify(args.package, Path(scratch))
    for protocol in ("anthropic-messages", "openai-responses"):
        with TemporaryDirectory(prefix="am-native-block-stream-cutoff-") as scratch:
            verify_native_blocks(args.package, Path(scratch), protocol)
    print("All three native Chat streams stopped at complete admitted prefixes and preserved valid replay.")
