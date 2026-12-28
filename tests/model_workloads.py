#!/usr/bin/env python3
"""Exercise durable default workload settings against a private loopback model."""

import argparse
from contextlib import contextmanager
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
import json
from pathlib import Path
import stat
import tempfile
from threading import Thread

from assistant_setup import DEFAULT, DEFAULT_IDENTITY, use_legacy_assistant
from elf_package import packaged_server, private_env
from local_chat import start_payload, wait_for_update
from memory_tools import Turn, call
from smoke import bridge, request as http_request, serve
from workspace_bridge import create_threads

MODEL = "qwen3-fixture"
QWEN4 = "qwen/Qwen4_35B-A3B"
QWEN4_EXCLUDED = ("qwen4-coder", "qwen4-instruct", "qwen4-non_thinking")


@contextmanager
def source(models=(MODEL,), *, stream=False):
    requests = []

    class Provider(BaseHTTPRequestHandler):
        def log_message(self, *_args):
            pass

        def document(self, document):
            payload = json.dumps(document).encode()
            self.send_response(200)
            self.send_header("Content-Type", "application/json")
            self.send_header("Content-Length", str(len(payload)))
            self.end_headers()
            self.wfile.write(payload)

        def do_GET(self):
            assert self.path == "/v1/models", self.path
            self.document({"data": [{"id": model, "name": "Qwen3 Fixture"} for model in models]})

        def do_POST(self):
            assert self.path == "/v1/chat/completions", self.path
            request = json.loads(self.rfile.read(int(self.headers["Content-Length"])))
            assert request["model"] in models, request
            requests.append(request)
            message = {"content": "Fixture reply."}
            finish = "stop"
            if request["messages"][-1]["content"] == "tool-cap":
                assert request["tools"], request
                message = {"tool_calls": [call("one", "recall", name="First"), call("two", "recall", name="Second")]}
                finish = "tool_calls"
            if stream:
                event = json.dumps({"choices": [{"delta": message, "finish_reason": finish}]})
                payload = f"data: {event}\n\ndata: [DONE]\n\n".encode()
                self.send_response(200)
                self.send_header("Content-Type", "text/event-stream")
                self.send_header("Content-Length", str(len(payload)))
                self.end_headers()
                self.wfile.write(payload)
                return
            self.document({"choices": [{"message": message, "finish_reason": finish}]})

    with ThreadingHTTPServer(("127.0.0.1", 0), Provider) as server:
        worker = Thread(target=server.serve_forever, daemon=True)
        worker.start()
        try:
            yield f"http://127.0.0.1:{server.server_port}/v1", requests
        finally:
            server.shutdown()
            worker.join(timeout=5)


def add_model(port, url, provider, kind, extra_models=(), *, execution=768):
    model = {"id": MODEL, "name": "Qwen3 Fixture", "contextWindow": 8192, "maxEvaluatedTokens": execution}
    return bridge(port, "providers:add", {
        "id": provider, "name": provider, "baseUrl": url, "apiKey": "", "kind": kind, "protocol": "openai-chat",
        "models": [model, *extra_models], "supportsStreaming": True,
    })


