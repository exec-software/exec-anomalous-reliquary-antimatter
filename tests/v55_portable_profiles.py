#!/usr/bin/env python3
"""Verify selected v55 model profiles in a private standalone ELF profile."""

from argparse import ArgumentParser
from contextlib import contextmanager
from http.server import BaseHTTPRequestHandler
import json
from pathlib import Path
import socket
import stat
from tempfile import TemporaryDirectory

from elf_package import bridge, packaged_server, private_env
from hosted_chat import tls_server
from local_chat import MODEL, start_payload, wait_for_update
from memory_tools import Turn, provider
from movie_media import private_dir, put_private
from movie_workbench import OWNER
from v55_source_import import PREFIX, commit, fixture_folder, fixture_source


LOCAL = "legacy-local"
MIGRATED = LOCAL + "::" + MODEL
OVERRIDE = "legacy:key::unicode-λ"
OVERRIDE_SLOT = LOCAL + "::" + OVERRIDE
EXISTING = "existing-profile"
EXISTING_SLOT = LOCAL + "::" + EXISTING
MISMATCH = "changed-endpoint"
NODE = "127.0.0.1:39912"
PROMPT = "fixture-restored-model-profile"
INSTRUCTIONS = "Follow the private test's restored instruction."
ENGINE = "v55-engine-link-must-not-transfer"
KEY = "fictional-v55-profile-test-credential"
HOSTED = "legacy-hosted"
HOSTED_SLOT = HOSTED + "::" + MODEL
HOSTED_KEY = "fictional-reentered-https-key"
HOSTED_INSTRUCTIONS = "Keep the imported HTTPS review short."


def document(path, value):
    put_private(path, json.dumps(value, ensure_ascii=False).encode())


def manual(model):
    return {"id": model, "name": model, "manuallyDeclared": True, "contextWindow": 24576}


def profile_entry(default_id, **settings):
    return {"defaultId": default_id, "workloads": {key: {
        "id": key, "name": key.replace("-", " ").title(), "description": "Reviewed fixture profile", "settings": fields,
    } for key, fields in settings.items()}}


@contextmanager
def hosted_provider(trust):
    received = []

    class Source(BaseHTTPRequestHandler):
        def log_message(self, *_args):
            pass

        def do_POST(self):
            assert self.path == "/v1/responses"
            assert self.headers.get("Authorization") == f"Bearer {HOSTED_KEY}"
            received.append(json.loads(self.rfile.read(int(self.headers["Content-Length"]))))
            data = json.dumps({"status": "completed", "output": [{"type": "message", "role": "assistant",
                "content": [{"type": "output_text", "text": "Applied the hosted profile."}]}]}).encode()
            self.send_response(200)
            self.send_header("Content-Type", "application/json")
            self.send_header("Content-Length", str(len(data)))
            self.end_headers()
            self.wfile.write(data)

    with tls_server(trust, Source) as (port, _server_names):
        yield f"https://localhost:{port}/v1", received


def begin(app, exchange, directory, *, identity=None, status=200):
    receipt = bridge(app, PREFIX + "profiles-choose", OWNER)
    assert bridge(app, PREFIX + "poll", OWNER, receipt) == {"done": False}
    info = directory.stat()
    document(exchange / "folder-reply", {
        "id": receipt, "kind": "verified-directory", "path": str(directory),
        "identity": identity or f"{info.st_dev}:{info.st_ino}", "error": "",
    })
    return bridge(app, PREFIX + "poll", OWNER, receipt, status=status)


