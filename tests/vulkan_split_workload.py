#!/usr/bin/env python3
"""Verify the four exact Qwen3-Coder-Next shards with disposable local weights."""

from argparse import ArgumentParser
from http.server import BaseHTTPRequestHandler
import json
from pathlib import Path
import sys
from tempfile import TemporaryDirectory
from threading import Event

from catalog_downloads import METADATA_CONTENT
from elf_package import bridge, packaged_server, private_env, require_port_closed, unused_port
from hosted_chat import tls_server
from llama_vulkan import FIXTURE, control
from llama_vulkan_chat import CHAT_HANDLER, active, completed, ticket
from movie_media import private_dir
from orchestrator_execution import wait
from vulkan_prepared_workload import Build, sources, synthetic_catalog_bundle, workload
from workspace_bridge import create_threads

MODEL = "qwen3-coder-next-80b-q4"
SOURCE = "workload-" + MODEL
REPO = "Qwen/Qwen3-Coder-Next-GGUF"
REVISION = "b82fb7382639d97b38fa7672e526c760c2fb358e"
VARIANT = "Qwen3-Coder-Next-Q4_K_M/Qwen3-Coder-Next-Q4_K_M"
SIZES_AND_DIGESTS = (
    (15524827040, "6bcfc9f9c37901eeb92172e2ab871224dab36a453d263bcb2547f737409534da"),
    (14872168352, "817def0691ee9d08bf3dc4444be7aed29c9e52091e8fa9d97901ce7e7f6f01d3"),
    (14503294496, "23aa634d47dca9b4ca3ea249384e6f01951b24c83cdc076f37f6f43d6c99883f"),
    (3510702144, "249c768cc5f130dc731567d6edcbdacc48e14dec9e02c5dbe2b2185d2c5bdb2b"),
)
PATHS = tuple(f"{VARIANT}-{part:05d}-of-00004.gguf" for part in range(1, 5))
SYNTHETIC = tuple(METADATA_CONTENT + f"Fixture shard {part}".encode() for part in range(1, 5))


