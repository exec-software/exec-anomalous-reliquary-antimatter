#!/usr/bin/env python3
"""Download a synthetic GGUF and observe its managed Beholdd model registration."""

from argparse import ArgumentParser
from hashlib import sha256
import json
from pathlib import Path
import stat
import sys
import tempfile
import time

from beholdd import HOST, call, listener, wait_for
from beholdd_managed_overlay import FIXTURE, launcher_record
from beholdd_overlay import OUTPUT, private_file, read_overlay
from catalog_downloads import FILENAME, METADATA_CONTENT, REVISION, assert_installed, choose, download_origin, find, paths
from discover import verify_browser
from elf_package import bridge, packaged_server, private_env, request, require_port_closed, unused_port
from local_chat import start_payload, wait_for_update
from smoke import serve
from workspace_bridge import create_threads


SOURCE_ID = "managed-beholdd-fixture"
SOURCE_NAME = "Managed Beholdd fixture"
ENGINE_ID = "bundled-beholdd"
BASE_MODEL = "facts-q4_k_m"
DOWNLOADED_MODEL = BASE_MODEL + "-2"


def list_ids(port):
    status, body = request(port, "GET", "/v1/models")
    assert status == 200, (status, body)
    return [model["id"] for model in json.loads(body)["data"]]


def check_registration(port, identity):
    current = find(port, identity, lambda record: any(item["status"] == "registered" for item in record["registrations"]))
    (registration,) = current["registrations"]
    assert registration["target"] == "bundled" and registration["modelId"] == DOWNLOADED_MODEL
    assert registration["sourceId"] == SOURCE_ID and registration["sourceName"] == SOURCE_NAME
    assert registration["detail"] is None, registration
    return current


def check_unavailable(port, identity, status):
    current = find(port, identity, lambda row: any(item["status"] == status for item in row["registrations"]))
    (registration,) = current["registrations"]
    assert registration["target"] == "bundled" and registration["modelId"] is None and registration["detail"]


def probe_source(port, ids):
    response = bridge(port, "providers:refresh", SOURCE_ID)
    assert response["ok"] and [model["id"] for model in response["models"]] == ids, response


def restart_dashboard(port, target):
    servers = bridge(port, "inference-servers:restart", ENGINE_ID, timeout=25)
    managed = next(item for item in servers if item["id"] == ENGINE_ID)
    assert managed["ready"] and managed["ownership"] == "app" and managed["endpoint"] == f"http://{HOST}:{target}"
    return call(port, "status")


def source_config(memory_budget):
    settings = {"memory_budget_bytes": memory_budget, "models": [
        {"id": BASE_MODEL, "path": "manual/checkpoint.gguf", "pinned_cache_bytes": 0},
    ]}
    return ("# Owner notes remain byte-for-byte intact.\n" + json.dumps(settings, indent=2) + "\n").encode()


def check_original(base, contents):
    assert base.read_bytes() == contents
    assert stat.S_IMODE(base.stat().st_mode) == 0o644


