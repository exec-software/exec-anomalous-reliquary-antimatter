#!/usr/bin/env python3
"""Verify Responses and Messages inference metrics against private TLS fixtures."""

import argparse
from http.server import BaseHTTPRequestHandler
import json
from pathlib import Path
import ssl
import tempfile
from threading import Event
import time

from elf_package import packaged_server, private_env
from hosted_chat import tls_server
from local_chat import wait_for_update
from smoke import bridge, serve


KEY = "fixture-hosted-metrics"
MODEL = "metrics-fixture"
RESPONSES_USAGE = {
    "input_tokens": 52, "input_tokens_details": {"cached_tokens": 18},
    "output_tokens": 7, "output_tokens_details": {"reasoning_tokens": 2},
}
MESSAGES_USAGE = {
    "input_tokens": 10, "cache_read_input_tokens": 20,
    "cache_creation_input_tokens": 7, "output_tokens": 0,
}
UNAVAILABLE_TIMING = {"prefillTokens", "promptMs", "decodeMs", "promptTokensPerSecond", "decodeTokensPerSecond"}
PROTOCOLS = {
    "responses": ("openai-responses", "openai", "/responses/v1"),
    "messages": ("anthropic-messages", "anthropic", "/messages/v1"),
}


def sse(*events):
    return b"".join(b"data: " + json.dumps(event).encode() + b"\r\n\r\n" for event in events)


def response_done():
    return {"status": "completed", "usage": RESPONSES_USAGE, "output": [
        {"type": "message", "content": [{"type": "output_text", "text": "Response answer"}]},
    ]}


def reply_parts(connector):
    if connector == "responses":
        prelude = sse({"type": "response.created", "response": {"status": "in_progress", "created_at": 123}})
        tail = sse(
            {"type": "response.reasoning_summary_text.delta", "delta": "Response reasoning"},
            {"type": "response.output_text.delta", "delta": "Response answer"},
            {"type": "response.completed", "response": response_done(), "timings": {"prompt_ms": 800}},
        )
        return prelude, tail
    prelude = sse(
        {"type": "message_start", "message": {"type": "message", "role": "assistant", "usage": MESSAGES_USAGE}},
        {"type": "ping"},
        {"type": "content_block_start", "content_block": {"type": "thinking", "thinking": ""}},
    )
    tail = sse(
        {"type": "content_block_delta", "delta": {"type": "thinking_delta", "thinking": "Message reasoning"}},
        {"type": "content_block_delta", "delta": {"type": "signature_delta", "signature": "fixture"}},
        {"type": "content_block_delta", "delta": {"type": "text_delta", "text": "Message answer"}},
        {"type": "message_delta", "delta": {"stop_reason": "end_turn"},
         "usage": {"input_tokens": 11, "output_tokens": 9}, "timings": {"predicted_ms": 500}},
        {"type": "message_stop"},
    )
    return prelude, tail


def fixture(gates):
    class HostedMetrics(BaseHTTPRequestHandler):
        protocol_version = "HTTP/1.1"

        def log_message(self, *_args):
            pass

        def check_auth(self, connector):
            if connector == "responses":
                assert self.headers.get("Authorization") == f"Bearer {KEY}"
                assert self.headers.get("x-api-key") is None
            else:
                assert self.headers.get("Authorization") is None
                assert self.headers.get("x-api-key") == KEY
                assert self.headers.get("anthropic-version") == "2023-06-01"

        def send_body(self, initial, mime, remaining=b"", gate=None, cancelled=False):
            self.send_response(200)
            self.send_header("Content-Type", mime)
            self.send_header("Content-Length", str(len(initial) + len(remaining)))
            self.end_headers()
            self.wfile.write(initial)
            self.wfile.flush()
            if gate is not None:
                seen, release = gate
                seen.set()
                assert release.wait(6), "Fixture never received its release"
            try:
                self.wfile.write(remaining)
                self.wfile.flush()
            except (BrokenPipeError, ConnectionResetError, ssl.SSLEOFError):
                if not cancelled:
                    raise

        def do_GET(self):
            connector = self.path.split("/")[1]
            self.check_auth(connector)
            assert self.path == f"/{connector}/v1/models"
            self.send_body(json.dumps({"data": [{"id": MODEL}], "has_more": False}).encode(), "application/json")

        def do_POST(self):
            connector = self.path.split("/")[1]
            self.check_auth(connector)
            assert self.path == f"/{connector}/v1/{connector}"
            payload = json.loads(self.rfile.read(int(self.headers["Content-Length"])))
            assert payload["model"] == MODEL and payload["stream"] and "tools" not in payload
            if connector == "responses":
                assert payload["store"] is False
                scenario = payload["input"][-1]["content"]
            else:
                scenario = payload["messages"][-1]["content"][0]["text"]
            if scenario == "Buffered":
                document = response_done() if connector == "responses" else {
                    "type": "message", "content": [{"type": "text", "text": "Message answer"}],
                    "stop_reason": "end_turn", "usage": {"output_tokens": 3, "cache_read_input_tokens": "30"},
                }
                self.send_body(json.dumps(document).encode(), "application/json")
                return
            if scenario == "Snapshot":
                assert connector == "responses"
                self.send_body(sse({"type": "response.completed", "response": response_done()}), "text/event-stream")
                return
            prelude, tail = reply_parts(connector)
            self.send_body(prelude, "text/event-stream", tail, gates[connector, scenario], cancelled=scenario == "Cancel")

    return HostedMetrics