def verify(stock, fixture, room):
    profile = room / "profile"
    vendor = private_dir(room / "Vulkan distribution")
    runtime = private_dir(vendor / "runtime")
    binary = runtime / "llama-server"
    expected_model = """reported_model = next(
    line[1:-1] for line in preset.read_text().splitlines() if line.startswith('[qwen3-'))
scenario = Path('scenario')"""
    body = FIXTURE.replace("scenario = Path('scenario')", expected_model).replace("else 'qwen3-coder-30b'", "else reported_model")
    body = body.replace("class Handler(BaseHTTPRequestHandler):", "class Handler(BaseHTTPRequestHandler):"
                        + CHAT_HANDLER.replace("body['model'] == 'qwen3-coder-30b'", "body['model'] == reported_model"))
    binary.write_text(f"#!{sys.executable}\n" + body)
    binary.chmod(0o700)
    router_port = unused_port()
    env = private_env(room / "runtime") | {
        "ANTIMATTER_STATE_DIR": str(profile), "ANTIMATTER_BEHOLDD_PORT": str(unused_port()),
        "ANTIMATTER_LLAMA_VULKAN_PORT": str(router_port), "ANTIMATTER_LLAMA_VULKAN_VENDOR": str(vendor),
    }
    with packaged_server(stock, room, env) as port:
        row = workload(port, MODEL)
        assert row["repoId"] == REPO and row["revision"] == REVISION and row["variantKey"] == VARIANT
        assert row["files"] == [{"path": path, "size": count, "sha256": digest}
                                for path, (count, digest) in zip(PATHS, SIZES_AND_DIGESTS)]
        assert row["bytes"] == 48410992032 and row["contextTokens"] == 262144 and row["maxOutputTokens"] == 32768
        assert row["download"] is None and row["supportsPeers"] and "projector" not in row
        bridge(port, "workloads:configure", MODEL, [], status=422)
        assert SOURCE not in sources(port)

    routes = {f"/{REPO}/resolve/{REVISION}/{file}": blob for file, blob in zip(PATHS, SYNTHETIC)}
    captures = []
    last_started = Event()
    send_last = Event()

    class Origin(BaseHTTPRequestHandler):
        def log_message(self, *_):
            pass

        def do_GET(self):
            captures.append((self.path, self.headers.get("Authorization")))
            assert self.path in routes and self.headers.get("Accept-Encoding") == "identity"
            payload = routes[self.path]
            if payload == SYNTHETIC[-1]:
                last_started.set()
                assert send_last.wait(35)
            self.send_response(200)
            self.send_header("Content-Length", str(len(payload)))
            self.end_headers()
            self.wfile.write(payload)

    def download_row(port):
        rows = bridge(port, "hub:downloads")
        assert len(rows) == 1 and rows[0]["variantKey"] == VARIANT, rows
        return rows[0]

    trust = private_dir(room / "trust")
    with tls_server(trust, Origin) as (fixture_port, names):
        env |= {"ANTIMATTER_TEST_CATALOG_PORT": str(fixture_port), "ANTIMATTER_CA_FILE": str(trust / "root.pem")}
        with packaged_server(fixture, room, env) as port:
            create_threads(port, "primary")
            bridge(port, "workloads:download", MODEL)
            assert last_started.wait(12)
            try:
                partial = download_row(port)
                assert [entry["done"] for entry in partial["files"]] == [True, True, True, False]
                assert partial["bytesDone"] == sum(map(len, SYNTHETIC[:-1]))
                assert workload(port, MODEL)["download"]["state"] == "downloading"
                assert SOURCE not in sources(port)
                bridge(port, "workloads:configure", MODEL, [], status=422)
                bridge(port, "model:set", SOURCE, MODEL, status=422)
                assert not list(runtime.glob("record-*"))
            finally:
                send_last.set()
            wait(lambda: workload(port, MODEL)["download"]["state"] == "ready", "all four pinned files checked")
            downloaded = download_row(port)
            assert downloaded["id"] == partial["id"] and [entry["done"] for entry in downloaded["files"]] == [True] * 4
            directory = Path(downloaded["root"]) / downloaded["id"]
            installed = [directory / relative for relative in PATHS]
            assert len({child.parent for child in installed}) == 1
            assert [child.read_bytes() for child in installed] == list(SYNTHETIC)
            assert all(child.stat().st_mode & 0o777 == 0o600 for child in installed)
            bridge(port, "workloads:configure", MODEL, [])
            selection = {"providerId": SOURCE, "modelId": MODEL}
            assert bridge(port, "model-workloads:activate", SOURCE, MODEL) == selection
            model = sources(port)[SOURCE]
            assert model["models"] == [{"id": MODEL, "name": "Qwen3-Coder-Next 80B", "contextWindow": 262144, "quantization": "Q4_K_M"}]
            completed(port, ticket(port, model, "verified-split", "Use the verified split workload"))
            running = control(port, "list")
            entry = json.loads((runtime / f"record-{running['pid']}.json").read_text())
            assert entry["preset"] == (
                f"version = 1\n\n[*]\nstop-timeout = 10\n\n[{MODEL}]\nmodel = {installed[0]}\n"
                "device = Vulkan0\nfit = on\nfit-ctx = 262144\nctx-size = 262144\nparallel = 1\nload-on-startup = false\n")
            first_key = Path(entry["key_file"])
            bridge(port, "hub:remove", downloaded["id"], True, status=422)

        require_port_closed(router_port)
        assert not first_key.exists()
        with packaged_server(fixture, room, env) as port:
            wait(lambda: SOURCE in sources(port), "all four proofs restored after restart")
            assert bridge(port, "model:get") == selection
            held = ticket(port, sources(port)[SOURCE], "changed-nonfirst", "Hold the router while shard three changes")
            active(port, held)
            running = control(port, "list")
            entry = json.loads((runtime / f"record-{running['pid']}.json").read_text())
            key_file = Path(entry["key_file"])
            installed[2].write_bytes(SYNTHETIC[2][:-1] + b"x")
            completed(port, held, "failed")
            wait(lambda: SOURCE not in sources(port) and not key_file.exists(), "non-first shard revoked the owned model")
            assert bridge(port, "model:get") is None
            assert workload(port, MODEL)["download"]["state"] == "failed"
            assert all(installed[index].read_bytes() == SYNTHETIC[index] for index in (0, 1, 3))
            ticket(port, model, "refused-shard-change", "Never use the incomplete workload", expected=422)
            require_port_closed(router_port)
        assert captures == [(path, None) for path in routes] and names == ["localhost"] * len(PATHS)


if __name__ == "__main__":
    parser = ArgumentParser(description=__doc__)
    for name in ("package", "compiler", "stdlib", "web"):
        parser.add_argument("--" + name, type=Path, required=True)
    args = parser.parse_args()
    build = Build(args.compiler.resolve(strict=True), args.stdlib.resolve(strict=True), args.web.resolve(strict=True))
    package = args.package.resolve(strict=True)
    with TemporaryDirectory(prefix="antimatter-split-workload-") as temporary:
        room = Path(temporary)
        extra = tuple((count, digest, blob) for (count, digest), blob in zip(SIZES_AND_DIGESTS, SYNTHETIC))
        fixture = synthetic_catalog_bundle(package, room, build, extra)
        verify(package, fixture, room)
    print("Packaged split workload verified exact shard identity, all-or-none admission, first-shard launch, restart, and non-first-file revocation.")
