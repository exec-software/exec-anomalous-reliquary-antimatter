#!/usr/bin/env python3
"""Exercise the five full-offload presets with disposable shards and a private router."""

from argparse import ArgumentParser
from collections import Counter
from hashlib import sha256
from http.server import BaseHTTPRequestHandler
import json
from pathlib import Path
import sys
from tempfile import TemporaryDirectory

from catalog_downloads import METADATA_CONTENT
from elf_package import bridge, packaged_server, private_env, require_port_closed, unused_port
from hosted_chat import tls_server
from llama_vulkan import FIXTURE, control
from llama_vulkan_chat import CHAT_HANDLER, completed, thinking_fields, ticket
from movie_media import private_dir
from orchestrator_execution import wait
from vulkan_prepared_workload import Build, sources, synthetic_catalog_bundle, workload
from workspace_bridge import create_threads

# SHA-256 of each complete, sorted, compact UTF-8 row from v1 624ec9c's WORKLOADS.
# Check the installed catalog before substituting tiny downloads in a private copy.
REVIEWED = {
    "qwen3-coder-30b-q8": "32c342765c177b46107d308cb711688bb19ad625c4a638b637e7a4491efc19d4",
    "qwen3-omni-30b-q8": "810fafa91c344284c3bba64f4fdc5b7d9b50cd3b57aa548d7bdfa9fff7e6d809",
    "qwen3-coder-next-80b-q4": "42146edec556177b74507e4b69cd9fe22be6e01924307d87443391885c0afdf7",
    "mistral-small-4-119b-q4": "cf40d0fb03f8370e4ae579ada98918abe5191f5192ae11795bb3a25f74da5822",
    "devstral-2-123b-q4": "da415f5d13f319accd0bd46ef23359e59d9c6313ca23d4493b7b145fae3822f2",
    "deepseek-v4-flash-0731-q2": "995aa3c2f5aeae805e2584d2c867bb92d8fb8813b272d66347fba4b3140f77af",
    "qwen4-35b-a3b-q4": "9a80240bedbfa9df107ce339280bfed9cb686dbb5bc7ecea6674be140869247a",
    "laguna-s-21-118b-iq4": "b1e0e9873fa7de298fe9a7f35e188951b706539a569e8f1d6e8d0053c3d8e301",
    "mimo-v26-flash-mxfp4": "a4f00d59b715f702d64b7cfd7c9b317a858ac101b5be2feba702d1654af88300",
}
MIMO = "mimo-v26-flash-mxfp4"
PEERS = ["gpu1.test:50052", "[::1]:50053"]
THINKING = {"deepseek-v4-flash-0731-q2": ("medium", 4096), MIMO: ("high", 8192)}
FULL_OFFLOAD = {
    "mistral-small-4-119b-q4": (2, 131072),
    "devstral-2-123b-q4": (2, 32768),
    "deepseek-v4-flash-0731-q2": (3, 131072),
    "laguna-s-21-118b-iq4": (3, 131072),
    MIMO: (2, 131072),
}


def verified_catalog(port):
    rows = bridge(port, "workloads:list")
    assert [row["id"] for row in rows] == list(REVIEWED)
    for row in rows:
        model = row["id"]
        reference = {key: value for key, value in row.items() if key not in ("download", "bytes", "supportsPeers")}
        data = json.dumps(reference, sort_keys=True, ensure_ascii=False, separators=(",", ":")).encode()
        assert sha256(data).hexdigest() == REVIEWED[model], (model, reference)
        total = sum(file["size"] for file in row["files"])
        if "projector" in row:
            total += row["projector"]["file"]["size"]
        assert row["bytes"] == total and row["download"] is None
        if model in FULL_OFFLOAD:
            assert (len(row["files"]), row["contextTokens"]) == FULL_OFFLOAD[model]
            assert row["requiresPeers"] == (model == MIMO)
            assert row["maxOutputTokens"] == 16384 and row["maxToolCallsPerMessage"] == 16
            assert "projector" not in row and "modalities" not in row
            bridge(port, "workloads:configure", model, PEERS if model == MIMO else [], status=422)
    return [row for row in rows if row["id"] in FULL_OFFLOAD]


