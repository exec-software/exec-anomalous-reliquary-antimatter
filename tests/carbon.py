#!/usr/bin/env python3
"""Verify scoped Carbon metadata and export using synthetic local traffic."""

import argparse
from contextlib import contextmanager
from hashlib import sha256
from http.server import BaseHTTPRequestHandler
import json
from pathlib import Path
import secrets
import stat
import tempfile
from threading import Event
import time

from elf_package import packaged_server, private_env
from hosted_chat import tls_server
from local_chat import MODEL, start_payload
from memory_tools import call
from security_scan import save_reply, write_private
from smoke import bridge, serve
from workspace_bridge import create_threads

SYSTEM = "private-system-sentinel"
ANSWER = "private-answer-sentinel"
REASONING = "private-reasoning-sentinel"
ERROR = "private-provider-error-sentinel"
AUTH = "private-fixture-credential"
NOTE = "private-memory-note-sentinel"
NAME = "private-memory-name-sentinel"
FALLBACK_MODEL = "unrelated-fallback-checkpoint"
PROMPTS = {name: f"private-prompt-{name}" for name in ("plain", "approve", "deny", "failed", "cancel", "headless", "unbound")}


@contextmanager
def provider(trust):
    release = Event()
    received = []

    class Source(BaseHTTPRequestHandler):
        def log_message(self, *_args):
            pass

        def body(self, value, status=200):
            payload = json.dumps(value).encode()
            self.send_response(status)
            self.send_header("Content-Type", "application/json")
            self.send_header("Content-Length", str(len(payload)))
            self.end_headers()
            self.wfile.write(payload)

        def do_POST(self):
            assert self.path == "/v1/chat/completions"
            payload = json.loads(self.rfile.read(int(self.headers["Content-Length"])))
            prompt = next(message["content"] for message in reversed(payload["messages"]) if message["role"] == "user")
            received.append((prompt, self.headers["Authorization"], payload["messages"]))
            if prompt == PROMPTS["failed"]:
                self.body({"error": {"message": ERROR}}, 503)
            elif prompt == PROMPTS["cancel"]:
                self.send_response(200)
                self.send_header("Content-Type", "text/event-stream")
                self.end_headers()
                packet = {"choices": [{"delta": {"content": ANSWER}, "finish_reason": None}]}
                self.wfile.write(("data: " + json.dumps(packet) + "\n\n").encode())
                self.wfile.flush()
                assert release.wait(timeout=12)
            elif prompt in (PROMPTS["approve"], PROMPTS["deny"]) and not any(m["role"] == "tool" for m in payload["messages"]):
                tool = call("private-model-call-id", "remember", scope="user", name=NAME, content=NOTE)
                self.body({"model": "test-model-q8", "choices": [{"message": {"tool_calls": [tool]}, "finish_reason": "tool_calls"}]})
            else:
                self.body({"model": FALLBACK_MODEL,
                           "choices": [{"message": {"content": ANSWER, "reasoning_content": REASONING}, "finish_reason": "stop"}]})

    with tls_server(trust, Source) as (port, _sni):
        try:
            yield f"https://localhost:{port}/v1", received, release
        finally:
            release.set()


class Turn:
    def __init__(self, port, source, thread, scenario, *authority, status=200):
        self.port = port
        self.cursor = 0
        self.events = []
        payload = start_payload(source, "private-run-" + scenario, PROMPTS[scenario])
        payload.update(threadId=thread, accessMode="ask", useTools=scenario in ("approve", "deny"))
        payload["messages"].insert(0, {"id": "system", "role": "system", "content": SYSTEM})
        self.ticket = bridge(port, "chat:stream", payload, *authority, status=status)

    def invoke(self, channel, *args):
        return bridge(self.port, channel, self.ticket["id"], self.ticket["receipt"], *args)

    def until(self, condition):
        deadline = time.monotonic() + 8
        while time.monotonic() < deadline:
            state = self.invoke("chat:drain", self.cursor)
            self.cursor = state["cursor"]
            self.events.extend(state["events"])
            found = condition(state)
            if found is not None:
                return found
            assert state["phase"] == "running", state
            time.sleep(0.03)
        raise AssertionError(f"Timed out waiting on {self.ticket['id']}")

    def approve(self, allowed):
        def approval(state):
            for event in state["events"]:
                if event["kind"] == "tool":
                    row = json.loads(event["content"])
                    if row.get("awaitingApproval"):
                        return row["approvalId"]
            return None

        assert self.invoke("tools:approve", self.until(approval), allowed)

    def finish(self, phase="complete"):
        result = self.until(lambda state: state if state["phase"] != "running" else None)
        assert result["phase"] == phase, result
        return result


