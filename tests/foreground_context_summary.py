#!/usr/bin/env python3
"""Verify foreground overflow summarization on a private ELF model fixture."""

from argparse import ArgumentParser
from contextlib import contextmanager, suppress
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
import json
from pathlib import Path
import signal
from tempfile import TemporaryDirectory
from threading import Event, Thread
import time

from agent_tasks import application
from context_compaction import conversation, text_tokens
from elf_package import bridge
from local_chat import MODEL
from movie_media import private_dir, put_private
from movie_workbench import OWNER


WINDOW, REPLY = 2048, 96
PAGE = "foreground-summary-fixture"
PROVIDER = "local-summary-source"
FACT = "The fixture decision was to keep the old transcript."
ANSWER = "The private model read the earlier context."


@contextmanager
def capped_provider():
    calls = {}
    current = [""]
    held = Event()
    release = Event()

    class Source(BaseHTTPRequestHandler):
        def log_message(self, *_):
            pass

        def do_GET(self):
            assert self.path == "/v1/models" and "Authorization" not in self.headers
            body = json.dumps({"data": [{"id": MODEL, "name": "Fixture model", "context_window": WINDOW}]}).encode()
            self.send_response(200)
            self.send_header("Content-Type", "application/json")
            self.send_header("Content-Length", str(len(body)))
            self.end_headers()
            self.wfile.write(body)

        def do_POST(self):
            assert self.path == "/v1/chat/completions" and "Authorization" not in self.headers
            request = json.loads(self.rfile.read(int(self.headers["Content-Length"])))
            phase = current[0]
            calls.setdefault(phase, []).append(request)
            summary = request.get("stream") is False
            length = sum(text_tokens(row["content"]) + 4 for row in request["messages"])
            status = 400 if length + request["max_tokens"] > WINDOW else 200
            reason = "stop"
            if summary and phase == "bad-summary":
                reason = "length"
            if summary and phase in {"cancel-summary", "changed-prompt", "changed-source", "crash-summary"}:
                held.set()
                assert release.wait(10)
            payload = {"choices": [{"message": {"content": FACT if summary else ANSWER}, "finish_reason": reason}]}
            if phase == "tools" and not summary and len(calls[phase]) == 2:
                payload = {"choices": [{"message": {"tool_calls": [{"id": "fixture-denied", "type": "function",
                    "function": {"name": "fixture_unavailable", "arguments": "{}"}}]}, "finish_reason": "tool_calls"}]}
            if status != 200:
                payload = {"error": {"message": "Synthetic context cap exceeded."}}
            body = json.dumps(payload).encode()
            with suppress(BrokenPipeError, ConnectionResetError):
                self.send_response(status)
                self.send_header("Content-Type", "application/json")
                self.send_header("Content-Length", str(len(body)))
                self.end_headers()
                self.wfile.write(body)

    with ThreadingHTTPServer(("127.0.0.1", 0), Source) as server:
        worker = Thread(target=server.serve_forever, daemon=True)
        worker.start()
        try:
            yield f"http://127.0.0.1:{server.server_port}/v1", current, calls, held, release
        finally:
            release.set()
            server.shutdown()
            worker.join(timeout=3)


def finish(port, token):
    cursor, reports, visible = 0, [], []
    for _ in range(200):
        result = bridge(port, "chat:drain", token["id"], token["receipt"], cursor)
        cursor = result["cursor"]
        reports.extend(result.get("contextReports", []))
        visible.extend(row["content"] for row in result["events"] if row["kind"] == "content")
        if result["phase"] != "running":
            return result, reports, "".join(visible)
        time.sleep(0.05)
    raise AssertionError("The foreground summary fixture did not finish")


