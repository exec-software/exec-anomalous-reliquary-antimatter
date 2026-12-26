#!/usr/bin/env python3
"""Verify native Chat reply retry guardrails against disposable loopback providers."""

from argparse import ArgumentParser
from contextlib import ExitStack, contextmanager, suppress
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
import json
from pathlib import Path
from ssl import SSLEOFError
from tempfile import TemporaryDirectory
from threading import Event, Thread

from anthropic_memory_tools import block, usage
from chat_partial_recovery import prepare
from desktop_window_actions import until
from elf_package import bridge, packaged_server, private_env
from hosted_chat import tls_server
from image_preview import choose
from local_chat import wait_for_update
from memory_tools import call
from movie_media import private_dir, put_private
from movie_workbench import OWNER
from responses_memory_tools import answer, call as responses_call, event as response_event, response
from workspace_bridge import create_threads

PAGE = "reply-guardrails-native-page"
MODEL = "fixture-reply-model"
KEY = "private-fixture-inference-key"
PROOF = "OWNED WORKSPACE RESULT"
THINKING = "REASONING MUST NOT REPLAY"
BEFORE = "I checked the workspace."
AFTER = "The check is complete."
CUTOFF = "ran-out-thinking"
SILENT = "thought-without-answering"
PROTOCOLS = ("openai-chat", "openai-responses", "anthropic-messages")
DEFAULTS = {key: {"enabled": True, "limit": 2} for key in ("thinkingRetries", "thinkingOnlyRetries")}


def json_body(payload):
    return "application/json", json.dumps(payload).encode()


def named_events(packets):
    return "text/event-stream", b"".join(
        f"event: {packet['type']}\ndata: ".encode() + json.dumps(packet).encode() + b"\n\n"
        for packet in packets
    )


def chat_packet(step):
    if step == "read":
        return json_body({"choices": [{"message": {
            "content": BEFORE, "tool_calls": [call("read-fixture", "read_file", path="fixture.txt")],
        }, "finish_reason": "tool_calls"}]})
    reason = "length" if step in {"cutoff", "partial"} else "stop"
    if step == "filtered":
        reason = "content_filter"
    content = AFTER if step in {"answer", "partial"} else ""
    thinking = THINKING if step != "answer" else ""
    if step == "cutoff":
        delta = {"choices": [{"delta": {"reasoning_content": thinking}, "finish_reason": None}]}
        ended = {"choices": [{"delta": {}, "finish_reason": "length"}]}
        packets = [json.dumps(delta), json.dumps(ended), "[DONE]"]
        return "text/event-stream", "".join(f"data: {packet}\n\n" for packet in packets).encode()
    return json_body({"choices": [{"message": {"content": content, "reasoning_content": thinking}, "finish_reason": reason}]})


def response_packet(step):
    if step == "read":
        return json_body(response([answer(BEFORE, "before"), responses_call("read-fixture", "read_file", path="fixture.txt")]))
    if step == "answer":
        return json_body(response([answer(AFTER, "after")]))
    summary = {"type": "reasoning", "id": "reasoning-fixture", "encrypted_content": "opaque-discarded",
               "summary": [{"type": "summary_text", "text": THINKING}]}
    if step == "silent":
        return json_body(response([summary]))
    if step == "filtered":
        return json_body(response([summary], "incomplete") | {"incomplete_details": {"reason": "content_filter"}})
    terminal = response([summary], "incomplete") | {"incomplete_details": {"reason": "max_output_tokens"}}
    return "text/event-stream", response_event("response.reasoning_summary_text.delta", delta=THINKING) + response_event(
        "response.incomplete", response=terminal)


def messages_packet(step):
    if step == "read":
        return json_body({"type": "message", "content": [
            {"type": "text", "text": BEFORE}, usage("toolu_fixture", "read_file", path="fixture.txt"),
        ], "stop_reason": "tool_use"})
    if step == "answer":
        return json_body({"type": "message", "content": [{"type": "text", "text": AFTER}], "stop_reason": "end_turn"})
    if step == "silent":
        return json_body({"type": "message", "content": [{"type": "thinking", "thinking": THINKING}], "stop_reason": "end_turn"})
    if step == "filtered":
        return json_body({"type": "message", "content": [{"type": "thinking", "thinking": THINKING}], "stop_reason": "refusal"})
    return named_events([
        {"type": "message_start", "message": {"type": "message", "role": "assistant", "content": []}},
        block("content_block_start", 0, content_block={"type": "thinking", "thinking": ""}),
        block("content_block_delta", 0, delta={"type": "thinking_delta", "thinking": THINKING}),
        block("content_block_stop", 0),
        {"type": "message_delta", "delta": {"stop_reason": "max_tokens"}},
        {"type": "message_stop"},
    ])