def verify(package, room):
    assert [name for _index, name in socket.if_nameindex()] == ["lo"]
    profile, exchange, legacy, trust = [private_dir(room / name) for name in ("profile", "chooser", "v55", "trust")]
    model_file = legacy / "model-profiles.json"
    store = profile / "model-profiles.json"
    source_store = profile / "local-providers.json"
    put_private(exchange / "window-authority", OWNER.encode())
    env = private_env(room / "runtime") | {
        "ANTIMATTER_STATE_DIR": str(profile), "ANTIMATTER_FOLDER_EXCHANGE": str(exchange),
        "ANTIMATTER_CA_FILE": str(trust / "root.pem"),
    }

    def server():
        return packaged_server(package, room, env, use_fixture_exchange=True)

    def import_profiles(app, preview, selection, *, owner=OWNER, status=200):
        return bridge(app, PREFIX + "profiles-commit", owner, preview["receipt"], {"selected": selection}, status=status)

    with provider({PROMPT: []}) as (url, sent), hosted_provider(trust) as (https, hosted_sent):
        local = fixture_source(LOCAL, url, "llama-cpp", "openai-chat", [manual(model) for model in (MODEL, EXISTING, OVERRIDE)])
        mismatch = fixture_source(MISMATCH, "http://127.0.0.1:37370/v1", "llama-cpp", "openai-chat", [manual(MODEL)])
        hosted = fixture_source(HOSTED, https, "openai", "openai-responses", [manual(MODEL)])
        document(legacy / "sources.json", {"version": 1, "sources": [local, mismatch, hosted | {"apiKeyPlain": KEY}]})
        document(legacy / "model.json", {"version": 1, "providerId": LOCAL, "modelId": MODEL, "workloadId": "long-context"})
        long = {"contextTokens": 16384, "maxOutputTokens": 678, "maxToolCallsPerMessage": 7, "compaction": "drop",
                "thinkingLevel": "low", "instructions": INSTRUCTIONS, "nodes": [NODE, NODE], "runtimeProfileId": ENGINE}
        old_document = {"version": 2, "models": {
            MIGRATED: profile_entry("long-context", **{
                "short-turn": {"maxOutputTokens": 244, "compaction": "summarize"}, "long-context": long,
            }),
            EXISTING_SLOT: profile_entry("default", default={"maxOutputTokens": 511}),
            MISMATCH + "::" + MODEL: profile_entry("default", default={"maxOutputTokens": 666}),
            HOSTED_SLOT: profile_entry("default", default={"instructions": HOSTED_INSTRUCTIONS,
                "maxOutputTokens": 89, "runtimeProfileId": ENGINE, "nodes": [NODE]}),
            "bad-reference": profile_entry("default", default={"maxOutputTokens": 444}),
            OVERRIDE_SLOT: profile_entry("default", default={"nodes": ["not a host or a port"]}),
        }}
        document(model_file, old_document)
        with server() as app:
            initial = fixture_folder(exchange, app, legacy)["preview"]
            import_profiles(app, initial, [MIGRATED], status=422)
            assert commit(app, initial["receipt"], [LOCAL, HOSTED], True)["imported"] == 2
            bridge(app, "providers:add", mismatch | {"baseUrl": "http://127.0.0.1:37371/v1", "apiKey": ""})
            assert bridge(app, "model-workloads:list", LOCAL, MODEL)["workloads"] == []
            assert not store.exists() and not sent
            original_sources = source_store.read_bytes()
            choice = {"providerId": LOCAL, "modelId": MODEL}
            assert bridge(app, "model:get") == choice
            bridge(app, PREFIX + "profiles-choose", "foreign", status=403)
            begin(app, exchange, legacy, identity="0:0", status=422)

            preview = begin(app, exchange, legacy)["preview"]
            assert preview["kind"] == "profiles" and preview["invalid"] == 3
            assert {row["id"]: set(row["profiles"]) for row in preview["rows"]} == {
                MIGRATED: {"Short Turn", "Long Context (default)"}, EXISTING_SLOT: {"Default (default)"},
                HOSTED_SLOT: {"Default (default)"},
            }, preview
            assert KEY not in json.dumps(preview) and ENGINE not in json.dumps(preview)
            assert not store.exists() and not sent
            commit(app, preview["receipt"], [LOCAL], status=422)
            import_profiles(app, preview, [MIGRATED], owner="foreign", status=403)
            import_profiles(app, preview, [MIGRATED, MIGRATED], status=422)
            import_profiles(app, preview, [OVERRIDE_SLOT], status=422)

            bridge(app, "model-workloads:setDefaultSettings", LOCAL, EXISTING, {"maxOutputTokens": 311})
            before = store.read_bytes()
            import_profiles(app, preview, [MIGRATED, EXISTING_SLOT], status=422)
            assert store.read_bytes() == before

            configured = json.loads(original_sources)
            switched = next(source for source in configured["sources"] if source["id"] == LOCAL)
            switched["baseUrl"] = "http://127.0.0.1:37373/v1"
            document(source_store, configured)
            import_profiles(app, preview, [MIGRATED], status=422)
            assert store.read_bytes() == before and not sent
            switched["baseUrl"] = url
            switched["createdAt"] += 1
            document(source_store, configured)
            import_profiles(app, preview, [MIGRATED], status=422)
            assert store.read_bytes() == before and not sent
            configured = json.loads(original_sources)
            changed_hosted = next(source for source in configured["sources"] if source["id"] == HOSTED)
            changed_hosted["protocol"] = "openai-chat"
            document(source_store, configured)
            import_profiles(app, preview, [HOSTED_SLOT], status=422)
            assert store.read_bytes() == before and not hosted_sent
            put_private(source_store, original_sources)

            document(model_file, {"version": 1, "overrides": {OVERRIDE_SLOT: {
                "maxOutputTokens": 88, "instructions": "An earlier override.",
            }}})
            reviewed_v1 = model_file.read_bytes()
            assert import_profiles(app, preview, [MIGRATED]) == {"imported": 1}
            import_profiles(app, preview, [MIGRATED], status=422)
            assert model_file.read_bytes() == reviewed_v1
            assert stat.S_IMODE(store.stat().st_mode) == 0o600
            migrated = bridge(app, "model-workloads:list", LOCAL, MODEL)
            assert migrated["defaultId"] == "long-context"
            by_id = {item["id"]: item for item in migrated["workloads"]}
            assert {key: item["name"] for key, item in by_id.items()} == {"short-turn": "Short Turn", "long-context": "Long Context"}
            assert by_id["short-turn"]["settings"]["compaction"] == "summarize-text"
            assert by_id["long-context"]["settings"] == {key: value for key, value in long.items() if key not in {"runtimeProfileId", "nodes"}} | {"nodes": [NODE]}
            secure_store = store.read_text()
            assert all(secret not in secure_store for secret in (KEY, ENGINE)) and not sent

            legacy_v1 = begin(app, exchange, legacy)["preview"]
            assert [row["id"] for row in legacy_v1["rows"]] == [OVERRIDE_SLOT]
            assert import_profiles(app, legacy_v1, [OVERRIDE_SLOT]) == {"imported": 1}
            assert bridge(app, "model-workloads:list", LOCAL, OVERRIDE)["defaultId"] == "default"
            assert bridge(app, "model-workloads:resolve", LOCAL, OVERRIDE)["compaction"] == "summarize-text"
            assert bridge(app, "model-workloads:resolve", LOCAL, EXISTING)["maxOutputTokens"] == 311
            assert bridge(app, "model:get") == choice and source_store.read_bytes() == original_sources and not sent

            document(model_file, old_document)
            again = begin(app, exchange, legacy)["preview"]
            assert {row["id"]: row["alreadyPresent"] for row in again["rows"]} == {
                MIGRATED: True, EXISTING_SLOT: True, HOSTED_SLOT: False,
            }
            assert import_profiles(app, again, [HOSTED_SLOT]) == {"imported": 1}
            row, = bridge(app, "model-workloads:list", HOSTED, MODEL)["workloads"]
            assert row["settings"] == {"instructions": HOSTED_INSTRUCTIONS, "maxOutputTokens": 89,
                "nodes": [NODE], "compaction": "summarize-text"}
            assert KEY not in store.read_text() and ENGINE not in store.read_text()
            assert source_store.read_bytes() == original_sources and not hosted_sent

        with server() as app:
            assert bridge(app, "model-workloads:list", LOCAL, MODEL) == migrated
            assert bridge(app, "model:get") == choice
            current = next(source for source in bridge(app, "providers:list") if source["id"] == LOCAL)
            assert current["activationRequired"] and not sent
            assert bridge(app, PREFIX + "enable", OWNER, LOCAL, url, "openai-chat") is True

            def invoke(port, channel, *args):
                if channel == "chat:stream":
                    message = args[0].copy()
                    message.pop("maxTokens")
                    return bridge(port, channel, message)
                return bridge(port, channel, *args)

            Turn(app, current, PROMPT, tools=False, invoke_bridge=invoke).finish()
            request, = sent[PROMPT]
            assert INSTRUCTIONS in request["messages"][0]["content"]
            assert request["max_tokens"] == 678
            assert ENGINE not in json.dumps(request) and NODE not in json.dumps(request)
            restored = next(source for source in bridge(app, "providers:list") if source["id"] == HOSTED)
            assert restored["activationRequired"] and not restored["credentialConfigured"] and not hosted_sent
            bridge(app, PREFIX + "enable", OWNER, HOSTED, https, "openai-responses", status=422)
            assert bridge(app, "providers:credential-replace", {"id": HOSTED, "apiKey": HOSTED_KEY})["credentialConfigured"]
            assert bridge(app, PREFIX + "enable", OWNER, HOSTED, https, "openai-responses") is True
            request = start_payload(restored, "restored-hosted", "Use the restored HTTPS settings.")
            request.pop("maxTokens")
            request["useTools"] = False
            turn = bridge(app, "chat:stream", request)
            result = wait_for_update(app, turn, 0, lambda update: update["phase"] != "running")
            assert result["phase"] == "complete", result
            outbound, = hosted_sent
            assert outbound["max_output_tokens"] == 89 and outbound["store"] is False
            assert any(HOSTED_INSTRUCTIONS in message["content"] for message in outbound["input"])
            assert all(private not in json.dumps(outbound) for private in (KEY, HOSTED_KEY, ENGINE, NODE))


if __name__ == "__main__":
    arguments = ArgumentParser(description=__doc__)
    arguments.add_argument("--package", type=Path, required=True)
    args = arguments.parse_args()
    with TemporaryDirectory(prefix="antimatter-v55-model-profiles-") as directory:
        verify(args.package.resolve(strict=True), Path(directory))
    print("ELF migrated reviewed local and HTTPS v55 profiles, applied both on the wire, and preserved existing profiles.")