def check(root, package):
    profile = root / "profile"
    settings = profile / "model-profiles.json"
    env = private_env(root / "runtime") | {"ANTIMATTER_STATE_DIR": str(profile)}

    def service():
        return packaged_server(package, root, env) if package else serve(profile, env, ready_timeout=25)

    def resolve(port, provider="local-llama"):
        return bridge(port, "model-workloads:resolve", provider, MODEL)

    def save(port, patch, provider="local-llama", status=200):
        return bridge(port, "model-workloads:setDefaultSettings", provider, MODEL, patch, status=status)

    def list_profiles(port, provider="local-llama"):
        return bridge(port, "model-workloads:list", provider, MODEL)

    with source() as (url, requests):
        def turn(port, provider, name, cap=None):
            request = start_payload(provider, 'fixture-' + str(len(requests)), name, max_tokens=cap)
            request.update(threadId="primary", useTools=False)
            if cap is None:
                del request["maxTokens"]
            token = bridge(port, "chat:stream", request)
            result = wait_for_update(port, token, 0, lambda state: state["phase"] != "running")
            assert result["phase"] == "complete", result
            return requests[-1]

        with service() as port:
            create_threads(port, "primary")
            llama = add_model(port, url, "local-llama", "llama-cpp")
            ollama = add_model(port, url, "local-ollama", "ollama")
            add_model(port, "https://localhost:65534/v1", "hosted", "openai-compatible")
            assert bridge(port, "model-workloads:storeInfo") == {"path": str(settings)}
            baseline = resolve(port)
            assert baseline == {
                "modelId": MODEL, "thinkingLevel": "default", "instructions": "", "contextTokens": 768,
                "contextSource": "server", "maxEvaluatedTokens": 768, "maxOutputTokens": 192,
                "outputSource": "server", "maxToolCallsPerMessage": 32, "toolCallSource": "default", "compaction": "summarize",
            }, baseline
            assert list_profiles(port) == {"providerId": "local-llama", "modelId": MODEL, "defaultId": "", "workloads": []}
            assert not settings.exists()
            default_wire = turn(port, llama, "native default")
            assert default_wire == {"model": MODEL, "stream": True, "max_tokens": 192,
                                    "cache_prompt": True, "return_progress": True,
                                    "stream_options": {"include_usage": True}, "messages": [
                {"role": "system", "content": DEFAULT_IDENTITY},
                {"role": "user", "content": "native default"},
            ]}, default_wire

            # Four UTF-16 code points outside the BMP occupy eight code units.
            # 4 overhead + ceil(8/3.2) + 2 output - 1 final position = 8.
            tiny = add_model(port, url, "tiny", "llama-cpp", execution=8)
            # The identity alone exceeds this window. Never drop it silently.
            before = len(requests)
            probe = start_payload(tiny, "identity-overflow", "a", max_tokens=2)
            probe.update(threadId="primary", useTools=False)
            bridge(port, "chat:stream", probe, status=422)
            assert len(requests) == before
            use_legacy_assistant(port)
            assert turn(port, tiny, "🌕" * 4)["max_tokens"] == 2
            before = len(requests)
            excessive = start_payload(tiny, "tiny-overflow", "🌕" * 5, max_tokens=2)
            excessive.update(threadId="primary", useTools=False, maxEvaluatedTokens=65536)
            status, body = http_request(port, "POST", "/api/bridge", {
                "Origin": f"http://127.0.0.1:{port}", "Content-Type": "application/json",
            }, json.dumps({"channel": "chat:stream", "args": [excessive]}))
            assert status == 422 and b"context_length_exceeded" in body and b"8-token" in body, (status, body)
            assert len(requests) == before
            bridge(port, "setup:assistant", DEFAULT)

            for invalid in ([], {"maxOutputTokens": "200"}, {"instructions": "\x00"}, {"thinkingLevel": "max"},
                            {"compaction": "auto"}, {"runtimeProfileId": "runtime"}, {"nodes": ["localhost:0"]}):
                save(port, invalid, status=422)
            save(port, {"thinkingLevel": "unknown"}, "hosted", status=422)
            bridge(port, "model-workloads:resolve", "local-llama", "unknown", status=422)
            assert not settings.exists()
            before_defaults = len(requests)
            hosted = save(port, {"instructions": "Hosted defaults.", "maxOutputTokens": 235}, "hosted")
            assert hosted["instructions"] == "Hosted defaults." and hosted["maxOutputTokens"] == 235
            assert hosted == resolve(port, "hosted") and len(requests) == before_defaults
            save(port, None, "hosted")

            save(port, {"thinkingLevel": "default", "instructions": "", "contextTokens": 0,
                        "maxOutputTokens": 0, "maxToolCallsPerMessage": 0})
            assert resolve(port) == baseline
            wire = turn(port, llama, "stored defaults")
            assert set(wire) == set(default_wire) and wire["max_tokens"] == default_wire["max_tokens"], wire

            updated = save(port, {"instructions": "Standing fixture.\r\nKeep examples small.", "contextTokens": 1200,
                                  "maxOutputTokens": 640.9, "maxToolCallsPerMessage": 1, "compaction": "drop"})
            assert updated["maxOutputTokens"] == 640 and updated["maxToolCallsPerMessage"] == 1, updated
            assert updated["compaction"] == "drop" and updated["contextSource"] == "server", updated
            saved = save(port, {"thinkingLevel": "off"})
            assert saved == {**updated, "thinkingLevel": "off"}, saved
            # The model only has 128 tokens left for input at this output limit.
            # Exercise the same workload with and without the profile brief.
            wire = turn(port, llama, "off", cap=320)
            assert wire["messages"] == [{"role": "system", "content": DEFAULT_IDENTITY + "\n\nStanding fixture.\nKeep examples small."},
                                        {"role": "user", "content": "off"}], wire
            use_legacy_assistant(port)
            wire = turn(port, llama, "off")
            assert wire["messages"] == [{"role": "system", "content": "Standing fixture.\nKeep examples small."},
                                        {"role": "user", "content": "off"}], wire
            assert wire["max_tokens"] == 640 and wire["reasoning_budget_tokens"] == 0, wire
            assert wire["reasoning_effort"] == "none" and wire["chat_template_kwargs"] == {"enable_thinking": False}, wire
            assert stat.S_IMODE(settings.stat().st_mode) == 0o600
            slot = "local-llama::" + MODEL
            persisted = json.loads(settings.read_text())
            record = persisted["models"][slot]
            assert persisted == {"version": 2, "models": {slot: record}}, persisted
            assert record == {"defaultId": "default", "workloads": {"default": list_profiles(port)["workloads"][0]}}

            other = turn(port, ollama, "independent model/source key")
            assert set(other) == set(default_wire) - {"return_progress"} and other["max_tokens"] == 192, other
            assert other["cache_prompt"] is True and other["stream_options"] == {"include_usage": True}, other
            save(port, {"thinkingLevel": "low", "contextTokens": 300}, "local-ollama")
            other = turn(port, ollama, "ollama control")
            assert other["max_tokens"] == 75 and other["reasoning_effort"] == "low", other
            assert "chat_template_kwargs" not in other, other

            save(port, {"thinkingLevel": "high"})
            wire = turn(port, llama, "explicit lower cap", cap=100)
            assert wire["max_tokens"] == 100 and wire["reasoning_budget_tokens"] == 99, wire
            assert wire["chat_template_kwargs"] == {"enable_thinking": True}, wire

            before = len(requests)
            bridge(port, "prompt-library:reinterpret", {
                "providerId": "local-llama", "modelId": MODEL, "text": "Rewrite fixture {{field}}.",
            }, status=422)
            assert len(requests) == before
            roomy = add_model(port, url, "roomy", "llama-cpp", execution=8192)
            bridge(port, "setup:assistant", DEFAULT)
            save(port, {"maxOutputTokens": 640, "thinkingLevel": "high", "instructions": "Standing fixture.",
                        "maxToolCallsPerMessage": 1}, "roomy")
            assert bridge(port, "prompt-library:reinterpret", {
                "providerId": "roomy", "modelId": MODEL, "text": "Rewrite fixture {{field}}.",
            }) == {"text": "Fixture reply."}
            wire = requests[-1]
            assert wire["max_tokens"] == 640 and wire["stream"] is False, wire
            assert "reasoning_budget_tokens" not in wire and "Standing fixture." not in wire["messages"][0]["content"], wire
            assert "Preserve every {{field}} placeholder" in wire["messages"][0]["content"], wire
            assert "Atoma" not in json.dumps(wire), wire

            bridge(port, "memory:settings", {"enabled": True})
            round_trip = Turn(port, roomy, "tool-cap")
            failure = round_trip.finish("failed")
            assert "Memory call limit" in failure["error"] and not round_trip.activities(), failure
            use_legacy_assistant(port)

        with service() as port:
            assert resolve(port)["thinkingLevel"] == "high"
            assert resolve(port, "local-ollama")["thinkingLevel"] == "low"
            assert turn(port, llama, "after restart")["reasoning_budget_tokens"] == 639
            assert save(port, None) == baseline
            assert list_profiles(port)["workloads"] == []
            assert resolve(port, "local-ollama")["thinkingLevel"] == "low"

        legacy = {"version": 1, "overrides": {
            slot: {"thinkingLevel": "off", "maxOutputTokens": 512.9, "instructions": "Legacy brief.", "compaction": "drop"},
        }}
        settings.write_text(json.dumps(legacy))
        with service() as port:
            assert resolve(port)["maxOutputTokens"] == 512
            assert list_profiles(port)["workloads"][0]["name"] == "Default"
            assert json.loads(settings.read_text()) == legacy
            assert save(port, {"thinkingLevel": "low"})["instructions"] == "Legacy brief."
            upgraded = json.loads(settings.read_text())
            assert upgraded["version"] == 2
            record = upgraded["models"][slot]
            record["workloads"]["coding"] = {"id": "coding", "name": "Coding", "description": "", "settings": {"nodes": ["localhost:9999"]}}
            settings.write_text(json.dumps(upgraded))
            assert save(port, None) == baseline
            remaining = {entry["id"]: entry for entry in list_profiles(port)["workloads"]}
            assert remaining["default"]["settings"] == {}
            assert remaining["coding"] == record["workloads"]["coding"]

            settings.chmod(0o644)
            before = len(requests)
            bridge(port, "model-workloads:resolve", "local-llama", MODEL, status=422)
            save(port, {"thinkingLevel": "low"}, status=422)
            assert len(requests) == before


