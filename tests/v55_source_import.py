#!/usr/bin/env python3
"""Exercise explicit v55 source import, disabled connections, and the saved choice."""

from argparse import ArgumentParser
import json
from pathlib import Path
import socket
from tempfile import TemporaryDirectory

from elf_package import bridge, packaged_server, private_env
from hosted_chat import KEY, MODEL, hosted_fixture
from local_provider import model_endpoint
from movie_media import private_dir, put_private
from movie_workbench import OWNER


PREFIX = "providers:import-v55-"
LOCAL = "v55-local"
HOSTED = "v55-hosted"
LOCAL_MODEL = "manual-λ"
LEGACY_PLAIN = "fictional-legacy-plain-key"
LEGACY_CIPHER = "ZmljdGlvbmFsLWNpcGhlci1ibG9i"


def fixture_source(identifier, url, kind, protocol, models):
    return {
        "id": identifier, "name": identifier, "baseUrl": url, "kind": kind, "protocol": protocol,
        "createdAt": 1730000000000, "supportsStreaming": True, "models": models,
    }


def fixture_folder(exchange, app, folder, *, fingerprint=None, status=200):
    receipt = bridge(app, PREFIX + "choose", OWNER)
    assert bridge(app, PREFIX + "poll", OWNER, receipt) == {"done": False}
    info = folder.stat() if folder else None
    put_private(exchange / "folder-reply", json.dumps({
        "id": receipt, "kind": "verified-directory", "path": str(folder) if folder else None,
        "identity": fingerprint or (f"{info.st_dev}:{info.st_ino}" if info else ""), "error": "",
    }).encode())
    return bridge(app, PREFIX + "poll", OWNER, receipt, status=status)


def commit(app, receipt, identifiers, restore=False, *, status=200):
    return bridge(app, PREFIX + "commit", OWNER, receipt,
                  {"selected": identifiers, "restoreChoice": restore}, status=status)


