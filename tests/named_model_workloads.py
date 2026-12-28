#!/usr/bin/env python3
"""Verify named model profiles against private loopback Chat and TLS fixtures."""

import argparse
from http.server import BaseHTTPRequestHandler
import json
from pathlib import Path
import stat
import tempfile

from assistant_setup import DEFAULT_IDENTITY
from elf_package import packaged_server, private_env
from hosted_chat import KEY, tls_server
from local_chat import start_payload, wait_for_update
from model_workloads import MODEL, add_model, source
from smoke import bridge, serve
from workspace_bridge import create_threads

OTHER_MODEL = "qwen3-fixture-other"
EXPECTED_NODES = ["127.0.0.1:9", "fixture.invalid:443", "[::1]:65535"]
MESSAGES_KEY = "fixture-messages-workload-key"


def system(instructions=""):
    return {"role": "system", "content": DEFAULT_IDENTITY + ("\n\n" + instructions if instructions else "")}


def check(root, package):
    profile = root / "profile"
    path = profile / "model-profiles.json"
    env = private_env(root / "runtime") | {"ANTIMATTER_STATE_DIR": str(profile), "ANTIMATTER_CA_FILE": str(root / "root.pem")}
    hosted_requests = []
    native_requests = {}

    class PrivateTLS(BaseHTTPRequestHandler):
        def log_message(self, *_args):
            pass

        def do_POST(self):
            body = json.loads(self.rfile.read(int(self.headers["Content-Length"])))
            if self.path == "/v1/messages":
                assert self.headers.get("x-api-key") == MESSAGES_KEY and self.headers.get("Authorization") is None
                native_requests[self.path] = body
                reply = {"type": "message", "role": "assistant", "stop_reason": "end_turn",
                         "content": [{"type": "text", "text": "Private TLS Messages reply"}]}
            elif self.path == "/v1/responses":
                assert self.headers.get("Authorization") == f"Bearer {KEY}"
                native_requests[self.path] = body
                reply = {"status": "completed", "output": [{"type": "message", "role": "assistant",
                         "content": [{"type": "output_text", "text": "Private TLS Responses reply"}]}]}
            else:
                assert self.path == "/v1/chat/completions" and self.headers.get("Authorization") == f"Bearer {KEY}"
                hosted_requests.append(body)
                reply = {"choices": [{"message": {"content": "Private TLS reply"}, "finish_reason": "stop"}]}
            payload = json.dumps(reply).encode()
            self.send_response(200)
            self.send_header("Content-Type", "application/json")
            self.send_header("Content-Length", str(len(payload)))
            self.end_headers()
            self.wfile.write(payload)

    def service():
        return packaged_server(package, root, env) if package else serve(profile, env, ready_timeout=25)

    def workloads(port, action, *args, status=200, provider="local-llama", model=MODEL):
        return bridge(port, "model-workloads:" + action, provider, model, *args, status=status)

    sequence = 0

    def turn(port, provider, model, name, **fields):
        nonlocal sequence
        sequence += 1
        payload = start_payload(provider, f"workload-turn-{sequence}", name, max_tokens=4096)
        payload.update(model=model, threadId="primary", useTools=False, **fields)
        token = bridge(port, "chat:stream", payload)
        result = wait_for_update(port, token, 0, lambda state: state["phase"] != "running")
        assert result["phase"] == "complete", result
        return result

    def selected(port, key=None):
        choice = {"providerId": "local-llama", "modelId": MODEL}
        if key is not None:
            choice["workloadId"] = key
        assert bridge(port, "model:get") == choice

    with source((MODEL, OTHER_MODEL)) as (url, requests), tls_server(root, PrivateTLS) as (private_port, _):
        with service() as port:
            create_threads(port, "primary")
            local = add_model(port, url, "local-llama", "llama-cpp", [{"id": OTHER_MODEL, "name": "Other model"}], execution=8192)
            alias = add_model(port, url, "local-ollama", "ollama")
            hosted = bridge(port, "providers:add", {
                "id": "private-tls", "name": "Private test", "baseUrl": f"https://localhost:{private_port}/v1",
                "apiKey": KEY, "kind": "openai-compatible", "protocol": "openai-chat",
                "models": [{"id": MODEL, "name": "Fixture TLS"}],
            })
            assert not path.exists()
            # The first profile becomes the default. A second profile has independent settings.
            first = workloads(port, "create", {"name": " Standard ", "settings": {
                "instructions": "Usual prompt.", "maxOutputTokens": 280, "thinkingLevel": "off",
                "nodes": [*EXPECTED_NODES, EXPECTED_NODES[0]],
            }})
            standard = first["defaultId"]
            assert first["workloads"][0]["name"] == "Standard" and first["workloads"][0]["id"] == standard
            assert first["workloads"][0]["settings"]["nodes"] == EXPECTED_NODES
            second = workloads(port, "create", {"name": "Code review", "description": "Careful fixtures.",
                                               "settings": {"instructions": "  Review fixture.  ", "contextTokens": 512, "maxOutputTokens": 96, "thinkingLevel": "high"}})
            assert second["defaultId"] == standard
            code = next(item["id"] for item in second["workloads"] if item["name"] == "Code review")
            assert stat.S_IMODE(path.stat().st_mode) == 0o600
            for invalid in ({"name": "\x00"}, {"name": "two\nlines"}, {"name": "x" * 61},
                            {"name": "Unsafe", "runtimeProfileId": "runtime"}):
                workloads(port, "create", invalid, status=422)
            saved_bytes = path.read_bytes()
            for invalid in (None, "fixture.invalid:9191", [16], ["https://fixture.invalid:1"], ["::1:9"],
                            ["fixture.invalid:1/extra"], ["fixture.invalid:0"], ["fixture.invalid:65536"],
                            ["fixture.invalid:9\n"], ["fixture.invalid:9"] * 17):
                workloads(port, "update", standard, {"settings": {"nodes": invalid}}, status=422)
                assert path.read_bytes() == saved_bytes
            workloads(port, "activate", code, status=422, provider="private-tls")
            workloads(port, "activate", code, status=422, provider="local-ollama")
            bridge(port, "model:set", "local-llama", OTHER_MODEL, code, status=422)

            assert workloads(port, "activate", code)["workloadId"] == code
            selected(port, code)
            assert workloads(port, "resolve")["thinkingLevel"] == "off"
            settings = workloads(port, "resolve", code)
            assert settings["thinkingLevel"] == "high"
            assert settings["contextTokens"] == 512 and settings["contextSource"] == "override"
            result = turn(port, local, MODEL, "Named turn.", workloadId=standard)
            wire = requests[-1]
            assert wire["messages"][0] == system("Review fixture.")
            assert wire["max_tokens"] == 96 and wire["reasoning_budget_tokens"] == 95
            assert wire["chat_template_kwargs"] == {"enable_thinking": True}
            assert "nodes" not in wire
            assert result["contextReports"] == [{
                "runId": f"workload-turn-{sequence}", "modelId": MODEL, "contextTokens": 512,
                "contextSource": "override", "maxOutputTokens": 96, "budgetTokens": 374,
                "estimatedTokens": 180, "overflowTokens": 0, "compacted": 0,
                "summarized": False, "minimumRecentMet": True,
            }], result["contextReports"]

            assert workloads(port, "setThinking", code, "low")["thinkingLevel"] == "low"
            assert workloads(port, "resolve", code)["instructions"] == "Review fixture."
            assert workloads(port, "resolve")["thinkingLevel"] == "off"
            workloads(port, "setDefaultSettings", {"maxOutputTokens": 225})
            assert workloads(port, "resolve", code)["maxOutputTokens"] == 96
            edited = workloads(port, "update", code, {"name": "Code synthesis", "description": " Detailed \r\n review ",
                                                      "settings": {"instructions": "New brief.", "thinkingLevel": "medium"}})
            item = next(row for row in edited["workloads"] if row["id"] == code)
            assert item["name"] == "Code synthesis" and item["description"] == "Detailed \n review"
            assert "maxOutputTokens" not in item["settings"] and "contextTokens" not in item["settings"]
            workloads(port, "update", code, {"settings": {"instructions": "New brief.", "maxOutputTokens": 181, "thinkingLevel": "medium"}})
            turn(port, local, OTHER_MODEL, "Different model.")
            assert requests[-1]["max_tokens"] == 4096 and "reasoning_effort" not in requests[-1]
            assert requests[-1]["messages"] == [system(), {"role": "user", "content": "Different model."}]
            turn(port, alias, MODEL, "Different source.")
            assert requests[-1]["max_tokens"] == 192 and "reasoning_effort" not in requests[-1]
            turn(port, hosted, MODEL, "Private hosted request.")
            assert hosted_requests == [{"model": MODEL, "stream": True, "max_tokens": 4096, "messages": [
                system(), {"role": "user", "content": "Private hosted request."},
            ]}]
            baseline = workloads(port, "create", {"name": "Hosted brief", "settings": {
                "instructions": "Use the hosted fixture default.", "maxOutputTokens": 224,
            }}, provider="private-tls")
            host_default = baseline["defaultId"]
            hosted_set = workloads(port, "create", {"name": "Compact hosted review", "settings": {
                "instructions": "Summarize the hosted fixture.", "maxOutputTokens": 107,
            }}, provider="private-tls")
            hosted_review = next(row["id"] for row in hosted_set["workloads"] if row["id"] != host_default)
            assert hosted_set["defaultId"] == host_default and len(hosted_requests) == 1
            selected(port, code)
            turn(port, hosted, MODEL, "Private hosted default.")
            assert hosted_requests[-1]["max_tokens"] == 224
            assert hosted_requests[-1]["messages"][0] == system("Use the hosted fixture default.")
            assert workloads(port, "activate", hosted_review, provider="private-tls")["workloadId"] == hosted_review
            assert bridge(port, "model:get") == {"providerId": "private-tls", "modelId": MODEL, "workloadId": hosted_review}
            turn(port, hosted, MODEL, "Private hosted selection.")
            assert hosted_requests[-1]["max_tokens"] == 107
            assert hosted_requests[-1]["messages"][0] == system("Summarize the hosted fixture.")
            protocols = (("openai-responses", "openai", KEY), ("anthropic-messages", "anthropic", MESSAGES_KEY))
            for protocol, kind, api_key in protocols:
                converted = bridge(port, "providers:add", {
                    "id": protocol, "name": protocol, "baseUrl": f"https://localhost:{private_port}/v1",
                    "apiKey": api_key, "kind": kind, "protocol": protocol, "models": [{"id": MODEL, "name": "Fixture TLS"}],
                })
                setup = workloads(port, "create", {"name": "Feature profile", "settings": {
                    "instructions": f"Private {protocol} instructions.", "maxOutputTokens": 87,
                }}, provider=protocol)
                profile_id = setup["defaultId"]
                assert workloads(port, "activate", profile_id, provider=protocol)["workloadId"] == profile_id
                turn(port, converted, MODEL, "Private protocol selection.")
                workloads(port, "remove", profile_id, provider=protocol)
            messages = native_requests["/v1/messages"]
            assert messages["system"] == system("Private anthropic-messages instructions.")["content"]
            assert messages["max_tokens"] == 87
            responses = native_requests["/v1/responses"]
            assert responses["input"][0] == system("Private openai-responses instructions.")
            assert responses["max_output_tokens"] == 87 and responses["store"] is False
            workloads(port, "activate", code)
            assert bridge(port, "prompt-library:reinterpret", {"providerId": "local-llama", "modelId": MODEL,
                                                             "text": "Rewrite {{this}}."}) == {"text": "Fixture reply."}
            assert requests[-1]["max_tokens"] == 225 and requests[-1]["stream"] is False
            assert "New brief." not in requests[-1]["messages"][0]["content"]
            assert "Atoma" not in json.dumps(requests[-1])

        with service() as port:
            selected(port, code)
            current_profiles = workloads(port, "list")["workloads"]
            assert next(row for row in current_profiles if row["id"] == standard)["settings"]["nodes"] == EXPECTED_NODES
            turn(port, local, MODEL, "Named after restart.")
            assert requests[-1]["max_tokens"] == 181 and requests[-1]["reasoning_budget_tokens"] == 180
            assert bridge(port, "model:set", "local-llama", MODEL)["modelId"] == MODEL
            selected(port)
            turn(port, local, MODEL, "Choose defaults.")
            assert requests[-1]["max_tokens"] == 225 and requests[-1]["reasoning_effort"] == "none"
            assert "nodes" not in requests[-1]

            assert workloads(port, "setDefault", code)["defaultId"] == code
            assert workloads(port, "resolve")["maxOutputTokens"] == 181
            turn(port, local, MODEL, "Changed default.")
            assert requests[-1]["max_tokens"] == 181
            workloads(port, "activate", code)
            deleted = workloads(port, "remove", code)
            assert deleted["defaultId"] == standard and len(deleted["workloads"]) == 1
            selected(port)
            assert workloads(port, "resolve", code)["maxOutputTokens"] == 225
            workloads(port, "setThinking", code, "off", status=422)
            turn(port, local, MODEL, "Stale choice fallback.")
            assert requests[-1]["max_tokens"] == 225 and requests[-1]["reasoning_effort"] == "none"
            recreated = workloads(port, "create", {"name": item["name"]})
            new_id = next(row["id"] for row in recreated["workloads"] if row["name"] == item["name"])
            assert new_id != code
            selected(port)
            original = json.loads(path.read_text())
            old_settings = {"nodes": ["127.0.0.1:6768"], "runtimeProfileId": "previous-runtime", "compaction": "drop"}
            original["models"]["local-llama::" + MODEL]["workloads"][new_id]["settings"] = old_settings
            path.write_text(json.dumps(original))
            updated = workloads(port, "update", new_id, {"settings": {"maxOutputTokens": 155}})
            assert next(row["settings"] for row in updated["workloads"] if row["id"] == new_id) == {**old_settings, "maxOutputTokens": 155}
            updated = workloads(port, "update", new_id, {"settings": {"nodes": []}})
            assert next(row["settings"] for row in updated["workloads"] if row["id"] == new_id) == {**old_settings, "nodes": []}
            bare = workloads(port, "remove", standard)
            assert len(bare["workloads"]) == 1
            assert workloads(port, "remove", bare["defaultId"])["workloads"] == []
            assert set(json.loads(path.read_text())["models"]) == {"private-tls::" + MODEL}
            reopened = workloads(port, "list", provider="private-tls")
            assert reopened == hosted_set
            workloads(port, "remove", hosted_review, provider="private-tls")
            workloads(port, "remove", host_default, provider="private-tls")
            assert json.loads(path.read_text()) == {"version": 2, "models": {}}


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--package", type=Path)
    opts = parser.parse_args()
    with tempfile.TemporaryDirectory(prefix="antimatter-named-workloads-") as scratch:
        check(Path(scratch), opts.package.resolve() if opts.package else None)
    print("Named workload CRUD, durable selection, exact request scope, default fallback and private hosted parity passed.")
