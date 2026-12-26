#!/usr/bin/env python3
"""Verify opted-in hosted conversation summarization using private TLS and the packaged ELF."""

from argparse import ArgumentParser
from contextlib import suppress
from http.server import BaseHTTPRequestHandler
import json
from pathlib import Path
import signal
from ssl import SSLEOFError
from tempfile import TemporaryDirectory
from threading import Event

from agent_tasks import application
from chat_coordination_tools import wire_outputs
from chat_thinking_retries import named_events, response_event
from context_compaction import conversation, text_tokens
from elf_package import bridge
from foreground_context_summary import ANSWER, FACT, PAGE, REPLY, WINDOW, finish
from hosted_chat import MODEL, ROTATED, tls_server
from movie_media import private_dir
from movie_workbench import OWNER


ENDPOINTS = {
    "chat": ("openai-chat", "/chat/v1/chat/completions", "messages", "max_tokens"),
    "responses": ("openai-responses", "/responses/v1/responses", "input", "max_output_tokens"),
    "messages": ("anthropic-messages", "/messages/v1/messages", "messages", "max_tokens"),
}
KINDS = {"chat": "openai-compatible", "responses": "openai", "messages": "anthropic"}
PROFILE_INSTRUCTIONS = "Apply this private fixture profile to the main turn."
OLDER = "Earlier-only TLS decision fixture."
TOOL_ID, TOOL_NAME = "fixture-denied", "fixture_unavailable"


def key(name):
    return "synthetic-foreground-" + name


def contents(row):
    content = row.get("content") or ""
    return content if isinstance(content, str) else "\n".join(
        block["text"] for block in content if block.get("type") == "text"
    )


def document(name, text, *, tool=False, truncated=False):
    if name == "responses":
        output = {"type": "function_call", "id": TOOL_ID, "call_id": TOOL_ID,
                  "name": TOOL_NAME, "arguments": "{}"} if tool else {
                      "type": "message", "role": "assistant",
                      "content": [{"type": "output_text", "text": text}],
                  }
        return {"status": "incomplete" if truncated else "completed", "output": [output]}
    if name == "messages":
        block = {"type": "tool_use", "id": TOOL_ID, "name": TOOL_NAME, "input": {}} if tool else {
            "type": "text", "text": text,
        }
        return {"type": "message", "role": "assistant", "content": [block],
                "stop_reason": "tool_use" if tool else ("max_tokens" if truncated else "end_turn")}
    message = {"tool_calls": [{"id": TOOL_ID, "type": "function",
                               "function": {"name": TOOL_NAME, "arguments": "{}"}}]} if tool else {"content": text}
    return {"choices": [{"message": message, "finish_reason": "tool_calls" if tool else ("length" if truncated else "stop")}]}


def answer_stream(name):
    if name == "responses":
        completed = document(name, ANSWER)
        return response_event("response.output_text.delta", delta=ANSWER) + response_event("response.completed", response=completed)
    if name == "messages":
        return named_events([
            {"type": "message_start", "message": {"type": "message", "role": "assistant", "content": []}},
            {"type": "content_block_start", "index": 0, "content_block": {"type": "text", "text": ""}},
            {"type": "content_block_delta", "index": 0, "delta": {"type": "text_delta", "text": ANSWER}},
            {"type": "content_block_stop", "index": 0},
            {"type": "message_delta", "delta": {"stop_reason": "end_turn"}},
            {"type": "message_stop"},
        ])[1]
    packet = {"choices": [{"delta": {"content": ANSWER}, "finish_reason": "stop"}]}
    return b"data: " + json.dumps(packet).encode() + b"\n\ndata: [DONE]\n\n"