@contextmanager
def fixture(root, protocol, *, build_packet=None):
    plans, recorded = {}, {}
    waiting, release = Event(), Event()
    path, packet = dict(zip(PROTOCOLS, [
        ("/v1/chat/completions", chat_packet), ("/v1/responses", response_packet), ("/v1/messages", messages_packet),
    ]))[protocol]

    class Handler(BaseHTTPRequestHandler):
        def log_message(self, *_):
            pass

        def send_body(self, kind, payload):
            with suppress(BrokenPipeError, ConnectionResetError, SSLEOFError):
                self.send_response(200)
                self.send_header("Content-Type", kind)
                self.send_header("Content-Length", str(len(payload)))
                self.end_headers()
                self.wfile.write(payload)

        def do_GET(self):
            assert self.path == "/v1/models"
            self.send_body(*json_body({"data": [{"id": MODEL, "display_name": "Disposable provider"}], "has_more": False}))

        def do_POST(self):
            assert self.path == path
            body = self.rfile.read(int(self.headers["Content-Length"]))
            incoming = json.loads(body)
            case, = [name for name in plans if name in body.decode()]
            calls = recorded.setdefault(case, [])
            calls.append(incoming)
            step = plans[case][len(calls) - 1]
            if step == "wait-cutoff":
                waiting.set()
                assert release.wait(8)
                step = "cutoff"
            self.send_body(*(build_packet or packet)(step))

    if protocol != "openai-chat":
        with tls_server(root, Handler, "IP:127.0.0.1") as (port, _):
            try:
                yield f"https://127.0.0.1:{port}/v1", plans, recorded, waiting, release
            finally:
                release.set()
        return
    with ThreadingHTTPServer(("127.0.0.1", 0), Handler) as server:
        worker = Thread(target=server.serve_forever, daemon=True)
        worker.start()
        try:
            yield f"http://127.0.0.1:{server.server_port}/v1", plans, recorded, waiting, release
        finally:
            release.set()
            server.shutdown()
            worker.join(timeout=3)