def verify_idle_reload(package, root, chrome):
    profile = root / "state"
    config_home = root / "Beholdd"
    config_home.mkdir(mode=0o700)
    contents = source_config(12_000_000_000)
    base = private_file(config_home / "config.v2.yaml", contents)
    executable = root / "Beholdd fixture"
    executable.write_text(f"#!{sys.executable}\n" + FIXTURE, encoding="utf-8")
    executable.chmod(0o700)
    trust = root / "trust"
    trust.mkdir(mode=0o700)
    target = unused_port()

    with download_origin(trust) as (catalog_port, _, _, _, _, _):
        env = private_env(root / "runtime") | {
            "ANTIMATTER_TEST_CATALOG_PORT": str(catalog_port),
            "ANTIMATTER_CA_FILE": str(trust / "root.pem"),
            "ANTIMATTER_STATE_DIR": str(profile),
            "ANTIMATTER_BEHOLDD_BINARY": str(executable),
            "ANTIMATTER_BEHOLDD_PORT": str(target),
            "BEHOLDD_HOME": str(config_home),
        }

        def application():
            return packaged_server(package, root, env) if package else serve(profile, env)

        with application() as port:
            started = call(port, "start")
            launcher_record(profile, started, target, base)
            source = bridge(port, "providers:add", {
                "id": SOURCE_ID, "name": SOURCE_NAME, "kind": "beholdd", "protocol": "openai-chat",
                "baseUrl": f"http://{HOST}:{target}/v1", "apiKey": "", "models": [{"id": BASE_MODEL}],
            })
            revision = bridge(port, "providers:managed-models-revision")
            turn = bridge(port, "chat:stream", start_payload(source, "model-reload-fixture", "Hold this private fixture"))
            wait_for(lambda: (profile / "fixture-turn-busy").is_file())
            download_id = choose(port, "Facts")
            find(port, download_id, lambda row: row["state"] == "ready" and row["architecture"] == "qwen3")
            proof = wait_for_update(port, turn, 0, lambda progress: progress["events"])
            assert proof["phase"] == "running", proof
            time.sleep(1.1)
            assert call(port, "status")["pid"] == started["pid"]
            assert not (profile / OUTPUT).exists()
            (profile / "fixture-release-turn").touch()
            wait_for_update(port, turn, proof["cursor"], lambda progress: progress["phase"] == "complete")

            check_registration(port, download_id)
            loaded = call(port, "status")
            assert loaded["pid"] != started["pid"] and len(list(profile.glob("started-*"))) == 2
            assert list_ids(target) == [BASE_MODEL, DOWNLOADED_MODEL]
            assert bridge(port, "providers:managed-models-revision") > revision

            bridge(port, "hub:remove", download_id, False)
            def served_without_download():
                current = call(port, "status")
                return current if current["ready"] and current["pid"] != loaded["pid"] else None
            wait_for(served_without_download)
            assert list_ids(target) == [BASE_MODEL]
            (remaining,) = bridge(port, "providers:list")
            assert remaining["id"] == SOURCE_ID and [row["id"] for row in remaining["models"]] == [BASE_MODEL]
            assert base.read_bytes() == contents
            assert not call(port, "stop")["running"]
            bridge(port, "providers:delete", SOURCE_ID)

            baseline = set(profile.glob("started-*"))
            with listener({"object": "list", "data": [{"id": "external"}]}, target):
                assert call(port, "status")["ownership"] == "external"
                next_id = choose(port, "Facts")
                find(port, next_id, lambda row: row["architecture"] == "qwen3")
                time.sleep(1.1)
                assert call(port, "status")["ownership"] == "external" and list_ids(target) == ["external"]
                assert set(profile.glob("started-*")) == baseline and bridge(port, "providers:list") == []

            assert call(port, "status")["ownership"] is None
            assert call(port, "start")["ready"]
            (automatic,) = bridge(port, "providers:list")
            assert automatic["id"] == ENGINE_ID and automatic["name"] == "Beholdd (native)"
            assert [row["id"] for row in automatic["models"]] == [BASE_MODEL, DOWNLOADED_MODEL]
            _, observed = automatic["models"]
            assert (observed["architecture"], observed["quantization"], observed["contextWindow"]) == ("qwen3", "Q4_K_M", 32768)
            if chrome:
                bridge(port, "hub:remove", next_id, False)
                wait_for(lambda: len(bridge(port, "providers:list")[0]["models"]) == 1)
                bridge(port, "setup:complete")
                create_threads(port, "beholdd-registration-browser")
                verify_browser(port, chrome, root / "chrome", ("registration", REVISION, FILENAME))
            assert not call(port, "stop")["running"]
    require_port_closed(target)