def verify(bundle, room, baseline=False):
    phase, calls = [None], {}
    held, release = Event(), Event()

    class PrivateModel(BaseHTTPRequestHandler):
        def log_message(self, *_args):
            pass

        def send_body(self, status, kind, raw):
            with suppress(BrokenPipeError, ConnectionResetError, SSLEOFError):
                self.send_response(status)
                self.send_header("Content-Type", kind)
                self.send_header("Content-Length", str(len(raw)))
                self.end_headers()
                self.wfile.write(raw)

        def send_document(self, status, response):
            self.send_body(status, "application/json", json.dumps(response).encode())

        def do_POST(self):
            name, case = phase[0]
            _, path, messages, reply = ENDPOINTS[name]
            assert self.path == path
            if name == "messages":
                assert self.headers.get("x-api-key") == key(name) and "Authorization" not in self.headers
                assert self.headers.get("anthropic-version") == "2023-06-01"
            else:
                assert self.headers.get("Authorization") == f"Bearer {key(name)}"
                assert "x-api-key" not in self.headers
            request = json.loads(self.rfile.read(int(self.headers["Content-Length"])))
            assert request["model"] == MODEL and request[reply] == REPLY
            assert name != "responses" or request["store"] is False
            rounds = calls.setdefault(case, [])
            rounds.append(request)
            summary = request["stream"] is False
            if name == "messages" and not summary:
                roles = [row["role"] for row in request[messages]]
                assert all(left != right for left, right in zip(roles, roles[1:])), roles
            if summary and case in {"rotate-responses", "cancel-messages", "restart-chat"}:
                held.set()
                assert release.wait(10)
            estimate = sum(text_tokens(contents(row)) + 4 for row in request[messages])
            estimate += text_tokens(request.get("system")) + text_tokens(request.get("instructions"))
            if estimate + request[reply] > WINDOW:
                self.send_document(400, {"error": {"message": "Synthetic context cap exceeded."}})
                return
            if summary:
                self.send_document(200, document(name, FACT, truncated=case == "bad-messages"))
            elif case.startswith("positive-") and len(rounds) == 2:
                self.send_document(200, document(name, "", tool=True))
            else:
                self.send_body(200, "text/event-stream", answer_stream(name))

    tls = private_dir(room / "tls")
    profile = private_dir(room / "profile")
    env = {"ANTIMATTER_CA_FILE": str(tls / "root.pem")}
    with (tls_server(tls, PrivateModel) as (https, names),
          application(bundle, room / "app", profile, extra_env=env) as (port, host)):
        saved_profiles = {}
        for name, (protocol, _, _, _) in ENDPOINTS.items():
            source = "fixture-" + name
            bridge(port, "providers:add", {"id": source, "name": source, "kind": KINDS[name],
                "protocol": protocol, "baseUrl": f"https://localhost:{https}/{name}/v1", "apiKey": key(name),
                "models": [{"id": MODEL, "name": MODEL, "contextWindow": WINDOW}]})
            profiles = bridge(port, "model-workloads:create", source, MODEL, {
                "name": name, "settings": {"compaction": "summarize-text", "contextTokens": WINDOW,
                                           "maxOutputTokens": REPLY, "instructions": PROFILE_INSTRUCTIONS},
            })
            saved_profiles[name] = profiles["defaultId"]
        assert bridge(port, "chat:renderer-ready", OWNER, PAGE)

        def start(name, case, tools=True, *, desktop=True):
            phase[0] = name, case
            source = "fixture-" + name
            bridge(port, "model-workloads:activate", source, MODEL, saved_profiles[name])
            prompt = "Current user request for " + case + "."
            history = conversation(prompt)[:-1]
            history[2]["content"] = OLDER + " " + history[2]["content"]
            placeholder = {"id": case, "role": "assistant", "content": "", "meta": {"chunks": 0, "createdAt": 1}}
            thread = {"id": case, "title": case, "createdAt": 1, "messages": history + [placeholder]}
            bridge(port, "conversations:save", {"version": 1, "threads": [thread], "activeThreadId": case})
            saved = bridge(port, "conversations:load")["threads"][0]["messages"]
            payload = {"providerId": source, "model": MODEL, "threadId": case, "messages": history, "requestId": case,
                       "responseMessageId": case, "useTools": tools, "maxTokens": REPLY}
            token = bridge(port, "chat:stream", payload, *((OWNER, PAGE) if desktop else ()))
            return token, saved, prompt

        def check_saved(saved):
            actual = bridge(port, "conversations:load")["threads"][0]["messages"]
            assert actual[:-1] == saved[:-1]
            assert all(FACT not in row["content"] for row in actual)

        for name, (protocol, _, wire, _) in ENDPOINTS.items():
            case = "positive-" + name
            token, saved, prompt = start(name, case)
            state, reports, visible = finish(port, token)
            check_saved(saved)
            if baseline:
                assert state["phase"] == "failed" and "HTTP 400" in state["error"], (name, state)
                first, = calls[case]
                assert first["stream"] is True and OLDER in json.dumps(first)
                continue
            assert state["phase"] == "complete" and visible == ANSWER, (name, state, len(calls.get(case, [])))
            aux, main, continued = calls[case]
            assert aux["stream"] is False and "tools" not in aux and "tool_choice" not in aux
            excerpt, = aux[wire]
            assert excerpt["role"] == "user" and "reference data" in contents(excerpt)
            assert PROFILE_INSTRUCTIONS not in json.dumps(aux) and OLDER in contents(excerpt)
            assert all(row["content"] not in contents(excerpt) for row in saved[:2])
            assert prompt not in contents(excerpt) and key(name) not in json.dumps(aux)
            assert main["stream"] is True and main["tools"] and main["tools"] == continued["tools"]
            assert main[wire][-1]["role"] == "user" and prompt in contents(main[wire][-1])
            assert PROFILE_INSTRUCTIONS in json.dumps(main) and OLDER not in json.dumps(main)
            assert FACT in json.dumps(main) and FACT in json.dumps(continued)
            native_calls, results = wire_outputs(protocol, continued)
            assert native_calls[TOOL_ID] == TOOL_NAME and TOOL_ID in results
            assert reports[0]["summarized"] and reports[0]["compacted"] > 0 and reports[0]["overflowTokens"] == 0

        if baseline:
            assert names and all(name == "localhost" for name in names)
            return

        token, saved, _ = start("messages", "bad-messages")
        state, reports, visible = finish(port, token)
        assert state["phase"] == "complete" and visible == ANSWER
        aux, main = calls["bad-messages"]
        assert aux["stream"] is False and main["stream"] is True and main["tools"]
        assert FACT not in json.dumps(main) and "earlier messages were omitted" in json.dumps(main)
        assert not reports[0]["summarized"] and reports[0]["overflowTokens"] == 0
        check_saved(saved)

        token, saved, _ = start("chat", "unowned", tools=False, desktop=False)
        state, _, _ = finish(port, token)
        main, = calls["unowned"]
        assert state["phase"] == "failed" and main["stream"] is True
        check_saved(saved)

        token, saved, _ = start("responses", "rotate-responses", tools=False)
        assert held.wait(5)
        bridge(port, "providers:credential-replace", {"id": "fixture-responses", "apiKey": ROTATED})
        release.set()
        state, _, visible = finish(port, token)
        assert state["phase"] == "failed" and "source changed" in state["error"] and visible == "", state
        assert len(calls["rotate-responses"]) == 1
        check_saved(saved)

        held.clear()
        release.clear()
        token, saved, _ = start("messages", "cancel-messages", tools=False)
        assert held.wait(5)
        assert bridge(port, "chat:cancel", token["id"], token["receipt"])
        release.set()
        state, _, visible = finish(port, token)
        assert state["phase"] == "cancelled" and visible == "" and len(calls["cancel-messages"]) == 1
        check_saved(saved)

        held.clear()
        release.clear()
        _, saved, _ = start("chat", "restart-chat", tools=False)
        assert held.wait(5)
        host.kill()
        assert host.wait(timeout=5) == -signal.SIGKILL
        release.set()
        assert len(calls["restart-chat"]) == 1
        assert names and all(name == "localhost" for name in names)

    with application(bundle, room / "reopened", profile, extra_env=env) as (port, _):
        assert bridge(port, "conversations:load")["threads"][0]["messages"] == saved


if __name__ == "__main__":
    parser = ArgumentParser(description=__doc__)
    parser.add_argument("--package", type=Path, required=True)
    parser.add_argument("--baseline", action="store_true")
    args = parser.parse_args()
    with TemporaryDirectory(prefix="antimatter-hosted-foreground-") as root:
        verify(args.package.resolve(strict=True), Path(root), args.baseline)
    if args.baseline:
        print("Verified the original hosted overflow on OpenAI Chat, OpenAI Responses, and Anthropic Messages.")
    else:
        print("Verified hosted Chat, Responses, and Messages summaries over private TLS, with native tool continuations, fallback, cancellation, credential rotation and restart.")