def state_path(profile, thread):
    return profile / f"carbon-{sha256(thread.encode()).hexdigest()}.json"


def ledger(profile, thread):
    path = state_path(profile, thread)
    assert stat.S_IMODE(path.stat().st_mode) == 0o600
    document = path.read_text(encoding="utf-8")
    assert_redacted(document)
    value = json.loads(document)
    assert value["version"] == 1
    return value["events"]


def assert_redacted(document):
    for secret in (AUTH, SYSTEM, ANSWER, REASONING, ERROR, NOTE, NAME, MODEL, FALLBACK_MODEL, "private-model-call-id",
                   "private-run-", "private-provider-id", "private-provider-name", "localhost", *PROMPTS.values()):
        assert secret not in document, secret


def export(port, token, exchange, thread, destination):
    receipt = bridge(port, "carbon:export", thread, token)["receipt"]
    assert len(receipt) == 48
    request = json.loads((exchange / "folder-request").read_text(encoding="utf-8"))
    assert request["kind"] == "save" and request["id"] == receipt and request["suggestedName"] == "conversation-carbon.md"
    assert bridge(port, "carbon:poll-export", receipt, token) == {"done": False}
    bridge(port, "carbon:poll-export", receipt, "a" * 48, status=403)
    bridge(port, "carbon:poll-export", "b" * 48, token, status=422)
    bridge(port, "security:poll-export", receipt, token, status=422)
    bridge(port, "workspace:poll-file", receipt, token, status=422)
    save_reply(exchange, receipt, destination)
    return receipt


