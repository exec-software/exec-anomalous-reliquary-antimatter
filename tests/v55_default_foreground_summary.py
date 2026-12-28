#!/usr/bin/env python3
"""Check implicit foreground text summaries and explicit overflow choices on private ELF sources."""

from argparse import ArgumentParser
from contextlib import contextmanager
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
import json
from pathlib import Path
import subprocess
from tempfile import TemporaryDirectory
from threading import Thread

from agent_tasks import application
from assistant_setup import DEFAULT_IDENTITY
from context_compaction import SYSTEM, conversation, text_tokens
from elf_package import HOST, bridge
from foreground_context_summary import ANSWER, FACT, PAGE, REPLY, WINDOW, finish
from hosted_chat import KEY, MODEL, tls_server
from hosted_foreground_summary import answer_stream, contents, document
from movie_media import private_dir, put_private
from movie_workbench import OWNER
from remote_desktop_view import chromium


LOCAL = "loopback"
HOSTED = "hosted-chat", "hosted-responses", "hosted-messages"
NO_PROFILE, NO_KEY = "bare-loopback", "no-key"
ROUTES = {
    LOCAL: ("openai-chat", "chat", "/chat/completions"),
    NO_PROFILE: ("openai-chat", "chat", "/chat/completions"),
    NO_KEY: ("openai-chat", "chat", "/chat/completions"),
    "hosted-chat": ("openai-chat", "chat", "/chat/completions"),
    "hosted-responses": ("openai-responses", "responses", "/responses"),
    "hosted-messages": ("anthropic-messages", "messages", "/messages"),
}
PAST = "Earlier visible fixture decision."
PRIVATE_ARGS, PRIVATE_RESULT = "HISTORIC-PRIVATE-ARGUMENT", "HISTORIC-PRIVATE-RESULT"
MAX_BARE = 8192


@contextmanager
def loopback(handler, source):
    with ThreadingHTTPServer((HOST, 0), handler) as server:
        server.fixture_source = source
        worker = Thread(target=server.serve_forever, daemon=True)
        worker.start()
        try:
            yield server.server_port
        finally:
            server.shutdown()
            worker.join(timeout=5)