def install_router(runtime):
    # The fixture records the launch preset, never opens an RPC connection, and
    # only accepts chat for the one exact model it found in the INI.
    script = FIXTURE.replace("scenario = Path('scenario')", """reported_model, = [
    line[1:-1] for line in preset.read_text().splitlines() if line.startswith('[') and line != '[*]']
scenario = Path('scenario')""").replace("else 'qwen3-coder-30b'", "else reported_model")
    script = script.replace("class Handler(BaseHTTPRequestHandler):", "class Handler(BaseHTTPRequestHandler):"
                            + CHAT_HANDLER.replace("body['model'] == 'qwen3-coder-30b'", "body['model'] == reported_model"))
    binary = runtime / "llama-server"
    binary.write_text(f"#!{sys.executable}\n" + script)
    binary.chmod(0o700)


def launch(port, runtime, row, installed):
    model = row["id"]
    source_id = "workload-" + model
    peers = PEERS if model == MIMO else []
    assert source_id not in sources(port)
    if model == MIMO:
        bridge(port, "workloads:configure", model, [], status=422)
        assert source_id not in sources(port)
    bridge(port, "workloads:configure", model, peers)
    deployment = {"sourceId": source_id, "modelId": model, "peers": peers}
    assert workload(port, model)["deployment"] == deployment
    source = sources(port)[source_id]
    context = row["contextTokens"]
    assert source["models"] == [{"id": model, "name": row["name"], "contextWindow": context,
                                 "quantization": row["quantization"]}]
    assert bridge(port, "model-workloads:activate", source_id, model) == {"providerId": source_id, "modelId": model}
    profile = bridge(port, "model-workloads:resolve", source_id, model)
    assert profile["contextTokens"] == context and profile["maxOutputTokens"] == 16384
    assert profile["maxToolCallsPerMessage"] == 16
    assert profile["thinkingLevel"] == "default"
    expected_thinking = {}
    if model in THINKING:
        level, budget = THINKING[model]
        saved = bridge(port, "model-workloads:setThinking", source_id, model, None, level)
        assert saved == {**profile, "thinkingLevel": level}
        expected_thinking = {"reasoning_budget_tokens": budget, "chat_template_kwargs": {"enable_thinking": True}}
    else:
        bridge(port, "model-workloads:setThinking", source_id, model, None, "high", status=422)
    completed(port, ticket(port, source, "launch-" + model, "Run this prepared workload", max_tokens=16384))
    running = control(port, "list")
    assert running["sourceId"] == source_id
    assert thinking_fields(runtime, running["pid"]) == expected_thinking
    record = json.loads((runtime / f"record-{running['pid']}.json").read_text())
    prefix = f"version = 1\n\n[*]\nstop-timeout = 10\n\n[{model}]\n"
    assert record["preset"].startswith(prefix)
    actual = record["preset"].removeprefix(prefix).splitlines()
    expected = [f"model = {installed[0]}", "n-gpu-layers = 999", f"fit-ctx = {context}", f"ctx-size = {context}",
                "parallel = 1", "load-on-startup = false"]
    if peers:
        expected.append("rpc = gpu1.test:50052,[::1]:50053")
    assert sorted(actual) == sorted(expected), actual


def corrupt_manifest(model, marker):
    # Each edit stays valid download metadata but differs from the approved manifest.
    document = json.loads(marker.read_bytes())
    files = document["variant"]["files"]
    if model == "mistral-small-4-119b-q4":
        files[-1]["sha256"] = sha256(b"unreviewed shard").hexdigest()
    elif model == "devstral-2-123b-q4":
        files[-1]["path"] = "substitute.gguf"
    elif model == "deepseek-v4-flash-0731-q2":
        files.reverse()
    elif model == "laguna-s-21-118b-iq4":
        document["revision"] = "a" * 40
    else:
        assert model == MIMO
        files[-1]["size"] += 1
    marker.write_text(json.dumps(document))