def verify(package, root):
    profile = root / "state"
    config_home = root / "Beholdd config"
    config_home.mkdir(mode=0o700)
    base = private_file(config_home / "config.v2.yaml", source_config(12_000_000_000))
    base.chmod(0o644)
    base_before = base.read_bytes()
    base_after = source_config(16_000_000_000)
    output = profile / OUTPUT
    target = unused_port()
    executable = root / "Beholdd fixture launcher"
    executable.write_text(f"#!{sys.executable}\n" + FIXTURE, encoding="utf-8")
    executable.chmod(0o700)
    trust = root / "trust"
    trust.mkdir(mode=0o700)
    omit = profile / "fixture-omit-model"

    with download_origin(trust) as (catalog_port, server_names, queries, _, _, _):
        env = private_env(root / "runtime") | {
            "ANTIMATTER_TEST_CATALOG_PORT": str(catalog_port),
            "ANTIMATTER_CA_FILE": str(trust / "root.pem"),
            "ANTIMATTER_STATE_DIR": str(profile),
            "ANTIMATTER_BEHOLDD_BINARY": str(executable),
            "ANTIMATTER_BEHOLDD_PORT": str(target),
            "BEHOLDD_HOME": str(config_home),
        }

        def application():
            return packaged_server(package, root, env) if package else serve(profile, env)

        with application() as port:
            download_id = choose(port, "Facts")
            ready = find(port, download_id, lambda row: row["state"] == "ready" and row["architecture"] == "qwen3")
            assert ready["modelName"] == "Verified local fixture" and ready["contextLength"] == 32768
            assert ready["fileType"] == 15 and ready["quantization"] == "Q4_K_M"
            check_unavailable(port, download_id, "pending")
            assert_installed(profile, download_id, ready, METADATA_CONTENT)
            model, _, _ = paths(profile, download_id)
            assert sha256(model.read_bytes()).digest() == sha256(METADATA_CONTENT).digest()
            assert not call(port, "status")["running"] and not output.exists() and not list(profile.glob("started-*"))
            require_port_closed(target)

            source = bridge(port, "providers:add", {
                "id": SOURCE_ID, "name": SOURCE_NAME, "kind": "beholdd", "protocol": "openai-chat",
                "baseUrl": f"http://{HOST}:{target}/v1", "apiKey": "", "supportsStreaming": True, "models": [],
            })
            assert source["id"] == SOURCE_ID and source["models"] == []
            private_file(omit, DOWNLOADED_MODEL.encode())

            started = call(port, "start")
            initial_launch = launcher_record(profile, started, target, output)
            initial_overlay = read_overlay(initial_launch["contents"])
            assert initial_overlay["memory_budget_bytes"] == 12_000_000_000
            assert stat.S_IMODE(output.stat().st_mode) == 0o600
            assert initial_overlay["models"][0]["path"] == str(config_home / "manual/checkpoint.gguf")
            assert [(entry["id"], entry["path"]) for entry in initial_overlay["models"]] == [
                (BASE_MODEL, str(config_home / "manual/checkpoint.gguf")), (DOWNLOADED_MODEL, str(model)),
            ]
            assert list_ids(target) == [BASE_MODEL]
            probe_source(port, [BASE_MODEL])
            check_unavailable(port, download_id, "failed")
            check_original(base, base_before)
            bridge(port, "providers:model-declare", SOURCE_ID, {
                "id": DOWNLOADED_MODEL, "name": "Pinned model", "contextWindow": 1024, "architecture": "operator label",
            })

            omit.unlink()
            base.write_bytes(base_after)
            restarted = restart_dashboard(port, target)
            assert restarted["pid"] != started["pid"] and (profile / f"stopped-{started['pid']}").is_file()
            restarted_launch = launcher_record(profile, restarted, target, output)
            assert read_overlay(restarted_launch["contents"]) == initial_overlay | {"memory_budget_bytes": 16_000_000_000}
            assert list_ids(target) == [BASE_MODEL, DOWNLOADED_MODEL]
            check_registration(port, download_id)
            (updated,) = bridge(port, "providers:list")
            stored = next(row for row in updated["models"] if row["id"] == DOWNLOADED_MODEL)
            assert stored["name"] == "Pinned model" and stored["contextWindow"] == 1024
            assert stored["architecture"] == "operator label" and stored["quantization"] == "Q4_K_M"
            check_original(base, base_after)

            private_file(omit, DOWNLOADED_MODEL.encode())
            missing = restart_dashboard(port, target)
            assert missing["pid"] != restarted["pid"]
            assert list_ids(target) == [BASE_MODEL]
            check_unavailable(port, download_id, "failed")
            probe_source(port, [BASE_MODEL])
            omit.unlink()
            assert bridge(port, "hub:reregister", download_id) is True
            check_registration(port, download_id)
            recovered = call(port, "status")
            assert recovered["pid"] != missing["pid"] and (profile / f"stopped-{missing['pid']}").is_file()
            stopped = call(port, "stop")
            assert not stopped["running"] and (profile / f"stopped-{recovered['pid']}").is_file()
            check_unavailable(port, download_id, "pending")
            require_port_closed(target)

            # The Dashboard can start from the streaming defaults when the
            # verified checkpoint is enough to build a configuration.
            base.unlink()
            servers = bridge(port, "inference-servers:list")
            idle = next(item for item in servers if item["id"] == ENGINE_ID)
            assert idle["startable"] and not idle["running"], idle
            servers = bridge(port, "inference-servers:start", ENGINE_ID, timeout=25)
            started_row = next(item for item in servers if item["id"] == ENGINE_ID)
            assert started_row["ready"] and started_row["ownership"] == "app", started_row
            fallback = launcher_record(profile, call(port, "status"), target, output)
            (default_model,) = read_overlay(fallback["contents"])["models"]
            assert default_model["id"] == BASE_MODEL and default_model["path"] == str(model)
            assert default_model["weight_mode"] == "streaming"
            assert not base.exists() and list_ids(target) == [BASE_MODEL]
            assert not call(port, "stop")["running"]
            require_port_closed(target)
            private_file(base, base_after).chmod(0o644)

        requests_before = len(queries)
        original_overlay = output.read_bytes()
        model.write_bytes(METADATA_CONTENT[:-1] + b"x")
        with application() as port:
            invalid = find(port, download_id, lambda item: item["state"] == "ready" and item["architecture"] is None)
            assert invalid["registrations"] == [] and invalid["modelName"] is None
            started = call(port, "start")
            assert launcher_record(profile, started, target, base)["contents"] == base_after.decode()
            assert list_ids(target) == [BASE_MODEL] and output.read_bytes() == original_overlay
            assert not call(port, "stop")["running"]
            check_original(base, base_after)
        assert len(queries) == requests_before
        assert [path for path, _, _ in queries] == [
            f"/api/models/fixture/Facts/revision/{REVISION}", f"/fixture/Facts/resolve/{REVISION}/{FILENAME}", "/objects/Facts",
        ], queries
        assert server_names and set(server_names) == {"localhost"}
        assert all("Authorization" not in headers and "Cookie" not in headers for _, _, headers in queries)
    require_port_closed(target)


if __name__ == "__main__":
    parser = ArgumentParser(description=__doc__)
    parser.add_argument("--package", type=Path, help="Test this standalone ELF bundle instead of compiling Matrix source")
    parser.add_argument("--browser", type=Path, help="Also check the live Models Library in isolated Chromium")
    args = parser.parse_args()
    package = args.package.resolve(strict=True) if args.package else None
    with tempfile.TemporaryDirectory(prefix="beholdd-registration-") as directory:
        verify(package, Path(directory))
    with tempfile.TemporaryDirectory(prefix="beholdd-idle-reload-") as directory:
        verify_idle_reload(package, Path(directory), args.browser)
    print("Verified GGUF admission, observed registration, idle reload, and external listener isolation.")