def verify(bundle, room, browser=None, baseline=False):
    calls = {}
    active = [""]

    class PrivateProvider(BaseHTTPRequestHandler):
        def log_message(self, *_):
            pass

        def send_body(self, code, body, stream=False):
            payload = body if stream else json.dumps(body).encode()
            self.send_response(code)
            self.send_header("Content-Type", "text/event-stream" if stream else "application/json")
            self.send_header("Content-Length", str(len(payload)))
            self.end_headers()
            self.wfile.write(payload)

        def do_POST(self):
            local = getattr(self.server, "fixture_source", None)
            source = local or self.path.split("/")[1]
            _, native, path = ROUTES[source]
            assert self.path == (f"/v1{path}" if local else f"/{source}/v1{path}")
            bearer = f"Bearer {KEY}" if source in HOSTED[:2] else None
            assert self.headers.get("Authorization") == bearer
            assert self.headers.get("x-api-key") == (KEY if source == "hosted-messages" else None)
            request = json.loads(self.rfile.read(int(self.headers["Content-Length"])))
            summary = not request["stream"]
            key = "input" if native == "responses" else "messages"
            reply = request["max_output_tokens" if native == "responses" else "max_tokens"]
            if native == "responses":
                assert request["store"] is False
            if source == NO_PROFILE:
                assert reply == (256 if summary else MAX_BARE // 4)
            else:
                assert reply == REPLY
            assert request["model"] == MODEL
            calls.setdefault(active[0], []).append(request)
            estimate = sum(text_tokens(contents(row)) + 4 for row in request[key])
            estimate += text_tokens(request.get("system"))
            if estimate + reply > (MAX_BARE if source == NO_PROFILE else WINDOW):
                self.send_body(400, {"error": {"message": "Synthetic context cap exceeded."}})
            elif summary:
                self.send_body(200, document(native, FACT, truncated=active[0] == "fallback"))
            else:
                self.send_body(200, answer_stream(native), stream=True)

    tls = private_dir(room / "tls")
    profile = private_dir(room / "profile")
    env = {"ANTIMATTER_CA_FILE": str(tls / "root.pem")}
    with (tls_server(tls, PrivateProvider) as (secure_port, names),
          loopback(PrivateProvider, LOCAL) as plain_port, loopback(PrivateProvider, NO_PROFILE) as bare_port,
          application(bundle, room / "app", profile, extra_env=env) as (port, _)):
        profiles = {}
        bridge(port, "providers:add", {"id": "unsupported-local", "name": "Unsupported", "kind": "openai-compatible",
            "protocol": "openai-responses", "baseUrl": f"http://{HOST}:{plain_port}/v1", "apiKey": "",
            "models": [{"id": MODEL, "name": MODEL}]}, status=422)
        for source, (protocol, native, _) in ROUTES.items():
            secure = source in HOSTED or source == NO_KEY
            kind = {"messages": "anthropic", "responses": "openai", "chat": "openai-compatible"}[native] if secure else "openai-compatible"
            base = f"https://localhost:{secure_port}/{source}/v1" if secure else f"http://{HOST}:{bare_port if source == NO_PROFILE else plain_port}/v1"
            model_name = "Fixture default Chat" if source == "hosted-chat" else source
            bridge(port, "providers:add", {"id": source, "name": source, "kind": kind,
                "protocol": protocol, "baseUrl": base, "apiKey": KEY if source in HOSTED else "",
                "models": [{"id": MODEL, "name": model_name, "contextWindow": MAX_BARE if source == NO_PROFILE else WINDOW}]})
            if source == NO_PROFILE:
                continue
            for mode in ("default", "summarize", "drop", "summarize-text"):
                settings = {"contextTokens": WINDOW, "maxOutputTokens": REPLY}
                if mode != "default":
                    settings["compaction"] = mode
                saved = bridge(port, "model-workloads:create", source, MODEL, {
                    "name": mode, "settings": settings,
                })
                row = next(item for item in saved["workloads"] if item["name"] == mode)
                assert row["settings"] == settings
                profiles[source, mode] = row["id"]
        assert bridge(port, "chat:renderer-ready", OWNER, PAGE)

        def start(source, case, mode="default", *, desktop=True, short=False, historical_card=False):
            active[0] = case
            if source != NO_PROFILE:
                bridge(port, "model-workloads:activate", source, MODEL, profiles[source, mode])
            prompt = "Current user request for " + case + "."
            history = (conversation(prompt, old="Short history.") if short else conversation(prompt))[:-1]
            history[2]["content"] = PAST + " " + history[2]["content"]
            submitted = [dict(row) for row in history]
            if historical_card:
                history[2]["meta"] = {"finishedAt": 2, "sourceName": "An older local source", "tools": [{
                    "activityId": "settled-read", "callId": "old-read", "requestId": history[2]["id"],
                    "serverId": "antimatter.workspace", "toolName": "read_file", "tier": "read", "status": "done",
                    "args": PRIVATE_ARGS, "result": PRIVATE_RESULT,
                }]}
            placeholder = {"id": case, "role": "assistant", "content": "", "meta": {"chunks": 0, "createdAt": 1}}
            thread = {"id": case, "title": case, "createdAt": 1, "messages": history + [placeholder]}
            bridge(port, "conversations:save", {"version": 1, "threads": [thread], "activeThreadId": case})
            saved = bridge(port, "conversations:load")["threads"][0]["messages"]
            token = bridge(port, "chat:stream", {"providerId": source, "model": MODEL, "threadId": case,
                "messages": submitted, "requestId": case, "responseMessageId": case, "useTools": False},
                *((OWNER, PAGE) if desktop else ()))
            state, reports, text = finish(port, token)
            actual = bridge(port, "conversations:load")["threads"][0]["messages"]
            assert actual[:-1] == saved[:-1] and all(FACT not in row["content"] for row in actual)
            for body in calls[case]:
                assert all(value not in json.dumps(body) for value in (PRIVATE_ARGS, PRIVATE_RESULT))
            return state, reports, text

        def check_summary(source, case, mode="default", *, fallback=False, historical_card=False):
            state, reports, text = start(source, case, mode, historical_card=historical_card)
            if baseline:
                (request,) = calls[case]
                assert request["stream"] and state["phase"] == "failed" and "HTTP 400" in state["error"], state
                return
            assert state["phase"] == "complete" and text == ANSWER, state
            aux, main = calls[case]
            key = "input" if ROUTES[source][1] == "responses" else "messages"
            assert aux["stream"] is False and "tools" not in aux and PAST in contents(aux[key][0])
            assert DEFAULT_IDENTITY not in contents(aux[key][0]) and "system" not in aux
            identity = main["system"] if source == "hosted-messages" else contents(main[key][0])
            assert identity == DEFAULT_IDENTITY + "\n\n" + SYSTEM
            assert main["stream"] is True and "Current user request for " + case in contents(main[key][-1])
            assert (FACT in json.dumps(main)) is not fallback
            if fallback:
                assert "earlier messages were omitted" in json.dumps(main)
            assert reports[0]["summarized"] is not fallback and reports[0]["overflowTokens"] == 0 and reports[0]["compacted"] > 0

        for source in (LOCAL, *HOSTED, NO_PROFILE):
            check_summary(source, "default-" + source, historical_card=source == "hosted-chat")
        if baseline:
            return
        for source in (LOCAL, *HOSTED):
            case = "keep-" + source
            state, reports, _ = start(source, case, "summarize")
            (main,) = calls[case]
            assert state["phase"] == "failed" and main["stream"] and reports[0]["compacted"] == 0

        for source, case, flags in ((NO_KEY, "keyless", {}), ("hosted-chat", "browser-only", {"desktop": False})):
            state, reports, _ = start(source, case, **flags)
            (main,) = calls[case]
            assert state["phase"] == "failed" and main["stream"] and reports[0]["compacted"] == 0
        state, reports, _ = start("hosted-chat", "short", short=True)
        (main,) = calls["short"]
        assert state["phase"] == "complete" and main["stream"] and reports[0]["compacted"] == 0
        store = profile / "model-profiles.json"
        saved_profiles = store.read_bytes()
        put_private(store, b'{"version":2,"models":false}')
        state, reports, _ = start(NO_PROFILE, "unreadable-settings")
        (main,) = calls["unreadable-settings"]
        assert state["phase"] == "failed" and main["stream"] and reports[0]["compacted"] == 0
        put_private(store, saved_profiles)
        state, reports, _ = start(LOCAL, "drop", "drop")
        (main,) = calls["drop"]
        assert state["phase"] == "complete" and main["stream"] and reports[0]["compacted"] > 0 and not reports[0]["summarized"]
        check_summary("hosted-responses", "explicit", "summarize-text")
        check_summary("hosted-messages", "fallback", fallback=True)
        assert names and set(names) == {"localhost"}

        if browser:
            bridge(port, "setup:complete")
            bridge(port, "model-workloads:activate", "hosted-chat", MODEL, profiles["hosted-chat", "default"])
            with chromium(room, browser) as debugger:
                script = Path(__file__).with_suffix(".mjs")
                subprocess.run(["node", script, debugger, f"http://{HOST}:{port}/", OWNER,
                                profiles["hosted-chat", "default"]], check=True, timeout=65)
            workloads = bridge(port, "model-workloads:list", "hosted-chat", MODEL)["workloads"]
            (saved,) = [row for row in workloads if row["id"] == profiles["hosted-chat", "default"]]
            assert saved["settings"]["instructions"] == "An unrelated edit preserves the default."
            assert "compaction" not in saved["settings"]
            (explicit,) = [row for row in workloads if row["id"] == profiles["hosted-chat", "summarize"]]
            assert explicit["settings"]["compaction"] == "summarize"
            (copied,) = [row for row in workloads if row["name"] == "default copy"]
            assert copied["settings"]["compaction"] == "summarize"


if __name__ == "__main__":
    parser = ArgumentParser(description=__doc__)
    parser.add_argument("--package", type=Path, required=True)
    parser.add_argument("--browser")
    parser.add_argument("--baseline", action="store_true")
    args = parser.parse_args()
    with TemporaryDirectory(prefix="am-v55-default-summary-") as root:
        verify(args.package.resolve(), Path(root), args.browser, args.baseline)
    print("The previous app made one oversized request for the unset default." if args.baseline else
          "Unset desktop summaries passed for loopback and three private TLS protocols, with ordinary controls and safe fallback.")