def verify(bundle, room):
    profile = private_dir(room / "profile")
    with capped_provider() as (url, active, calls, held, release), application(bundle, room / "server", profile) as (port, host):
        bridge(port, "providers:add", {"id": PROVIDER, "name": PROVIDER, "kind": "openai-compatible", "protocol": "openai-chat",
            "baseUrl": url, "apiKey": "", "models": [{"id": MODEL, "name": MODEL, "contextWindow": WINDOW}]})
        names = {}
        for setting in ("summarize-text", "summarize"):
            profiles = bridge(port, "model-workloads:create", PROVIDER, MODEL, {
                "name": setting, "settings": {"contextTokens": WINDOW, "maxOutputTokens": REPLY, "compaction": setting},
            })
            names[setting] = next(item["id"] for item in profiles["workloads"] if item["name"] == setting)
        assert bridge(port, "chat:renderer-ready", OWNER, PAGE)

        def start(case, *, setting="summarize-text", short=False, tools=False, desktop=True):
            active[0] = case
            bridge(port, "model-workloads:activate", PROVIDER, MODEL, names[setting])
            prompt = f"Current user request for {case}."
            history = (conversation(prompt, old="A short older answer.") if short else conversation(prompt))[:-1]
            if not short:
                history[2]["content"] = "Earlier-only decision fixture. " + history[2]["content"]
            placeholder = {"id": case, "role": "assistant", "content": "", "meta": {"chunks": 0, "createdAt": 1}}
            thread = {"id": case, "title": case, "createdAt": 1, "messages": history + [placeholder]}
            bridge(port, "conversations:save", {"version": 1, "threads": [thread], "activeThreadId": case})
            saved = bridge(port, "conversations:load")["threads"][0]["messages"]
            request = {"providerId": PROVIDER, "model": MODEL, "threadId": case, "messages": history, "requestId": case,
                       "responseMessageId": case, "useTools": tools, "maxTokens": REPLY}
            owner = (OWNER, PAGE) if desktop else ()
            token = bridge(port, "chat:stream", request, *owner)
            return token, saved, prompt

        def assert_saved(saved):
            rows = bridge(port, "conversations:load")["threads"][0]["messages"]
            assert rows[:-1] == saved[:-1]
            assert all(FACT not in row["content"] for row in rows)

        token, saved, prompt = start("summarize")
        result, reports, visible = finish(port, token)
        assert result["phase"] == "complete" and visible == ANSWER, result
        auxiliary, final = calls["summarize"]
        assert auxiliary["stream"] is False and "tools" not in auxiliary and auxiliary["max_tokens"] == REPLY
        message, = auxiliary["messages"]
        assert message["role"] == "user" and "reference data" in message["content"]
        assert "Earlier-only decision fixture." in message["content"] and prompt not in message["content"]
        assert saved[0]["content"] not in message["content"] and saved[1]["content"] not in message["content"]
        assert final["stream"] is True and final["messages"][-1]["content"] == prompt
        assert any(FACT in row["content"] for row in final["messages"])
        assert len(reports) == 1 and reports[0]["summarized"] and reports[0]["compacted"] > 0 and reports[0]["overflowTokens"] == 0
        assert_saved(saved)

        token, saved, prompt = start("bad-summary")
        result, reports, visible = finish(port, token)
        assert result["phase"] == "complete" and visible == ANSWER
        fallback = calls["bad-summary"][-1]
        assert len(calls["bad-summary"]) == 2 and fallback["messages"][-1]["content"] == prompt
        assert any("earlier messages were omitted" in row["content"] for row in fallback["messages"])
        assert not reports[0]["summarized"] and reports[0]["compacted"] > 0 and reports[0]["overflowTokens"] == 0
        assert_saved(saved)

        token, _, _ = start("small", short=True)
        result, reports, visible = finish(port, token)
        assert result["phase"] == "complete" and visible == ANSWER and len(calls["small"]) == 1
        assert not reports[0]["summarized"] and reports[0]["compacted"] == 0
        token, saved, _ = start("tools", tools=True)
        result, reports, visible = finish(port, token)
        assert result["phase"] == "complete" and visible == ANSWER, result
        auxiliary, answer, continuation = calls["tools"]
        assert "tools" not in auxiliary and answer["tools"] == continuation["tools"] and answer["tools"]
        assert len(reports) == 2 and reports[0]["summarized"] and reports[0]["overflowTokens"] == 0
        assert any(FACT in row["content"] for row in continuation["messages"] if row["role"] == "user")
        assert continuation["messages"][-1]["role"] == "tool" and continuation["messages"][-1]["tool_call_id"] == "fixture-denied"
        assert_saved(saved)

        for case, flags in (("keep", {"setting": "summarize"}), ("browser-only", {"desktop": False})):
            token, saved, _ = start(case, **flags)
            result, _, _ = finish(port, token)
            assert result["phase"] == "failed" and "HTTP 400" in result["error"], (case, result)
            first, = calls[case]
            assert first["stream"] is True and len(first["messages"]) >= len(saved) - 1
            assert_saved(saved)

        token, saved, _ = start("cancel-summary")
        assert held.wait(5)
        assert bridge(port, "chat:cancel", token["id"], token["receipt"])
        release.set()
        result, _, visible = finish(port, token)
        assert result["phase"] == "cancelled" and visible == "" and len(calls["cancel-summary"]) == 1
        assert_saved(saved)

        held.clear()
        release.clear()
        token, _, _ = start("changed-prompt")
        assert held.wait(5)
        edited = bridge(port, "conversations:load")
        edited["threads"][0]["messages"][-2]["content"] = "Edited current user request."
        edited = bridge(port, "conversations:save", edited)["threads"][0]["messages"]
        release.set()
        result, _, visible = finish(port, token)
        assert result["phase"] == "cancelled" and visible == "" and len(calls["changed-prompt"]) == 1
        assert_saved(edited)

        held.clear()
        release.clear()
        token, saved, _ = start("changed-source")
        assert held.wait(5)
        path = profile / "local-providers.json"
        original_providers = path.read_bytes()
        providers = json.loads(original_providers)
        providers["sources"][0]["baseUrl"] = "http://127.0.0.1:39711/v1"
        put_private(path, json.dumps(providers).encode())
        release.set()
        result, _, visible = finish(port, token)
        assert result["phase"] == "failed" and "source changed" in result["error"] and visible == ""
        assert len(calls["changed-source"]) == 1
        assert_saved(saved)
        put_private(path, original_providers)

        held.clear()
        release.clear()
        _, before_crash, _ = start("crash-summary")
        assert held.wait(5)
        host.kill()
        assert host.wait(timeout=5) == -signal.SIGKILL
        release.set()
        assert len(calls["crash-summary"]) == 1

    with application(bundle, room / "reopened", profile) as (port, _):
        assert bridge(port, "conversations:load")["threads"][0]["messages"] == before_crash


if __name__ == "__main__":
    parser = ArgumentParser(description=__doc__)
    parser.add_argument("--package", type=Path, required=True)
    args = parser.parse_args()
    with TemporaryDirectory(prefix="antimatter-foreground-summary-") as room:
        verify(args.package.resolve(strict=True), Path(room))
    print("ELF summarized older Chat text before streaming, preserved the saved history and checked fallback, cancellation and source changes.")