def run(root, package):
    profile = root / "profile"
    exchange = root / "exchange"
    exchange.mkdir(mode=0o700)
    trust = root / "trust"
    trust.mkdir(mode=0o700)
    token = secrets.token_hex(24)
    write_private(exchange / "window-authority", token)
    env = private_env(root / "runtime") | {
        "ANTIMATTER_STATE_DIR": str(profile), "ANTIMATTER_FOLDER_EXCHANGE": str(exchange),
        "ANTIMATTER_CA_FILE": str(trust / "root.pem"),
    }

    def server():
        return packaged_server(package, root, env, use_fixture_exchange=True) if package else serve(profile, env, ready_timeout=30)

    with provider(trust) as (url, received, release), server() as port:
        create_threads(port, "primary", "secondary", "empty")
        bridge(port, "memory:settings", {"enabled": True})
        source = bridge(port, "providers:add", {
            "id": "private-provider-id", "name": "private-provider-name", "apiKey": AUTH,
            "baseUrl": url, "kind": "openai-compatible", "protocol": "openai-chat",
            "models": [{"id": MODEL, "name": MODEL}], "supportsStreaming": True,
        })
        bridge(port, "carbon:export", "primary", "a" * 48, status=403)
        assert bridge(port, "carbon:export", "primary", token)["receipt"] is None
        Turn(port, source, "empty", "headless", "a" * 48, status=403)
        assert not received
        for thread, scenario, authority in (("empty", "headless", ()), ("unsaved", "unbound", (token,))):
            turn = Turn(port, source, thread, scenario, *authority)
            turn.finish()
            assert not any(event["kind"] == "model-substitution" for event in turn.events)
        assert not state_path(profile, "empty").exists() and not state_path(profile, "unsaved").exists()

        plain = Turn(port, source, "primary", "plain", token)
        plain.finish()
        assert [event["content"] for event in plain.events if event["kind"] == "content"] == [ANSWER]
        notices = [event["content"] for event in plain.events if event["kind"] == "model-substitution"]
        assert len(notices) == 1 and MODEL in notices[0] and FALLBACK_MODEL in notices[0]
        approved = Turn(port, source, "primary", "approve", token)
        approved.approve(True)
        approved.finish()
        denied = Turn(port, source, "primary", "deny", token)
        denied.approve(False)
        denied.finish()
        assert not any(event["kind"] == "model-substitution" for turn in (approved, denied) for event in turn.events)
        Turn(port, source, "secondary", "failed", token).finish("failed")
        cancelled = Turn(port, source, "secondary", "cancel", token)
        cancelled.until(lambda state: True if any(event["kind"] == "content" for event in state["events"]) else None)
        assert cancelled.invoke("chat:cancel")
        cancelled.finish("cancelled")
        release.set()
        assert all(header == f"Bearer {AUTH}" for _prompt, header, _messages in received)
        assert any(message["content"] == SYSTEM for _prompt, _header, messages in received for message in messages)

        primary = ledger(profile, "primary")
        assert [(turn, kind, round_number, detail, code, result) for turn, _, kind, round_number, detail, code, result in primary] == [
            (1, "admitted", 1, "openai-chat", 0, "HTTPS"),
            (1, "provider-opened", 1, "", 0, ""),
            (1, "provider-response", 1, "", 200, ""),
            (1, "model-substituted", 1, "", 0, ""),
            (1, "finished", 1, "", 0, "complete"),
            (2, "admitted", 1, "openai-chat", 0, "HTTPS"),
            (2, "provider-opened", 1, "", 0, ""),
            (2, "provider-response", 1, "", 200, ""),
            (2, "memory-executed", 1, "remember", 0, "done"),
            (2, "provider-opened", 2, "", 0, ""),
            (2, "provider-response", 2, "", 200, ""),
            (2, "finished", 2, "", 0, "complete"),
            (3, "admitted", 1, "openai-chat", 0, "HTTPS"),
            (3, "provider-opened", 1, "", 0, ""),
            (3, "provider-response", 1, "", 200, ""),
            (3, "provider-opened", 2, "", 0, ""),
            (3, "provider-response", 2, "", 200, ""),
            (3, "finished", 2, "", 0, "complete"),
        ]
        secondary = ledger(profile, "secondary")
        assert [event[5] for event in secondary if event[2] == "provider-response"] == [503, 200]
        assert [event[6] for event in secondary if event[2] == "finished"] == ["failed", "cancelled"]
        unconsumed = bridge(port, "carbon:export", "primary", token)["receipt"]

    with server() as port:
        assert ledger(profile, "primary") == primary and ledger(profile, "secondary") == secondary
        bridge(port, "carbon:poll-export", unconsumed, token, status=422)
        destination = root / "chosen Carbon.md"
        receipt = export(port, token, exchange, "primary", destination)
        assert bridge(port, "carbon:poll-export", receipt, token) == {"done": True, "saved": True, "path": str(destination)}
        assert stat.S_IMODE(destination.stat().st_mode) == 0o600
        markdown = destination.read_text(encoding="utf-8")
        assert markdown.startswith("# Carbon\n")
        assert "Approved Memory remember (done)" in markdown and "Round 2" in markdown
        assert "The source answered with a different model" in markdown
        assert "HTTP 503" not in markdown and "Turn cancelled" not in markdown
        assert_redacted(markdown)

        cancelled = export(port, token, exchange, "secondary", None)
        assert bridge(port, "carbon:poll-export", cancelled, token) == {"done": True, "saved": False}
        collision = export(port, token, exchange, "secondary", destination)
        bridge(port, "carbon:poll-export", collision, token, status=422)
        assert destination.read_text(encoding="utf-8") == markdown

        deleted = root / "deleted.md"
        pending = export(port, token, exchange, "secondary", deleted)
        snapshot = bridge(port, "conversations:load")
        snapshot["threads"] = [thread for thread in snapshot["threads"] if thread["id"] != "secondary"]
        bridge(port, "conversations:save", snapshot)
        bridge(port, "carbon:poll-export", pending, token, status=422)
        assert not state_path(profile, "secondary").exists() and not deleted.exists()


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--package", type=Path, help="the exact ELF bundle, or omit for the source server")
    args = parser.parse_args()
    with tempfile.TemporaryDirectory(prefix="antimatter-carbon-") as directory:
        run(Path(directory), args.package.resolve() if args.package else None)
    print("Carbon admissions, provider rounds, private Memory metadata, authority, durable isolation, and checked export passed.")


if __name__ == "__main__":
    main()