def verify(package, room, build):
    profile = room / "profile"
    vendor = private_dir(room / "Vulkan distribution")
    runtime = private_dir(vendor / "runtime")
    install_router(runtime)
    router = unused_port()
    env = private_env(room / "environment") | {
        "ANTIMATTER_STATE_DIR": str(profile), "ANTIMATTER_BEHOLDD_PORT": str(unused_port()),
        "ANTIMATTER_LLAMA_VULKAN_PORT": str(router), "ANTIMATTER_LLAMA_VULKAN_VENDOR": str(vendor),
    }
    with packaged_server(package, room, env) as port:
        rows = verified_catalog(port)
    routes, extras = {}, []
    for row in rows:
        for file in row["files"]:
            data = METADATA_CONTENT + file["path"].encode()
            routes[f"/{row['repoId']}/resolve/{row['revision']}/{file['path']}"] = data
            extras.append((file["size"], file["sha256"], data))
    fixture = synthetic_catalog_bundle(package, room, build, extras)
    seen = []

    class Catalog(BaseHTTPRequestHandler):
        def log_message(self, *_):
            pass

        def do_GET(self):
            assert self.path in routes and self.headers.get("Authorization") is None
            seen.append(self.path)
            payload = routes[self.path]
            self.send_response(200)
            self.send_header("Content-Length", str(len(payload)))
            self.end_headers()
            self.wfile.write(payload)

    markers = {}
    trust = private_dir(room / "trust")
    with tls_server(trust, Catalog) as (catalog, _):
        env |= {"ANTIMATTER_TEST_CATALOG_PORT": str(catalog), "ANTIMATTER_CA_FILE": str(trust / "root.pem")}
        with packaged_server(fixture, room, env) as port:
            create_threads(port, "primary")
            for row in rows:
                model = row["id"]
                bridge(port, "workloads:download", model)
                wait(lambda: workload(port, model)["download"]["state"] == "ready", f"all {model} shards verified")
                identity = workload(port, model)["download"]["id"]
                markers[model] = profile / "model-downloads" / f"{identity}.json"
                directory = markers[model].parent / identity
                installed = [directory / file["path"] for file in row["files"]]
                assert [file.read_bytes() for file in installed] == [METADATA_CONTENT + f["path"].encode() for f in row["files"]]
                launch(port, runtime, row, installed)
                bridge(port, "hub:remove", identity, True, status=422)
        require_port_closed(router)
        assert Counter(seen) == Counter(routes.keys())
        assert len(list(runtime.glob("record-*"))) == len(rows)
        with packaged_server(fixture, room, env) as port:
            wait(lambda: all("workload-" + model in sources(port) for model in THINKING), "both thinking profiles restored")
            for model, (level, _) in THINKING.items():
                assert bridge(port, "model-workloads:resolve", "workload-" + model, model)["thinkingLevel"] == level
        for model, marker in markers.items():
            corrupt_manifest(model, marker)
        with packaged_server(fixture, room, env) as port:
            assert len(bridge(port, "hub:downloads")) == len(markers)
            for model in markers:
                assert "workload-" + model not in sources(port)
                row = workload(port, model)
                assert row["download"] is None and "deployment" not in row
                bridge(port, "workloads:configure", model, PEERS if model == MIMO else [], status=422)
                bridge(port, "model:set", "workload-" + model, model, status=422)
            assert bridge(port, "model:get") is None
            assert not control(port, "list")["startable"]
        assert len(list(runtime.glob("record-*"))) == len(rows)


if __name__ == "__main__":
    parser = ArgumentParser(description=__doc__)
    for name in ("package", "compiler", "stdlib", "web"):
        parser.add_argument("--" + name, type=Path, required=True)
    args = parser.parse_args()
    build = Build(args.compiler.resolve(strict=True), args.stdlib.resolve(strict=True), args.web.resolve(strict=True))
    with TemporaryDirectory(prefix="antimatter-large-workloads-") as temporary:
        verify(args.package.resolve(strict=True), Path(temporary), build)
    print("All nine catalog entries, five full-offload presets, required MiMo peers, and altered manifest refusals passed.")