def verify(package, room):
    assert [name for _index, name in socket.if_nameindex()] == ["lo"], "Run the fixture in a loopback-only network namespace."
    profile, exchange, legacy, tls = [private_dir(room / name) for name in ("profile", "chooser", "v55", "tls")]
    store = profile / "local-providers.json"
    put_private(exchange / "window-authority", OWNER.encode())
    base = {"ANTIMATTER_STATE_DIR": str(profile), "ANTIMATTER_FOLDER_EXCHANGE": str(exchange),
            "ANTIMATTER_CA_FILE": str(tls / "root.pem")}

    def server():
        return packaged_server(package, room, private_env(room / "runtime") | base, use_fixture_exchange=True)

    manual = {"id": LOCAL_MODEL, "name": "Hand-selected model", "architecture": "Fixture Decoder", "quantization": "Q4",
              "vision": False, "contextWindow": 32768, "manuallyDeclared": True, "hidden": False}
    hosted_manual = {"id": MODEL, "name": "Hosted manual model", "manuallyDeclared": True}
    expected_choice = {"providerId": LOCAL, "modelId": LOCAL_MODEL}
    legacy_choice = {"version": 1, **expected_choice, "workloadId": "must-not-activate"}
    put_private(legacy / "model.json", json.dumps(legacy_choice).encode())
    with model_endpoint() as endpoint, hosted_fixture(tls) as (tls_port, requests, _names):
        local = fixture_source(LOCAL, f"http://127.0.0.1:{endpoint.server_port}/v1", "llama-cpp", "openai-chat",
                               [manual | {"hubDownloadId": "unowned-weights", "maxEvaluatedTokens": 256},
                                {"id": "v55-observed", "name": "Old inventory"}])
        hosted = fixture_source(HOSTED, f"https://localhost:{tls_port}/responses/v1", "openai", "openai-responses", [hosted_manual])
        rows = [
            local, hosted | {"apiKeyPlain": LEGACY_PLAIN, "apiKeyCipher": LEGACY_CIPHER},
            hosted | {"id": "secret-in-name", "name": LEGACY_PLAIN, "apiKeyPlain": LEGACY_PLAIN},
            local | {"id": "bundled-beholdd", "kind": "beholdd"},
            local | {"id": "insecure", "baseUrl": "http://192.0.2.1:9999/v1"},
            local,
        ]
        sources_file = legacy / "sources.json"
        original = json.dumps({"version": 1, "sources": rows}).encode()
        put_private(sources_file, original)
        endpoint.models = [{"id": LOCAL_MODEL}]
        with server() as app:
            bridge(app, PREFIX + "choose", "foreign", status=403)
            assert fixture_folder(exchange, app, None) == {"done": True, "preview": None}
            fixture_folder(exchange, app, legacy, fingerprint="0:0", status=422)
            staged = fixture_folder(exchange, app, legacy)["preview"]
            assert staged["invalid"] == 4 and staged["choice"] == expected_choice
            assert [row["id"] for row in staged["rows"]] == [LOCAL, HOSTED]
            assert [row["models"] for row in staged["rows"]] == [[LOCAL_MODEL], [MODEL]]
            assert not store.exists() and endpoint.paths == requests == []
            assert LEGACY_PLAIN not in json.dumps(staged) and LEGACY_CIPHER not in json.dumps(staged)
            foreign = {"selected": [LOCAL], "restoreChoice": True}
            bridge(app, PREFIX + "commit", "foreign", staged["receipt"], foreign, status=403)
            commit(app, staged["receipt"], [LOCAL, LOCAL], status=422)
            commit(app, staged["receipt"], ["unreviewed"], status=422)
            bridge(app, PREFIX + "discard", OWNER, staged["receipt"])
            commit(app, staged["receipt"], [LOCAL], status=422)
            assert not store.exists()

            staged = fixture_folder(exchange, app, legacy)["preview"]
            replacement = json.dumps({"version": 1, "sources": [local | {"name": "Replacement after review"}]}).encode()
            put_private(sources_file, replacement)
            result = commit(app, staged["receipt"], [HOSTED, LOCAL], True)
            assert result == {"imported": 2, "alreadyPresent": 0, "restoredChoice": True}
            assert sources_file.read_bytes() == replacement
            assert json.loads((legacy / "model.json").read_text()) == legacy_choice
            assert store.stat().st_mode & 0o777 == 0o600
            stored = store.read_text()
            assert all(value not in stored for value in (
                "v55-observed", "unowned-weights", "must-not-activate", LEGACY_PLAIN, LEGACY_CIPHER,
            ))
            assert bridge(app, "model:get") == expected_choice
            views = {entry["id"]: entry for entry in bridge(app, "providers:list")}
            assert views[LOCAL]["models"] == [manual | {"deployment": "local"}]
            assert views[LOCAL]["name"] == LOCAL
            assert all(item["activationRequired"] and not item["credentialConfigured"] for item in views.values())
            for identifier in views:
                assert bridge(app, "providers:readiness", identifier)["state"] == "unreachable"
                bridge(app, "providers:test", identifier, status=422)
                bridge(app, "providers:refresh", identifier, status=422)
            assert endpoint.paths == requests == []

            put_private(sources_file, original)
            before = store.read_bytes()
            duplicate = fixture_folder(exchange, app, legacy)["preview"]
            assert all(row["alreadyPresent"] for row in duplicate["rows"])
            assert commit(app, duplicate["receipt"], [LOCAL, HOSTED], True) == {
                "imported": 0, "alreadyPresent": 2, "restoredChoice": False,
            }
            assert store.read_bytes() == before
        with server() as app:
            assert bridge(app, "model:get") == expected_choice
            assert all(source["activationRequired"] for source in bridge(app, "providers:list"))
            local_args = [LOCAL, local["baseUrl"], local["protocol"]]
            hosted_args = [HOSTED, hosted["baseUrl"], hosted["protocol"]]
            bridge(app, PREFIX + "enable", "foreign", *local_args, status=403)
            bridge(app, PREFIX + "enable", OWNER, LOCAL, "http://127.0.0.1:1/v1", local["protocol"], status=422)
            bridge(app, PREFIX + "enable", OWNER, *hosted_args, status=422)
            bridge(app, "providers:credential-replace", {"id": HOSTED, "apiKey": KEY})
            assert bridge(app, "providers:readiness", HOSTED)["state"] == "unreachable"
            assert endpoint.paths == requests == []
            assert bridge(app, PREFIX + "enable", OWNER, *local_args) is True
            assert bridge(app, PREFIX + "enable", OWNER, *hosted_args) is True
            assert endpoint.paths == requests == []
            assert bridge(app, "providers:test", LOCAL)["ok"]
            assert bridge(app, "providers:test", HOSTED)["ok"]
            assert endpoint.paths == [("/v1/models", None)]
            assert [entry[:2] for entry in requests] == [("/responses/v1/models", "Bearer " + KEY)]
            assert KEY not in store.read_text()


if __name__ == "__main__":
    parser = ArgumentParser(description=__doc__)
    parser.add_argument("--package", type=Path, required=True)
    args = parser.parse_args()
    with TemporaryDirectory(prefix="antimatter-v55-source-import-") as room:
        verify(args.package.resolve(strict=True), Path(room))
    print("v55 source import passed native folder review, selection, credential isolation, restart, and explicit enablement.")