def check_qwen4(root, package):
    root.mkdir()
    profile = root / "profile"
    env = private_env(root / "runtime") | {"ANTIMATTER_STATE_DIR": str(profile)}
    owned = packaged_server(package, root, env) if package else serve(profile, env, ready_timeout=25)
    models = (QWEN4, *QWEN4_EXCLUDED, MODEL)
    with source(models, stream=True) as (url, requests), owned as port:
        create_threads(port, "primary")

        def register(identifier, kind, model_ids=(QWEN4,), **metadata):
            return bridge(port, "providers:add", {
                "id": identifier, "name": identifier, "baseUrl": url, "apiKey": "", "kind": kind,
                "protocol": "openai-chat", "supportsStreaming": True,
                "models": [{"id": model, "name": model, **metadata} for model in model_ids],
            })

        def window(provider, model=QWEN4, **patch):
            if patch:
                result = bridge(port, "model-workloads:setDefaultSettings", provider["id"], model, patch)
            else:
                result = bridge(port, "model-workloads:resolve", provider["id"], model)
            return result["contextTokens"], result["contextSource"]

        def turn(provider, model=QWEN4, history=None, override=None, **settings):
            if settings:
                window(provider, model, **settings)
            request = start_payload(provider, f"qwen4-{len(requests)}", "Synthetic Qwen4 proof.", max_tokens=2048)
            request.update(threadId="primary", model=model, useTools=False)
            if override is not None:
                request["thinkingLevel"] = override
            if history:
                request["messages"] = history
            token = bridge(port, "chat:stream", request)
            result = wait_for_update(port, token, 0, lambda state: state["phase"] != "running")
            assert result["phase"] == "complete", result
            report = result["contextReports"][-1]
            assert report["modelId"] == model
            return requests[-1], (report["contextTokens"], report["contextSource"])

        llama = register("qwen4-llama", "llama-cpp", models)
        assert window(llama) == (1_048_576, "known")
        assert window(llama, MODEL) == (131_072, "known")
        default, context = turn(llama)
        assert context == (1_048_576, "known") and "chat_template_kwargs" not in default
        history = [{"id": str(index), "role": role, "content": content} for index, (role, content) in enumerate([
            ("user", "Opening"), ("assistant", "Acknowledged"),
            ("user", "Long older turn " * 3600), ("assistant", "Older reply"),
            ("user", "Current question"),
        ])]
        extended, _ = turn(llama, history=history, compaction="drop")
        assert [message["content"] for message in extended["messages"]] == [DEFAULT_IDENTITY, *(message["content"] for message in history)]
        thinking, context = turn(llama, thinkingLevel="high")
        assert context == (1_048_576, "known")
        assert "reasoning_budget_tokens" not in thinking
        assert thinking["chat_template_kwargs"] == {"reasoning_effort": "high", "enable_thinking": True}
        for selection, expected in [("ultra", "xhigh"), ("medium", "high"), ("default", "high"), (None, "high")]:
            changed, _ = turn(llama, override=selection)
            assert changed["chat_template_kwargs"] == {"reasoning_effort": expected, "enable_thinking": True}
            assert changed["max_tokens"] == 2048
        no_thinking, _ = turn(llama, thinkingLevel="off")
        assert "reasoning_budget_tokens" not in no_thinking and "reasoning_effort" not in no_thinking
        assert no_thinking["chat_template_kwargs"] == {"reasoning_effort": "off", "enable_thinking": False}
        for excluded in QWEN4_EXCLUDED:
            wire, _ = turn(llama, excluded, thinkingLevel="high")
            assert "reasoning_budget_tokens" not in wire and "chat_template_kwargs" not in wire

        reported = register("qwen4-reported", "llama-cpp", contextWindow=65_536)
        assert window(reported) == (65_536, "server")
        assert window(reported, contextTokens=262_144) == (65_536, "server")
        _, context = turn(reported)
        assert context == (65_536, "server")
        assert window(reported, contextTokens=16_384) == (16_384, "override")
        capped = register("qwen4-execution-cap", "llama-cpp", maxEvaluatedTokens=10_240)
        assert window(capped) == (10_240, "server")
        shortened, context = turn(capped, history=history, compaction="drop")
        assert context == (10_240, "server")
        assert all(message["content"] != history[2]["content"] for message in shortened["messages"])
        assert shortened["messages"][0] == {"role": "system", "content": DEFAULT_IDENTITY}
        assert shortened["messages"][-1]["content"] == history[-1]["content"]

        ollama = register("qwen4-ollama", "ollama")
        wire, _ = turn(ollama, thinkingLevel="low")
        assert wire["reasoning_effort"] == "low" and "chat_template_kwargs" not in wire
        beholdd = register("qwen4-beholdd", "beholdd")
        wire, _ = turn(beholdd, thinkingLevel="high")
        assert "reasoning_budget_tokens" not in wire and "chat_template_kwargs" not in wire


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--package", type=Path)
    options = parser.parse_args()
    with tempfile.TemporaryDirectory(prefix="antimatter-workloads-") as temporary:
        check(Path(temporary), options.package.resolve() if options.package else None)
        check_qwen4(Path(temporary) / "qwen4", options.package.resolve() if options.package else None)
    print("Default workload persistence, isolation, inference, Memory caps, and Qwen4 context and thinking passed.")