def verify(bundle, room, protocol):
    profile = private_dir(room / "profile")
    exchange = private_dir(room / "exchange")
    workspace = private_dir(room / "workspace")
    (workspace / "fixture.txt").write_text(PROOF)
    put_private(exchange / "window-authority", OWNER.encode())
    env = private_env(room / "native") | {
        "ANTIMATTER_STATE_DIR": str(profile), "ANTIMATTER_FOLDER_EXCHANGE": str(exchange),
        "ANTIMATTER_CA_FILE": str(room / "root.pem") if protocol != "openai-chat" else "",
    }
    with fixture(room, protocol) as (url, plans, recorded, waiting, release), ExitStack() as stack:
        def server():
            return stack.enter_context(packaged_server(bundle, room, env, use_fixture_exchange=True))

        app = server()
        provider = bridge(app, "providers:add", {
            "id": "reply-fixture", "name": "Disposable reply fixture", "baseUrl": url, "protocol": protocol,
            "kind": dict(zip(PROTOCOLS, ("openai-compatible", "openai", "anthropic")))[protocol],
            "apiKey": "" if protocol == "openai-chat" else KEY,
            "models": [{"id": MODEL, "name": MODEL}], "supportsStreaming": True,
        })
        create_threads(app, "primary")
        choose(app, exchange, "primary", workspace)
        assert bridge(app, "chat:renderer-ready", OWNER, PAGE)
        assert bridge(app, "chat-thinking-retries:get", OWNER) == DEFAULTS
        bridge(app, "chat-thinking-retries:get", "foreign", status=403)

        def start(case, steps, *, native=True):
            plans[case] = steps
            payload = prepare(app, provider, case, f"reply-fixture-{len(plans)}")
            return bridge(app, "chat:stream", payload | {"useTools": True, "accessMode": "read"}, *((OWNER, PAGE) if native else ()))

        def finish(case, steps, *, phase="complete", notices=(), native=True):
            receipt = start(case, steps, native=native)
            result = wait_for_update(app, receipt, 0, lambda row: row["phase"] != "running")
            assert result["phase"] == phase and len(recorded[case]) == len(steps), (case, result, recorded[case])
            events = result["events"]
            assert [row["content"] for row in events if row["kind"] == "auto-continued"] == list(notices)
            return result, "".join(row["content"] for row in events if row["kind"] == "content")

        complete, visible = finish("both-allowances", ["read", "cutoff", "silent", "cutoff", "silent", "answer"],
                                   notices=(CUTOFF, SILENT, CUTOFF, SILENT))
        assert visible == BEFORE + "\n\n" + AFTER
        assert [row["content"] for row in complete["events"] if row["kind"] == "reasoning"] == [THINKING] * 4
        for wire in recorded["both-allowances"][1:]:
            serialized = json.dumps(wire)
            assert PROOF in serialized and BEFORE in serialized
            assert THINKING not in serialized and "opaque-discarded" not in serialized
        assert "previous reply reached its output limit" in json.dumps(recorded["both-allowances"][2])
        assert "previous reply contained only thinking" in json.dumps(recorded["both-allowances"][3])

        result, _ = finish("cutoff-first", ["cutoff"], phase="failed")
        assert "output limit" in result["error"] and "retried" not in result["error"]
        result, _ = finish("refused-by-source", ["read", "filtered"])
        assert not result["error"]
        if protocol != "openai-chat":
            return

        legacy = profile / "developer.json"
        put_private(legacy, json.dumps({"version": 1, "guardrails": {
            "thinkingRetries": {"enabled": False, "limit": 8}, "thinkingOnlyRetries": {"enabled": True, "limit": 1},
        }}).encode())
        bridge(app, "chat-auto-continue:set", OWNER, {"enabled": True, "maxContinues": 3})
        assert bridge(app, "chat-thinking-retries:get", OWNER) == {
            "thinkingRetries": {"enabled": False, "limit": 8}, "thinkingOnlyRetries": {"enabled": True, "limit": 1},
        }
        result, _ = finish("cutoff-disabled", ["read", "cutoff"], phase="failed")
        assert "output limit" in result["error"] and "retried" not in result["error"]
        result, _ = finish("only-one-silent-retry", ["read", "silent", "silent"], phase="failed", notices=(SILENT,))
        assert "reasoning and no answer" in result["error"] and "retried once" in result["error"]
        assert bridge(app, "chat-thinking-retries:set", OWNER, "thinkingOnlyRetries", {"enabled": False, "limit": 1})[
            "thinkingOnlyRetries"] == {"enabled": False, "limit": 1}
        bridge(app, "chat-thinking-retries:set", OWNER, "thinkingRetries", {"enabled": True, "limit": 17}, status=422)
        bridge(app, "chat-thinking-retries:set", "foreign", "thinkingRetries", {"enabled": True, "limit": 1}, status=403)
        bridge(app, "chat-thinking-retries:set", OWNER, "thinkingRetries", {"enabled": True, "limit": 1})
        _, visible = finish("cutoff-with-prose", ["read", "partial"])
        assert visible == BEFORE + AFTER
        _, visible = finish("browser-stays-single", ["cutoff"], native=False, phase="failed")
        assert not visible
        held = start("settings-snapshotted", ["read", "wait-cutoff", "answer"])
        assert waiting.wait(timeout=5)
        bridge(app, "chat-thinking-retries:set", OWNER, "thinkingRetries", {"enabled": False, "limit": 1})
        release.set()
        completed = wait_for_update(app, held, 0, lambda row: row["phase"] != "running")
        assert completed["phase"] == "complete" and len(recorded["settings-snapshotted"]) == 3
        assert [row["content"] for row in completed["events"] if row["kind"] == "auto-continued"] == [CUTOFF]
        bridge(app, "chat-thinking-retries:set", OWNER, "thinkingRetries", {"enabled": True, "limit": 1})
        waiting.clear()
        release.clear()
        held = start("cancel-pending-retry", ["read", "wait-cutoff"])
        assert waiting.wait(timeout=5)
        assert bridge(app, "chat:cancel", held["id"], held["receipt"])
        release.set()
        cancelled = wait_for_update(app, held, 0, lambda row: row["phase"] != "running")
        assert cancelled["phase"] == "cancelled" and len(recorded["cancel-pending-retry"]) == 2
        stack.close()
        app = server()
        assert bridge(app, "chat-thinking-retries:get", OWNER) == {
            "thinkingRetries": {"enabled": True, "limit": 1}, "thinkingOnlyRetries": {"enabled": False, "limit": 1},
        }


if __name__ == "__main__":
    parser = ArgumentParser(description=__doc__)
    parser.add_argument("--package", required=True, type=lambda path: Path(path).resolve(strict=True))
    args = parser.parse_args()
    for protocol in PROTOCOLS:
        with TemporaryDirectory(prefix="am-thinking-retry-") as folder:
            verify(args.package, Path(folder), protocol)
        print(f"Verified bounded native Chat reply retries over {protocol}.")