def begin(app, source, scenario):
    return bridge(app, "chat:stream", {
        "requestId": source + "-" + scenario, "providerId": source, "model": MODEL, "maxTokens": 16,
        "messages": [{"id": "prompt", "role": "user", "content": scenario}],
    })


def measurements(update, turn, source):
    for packet in update["inferenceMetrics"]:
        assert (packet["id"], packet["providerId"], packet["model"], packet["round"]) == (turn["id"], source, MODEL, 1)
        assert not UNAVAILABLE_TIMING & packet["metrics"].keys(), packet
    return [packet["metrics"] for packet in update["inferenceMetrics"]]


def check_source(app, endpoint, connector, gates):
    protocol, kind, path = PROTOCOLS[connector]
    config = {"baseUrl": f"https://localhost:{endpoint}{path}", "protocol": protocol, "apiKey": KEY}
    catalog = bridge(app, "providers:probe", config)
    assert catalog["ok"]
    source = bridge(app, "providers:add", {
        **config, "id": connector, "kind": kind, "name": connector,
        "models": catalog["models"], "supportsStreaming": True,
    })["id"]
    turn = begin(app, source, "Stream")
    seen, release = gates[connector, "Stream"]
    assert seen.wait(5)
    waiting = wait_for_update(app, turn, 0, lambda update: bool(update.get("inferenceMetrics")))
    started, = measurements(waiting, turn, source)
    assert set(started) == {"phase", "requestStartedAt", "requestDurationMs"} and started["phase"] == "started"
    assert waiting["events"] == [] and waiting["phase"] == "running"
    time.sleep(0.08)
    release.set()
    done = wait_for_update(app, turn, waiting["cursor"], lambda update: update["phase"] != "running")
    streamed, completed = measurements(done, turn, source)
    assert done["phase"] == "complete" and (streamed["phase"], completed["phase"]) == ("streaming", "complete"), done
    assert streamed["firstTokenKind"] == completed["firstTokenKind"] == "reasoning"
    assert streamed["requestStartedAt"] == completed["requestStartedAt"] == started["requestStartedAt"]
    assert 60 <= streamed["firstTokenMs"] == completed["firstTokenMs"] <= completed["requestDurationMs"]
    prefix = "Response" if connector == "responses" else "Message"
    assert done["events"] == [{"kind": "reasoning", "content": prefix + " reasoning"},
                              {"kind": "content", "content": prefix + " answer"}], done
    counts = ("promptTokens", "cachedPromptTokens", "completionTokens")
    if connector == "responses":
        assert tuple(completed[key] for key in counts) == (52, 18, 7)
        assert completed["reasoningTokens"] == 2
    else:
        assert tuple(streamed[key] for key in counts) == (37, 20, 0)
        assert tuple(completed[key] for key in counts) == (38, 20, 9)
        assert "reasoningTokens" not in completed
    for scenario in ("Buffered", "Snapshot") if connector == "responses" else ("Buffered",):
        turn = begin(app, source, scenario)
        done = wait_for_update(app, turn, 0, lambda update: update["phase"] != "running")
        result = measurements(done, turn, source)
        assert done["phase"] == "complete" and [entry["phase"] for entry in result] == ["started", "complete"], done
        assert all("firstTokenMs" not in entry for entry in result), result
        assert done["events"] == [{"kind": "content", "content": prefix + " answer"}]
        if connector == "responses":
            assert tuple(result[-1][key] for key in counts) == (52, 18, 7)
        else:
            assert result[-1]["completionTokens"] == 3 and not {"promptTokens", "cachedPromptTokens"} & result[-1].keys()
    turn = begin(app, source, "Cancel")
    seen, release = gates[connector, "Cancel"]
    assert seen.wait(5)
    assert bridge(app, "chat:cancel", turn["id"], turn["receipt"])
    release.set()
    done = wait_for_update(app, turn, 0, lambda update: update["phase"] != "running")
    assert done["phase"] == "cancelled" and [item["phase"] for item in measurements(done, turn, source)] == ["started"]


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--package", type=Path)
    package = parser.parse_args().package
    gates = {(connector, scenario): (Event(), Event()) for connector in PROTOCOLS for scenario in ("Stream", "Cancel")}
    with tempfile.TemporaryDirectory(prefix="antimatter-hosted-metrics-") as folder:
        root = Path(folder)
        config = {"ANTIMATTER_CA_FILE": str(root / "root.pem"), "ANTIMATTER_STATE_DIR": str(root / "profile")}
        app = (packaged_server(package.resolve(strict=True), root, private_env(root) | config)
               if package else serve(root / "profile", config, ready_timeout=25))
        with tls_server(root, fixture(gates)) as (endpoint, _), app as port:
            try:
                for connector in PROTOCOLS:
                    check_source(port, endpoint, connector, gates)
            finally:
                for _, release in gates.values():
                    release.set()
    print("Private TLS Responses and Messages inference metrics passed with streamed, buffered and cancelled turns.")


if __name__ == "__main__":
    main()
