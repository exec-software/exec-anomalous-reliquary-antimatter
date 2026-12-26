#!/usr/bin/env python3
"""Verify the pinned prepared workload without real downloads, weights, or a GPU."""

from argparse import ArgumentParser
from dataclasses import dataclass
from hashlib import sha256
from http.server import BaseHTTPRequestHandler
import json
from pathlib import Path
import shutil
import subprocess
import sys
from tempfile import TemporaryDirectory

from catalog_downloads import METADATA_CONTENT
from elf_package import HOST, bridge, packaged_server, private_env, require_port_closed, unused_port
from hosted_chat import tls_server
from llama_vulkan import FIXTURE, MODEL as COMPATIBILITY, control
from llama_vulkan_chat import CHAT_HANDLER, active, completed, ticket
from movie_media import private_dir
from orchestrator_execution import wait
from workspace_bridge import create_threads

ROOT = Path(__file__).resolve().parents[1]
REPO = "lmstudio-community/Qwen3-Coder-30B-A3B-Instruct-GGUF"
REVISION = "e9eb3e611bdcd5842e021c014b392c70746da574"
WEIGHT = "Qwen3-Coder-30B-A3B-Instruct-Q8_0.gguf"
DIGEST = "a4a0207f4653bfece73d9818c83acf714f5593525fe3aab7026347fd73090fcc"
REAL_SIZE = 32483934528
MODEL = "qwen3-coder-30b-q8"
SOURCE = "workload-" + MODEL
COMPAT_SOURCE = "bundled-llama-vulkan"


@dataclass
class Build:
    compiler: Path
    stdlib: Path
    web: Path


def synthetic_catalog_bundle(original, room, build, extra=()):
    # The installed catalog has no trust override. Recompile only its pinned byte identity
    # in a separate synthetic archive, keeping the production routes and model ID.
    fixture = room / "fixture-package"
    shutil.copytree(original, fixture)
    backend = room / "backend"
    shutil.copytree(ROOT / "backend", backend)
    module = backend / "antimatter/prepared_workload.matrix"
    source = module.read_text()
    for size, digest, content in ((REAL_SIZE, DIGEST, METADATA_CONTENT), *extra):
        assert source.count(str(size)) == source.count(digest) == 1
        source = source.replace(str(size), str(len(content))).replace(digest, sha256(content).hexdigest())
    module.write_text(source)
    target = fixture / "share/antimatter/server.nil"
    subprocess.run([build.compiler, "--quiet", "--emit-binary-nil", "--no-bundle",
                    "-I", build.stdlib, "-I", build.web / "src", "-I", backend, "-o", target, backend / "main.matrix"],
                   cwd=ROOT, check=True, timeout=90)
    return fixture


def workload(port, model=MODEL):
    rows = bridge(port, "workloads:list")
    return next(row for row in rows if row["id"] == model)


def sources(port):
    return {source["id"]: source for source in bridge(port, "providers:list")}


def verify(bundle, fixture, room):
    target_port = unused_port()
    profile = room / "profile"
    vendor = private_dir(room / "Vulkan distribution")
    runtime = private_dir(vendor / "runtime")
    compatibility_model = room / "Compatibility checkpoint.gguf"
    compatibility_model.write_bytes(b"GGUF placeholder for compatibility")
    exe = runtime / "llama-server"
    body = FIXTURE.replace("scenario = Path('scenario')", """reported_model = next(
    line[1:-1] for line in preset.read_text().splitlines() if line.startswith('[qwen3-coder-'))
scenario = Path('scenario')""").replace("else 'qwen3-coder-30b'", "else reported_model")
    body = body.replace("class Handler(BaseHTTPRequestHandler):", "class Handler(BaseHTTPRequestHandler):"
                        + CHAT_HANDLER.replace("body['model'] == 'qwen3-coder-30b'", "body['model'] == reported_model"))
    exe.write_text(f"#!{sys.executable}\n" + body)
    exe.chmod(0o700)
    env = private_env(room / "runtime") | {
        "ANTIMATTER_STATE_DIR": str(profile), "ANTIMATTER_BEHOLDD_PORT": str(unused_port()),
        "ANTIMATTER_LLAMA_VULKAN_PORT": str(target_port), "ANTIMATTER_LLAMA_VULKAN_VENDOR": str(vendor),
        "ANTIMATTER_LLAMA_VULKAN_MODEL": str(compatibility_model),
    }
    with packaged_server(bundle, room, env) as port:
        item = workload(port)
        assert item["repoId"] == REPO and item["revision"] == REVISION and item["variantKey"] == WEIGHT
        assert item["files"] == [{"path": WEIGHT, "size": REAL_SIZE, "sha256": DIGEST}]
        assert item["download"] is None and "deployment" not in item
        bridge(port, "workloads:configure", MODEL, [], status=422)
        bridge(port, "model:set", SOURCE, MODEL, status=422)
        assert SOURCE not in sources(port)
    trust = private_dir(room / "trust")
    expected_download = f"/{REPO}/resolve/{REVISION}/{WEIGHT}"
    downloads = []

    class Origin(BaseHTTPRequestHandler):
        def log_message(self, *_):
            pass

        def do_GET(self):
            downloads.append((self.path, self.headers.get("Authorization")))
            assert self.path == expected_download and self.headers.get("Accept-Encoding") == "identity"
            self.send_response(200)
            self.send_header("Content-Length", str(len(METADATA_CONTENT)))
            self.end_headers()
            self.wfile.write(METADATA_CONTENT)

    with tls_server(trust, Origin) as (fixture_port, names):
        env |= {"ANTIMATTER_TEST_CATALOG_PORT": str(fixture_port), "ANTIMATTER_CA_FILE": str(trust / "root.pem")}
        with packaged_server(fixture, room, env) as port:
            create_threads(port, "primary")
            assert workload(port)["download"] is None
            bridge(port, "workloads:download", "unreviewed", status=422)
            assert not downloads and not list(runtime.glob("record-*"))
            queued = bridge(port, "workloads:download", MODEL)
            identity = queued[0]["download"]["id"]
            assert queued[0]["download"]["state"] == "queued"
            wait(lambda: workload(port)["download"]["state"] == "ready", "pinned asset downloaded and witnessed")
            assert SOURCE not in sources(port)
            assert workload(port)["supportsPeers"] and not workload(port)["requiresPeers"]
            peers = ["gpu1.test:50052", "[::1]:50053"]
            for invalid in [None, "gpu1.test:1", [1], ["host:0"], ["host:65536"], ["host"],
                            ["host:1\nmodel = bad"], ["gpu1:1,gpu2:2"], ["host:1"] * 9]:
                bridge(port, "workloads:configure", MODEL, invalid, status=422)
            assert SOURCE not in sources(port)
            assert bridge(port, "workloads:configure", MODEL, ["a:1"] * 8)[0]["deployment"]["peers"] == ["a:1"] * 8
            configured = bridge(port, "workloads:configure", MODEL, [])
            assert configured == bridge(port, "workloads:configure", MODEL, [])
            assert configured[0]["deployment"] == {"sourceId": SOURCE, "modelId": MODEL, "peers": []}
            weight = Path(configured[0]["download"]["path"])
            assert weight.read_bytes() == METADATA_CONTENT and weight.stat().st_mode & 0o777 == 0o600
            assert not list(runtime.glob("record-*"))
            available = sources(port)
            prepared, compat = available[SOURCE], available[COMPAT_SOURCE]
            assert prepared["baseUrl"] == f"http://{HOST}:{target_port}/v1"
            assert prepared["models"] == [{"id": MODEL, "name": "Qwen3-Coder 30B", "contextWindow": 32768, "quantization": "Q8_0"}]
            assert not prepared["credentialConfigured"] and "apiKey" not in prepared

            held = ticket(port, compat, "compat-held", "Hold compatibility before switching")
            active(port, held)
            first = control(port, "list")["pid"]
            first_key = Path(json.loads((runtime / f"record-{first}.json").read_text())["key_file"])
            ticket(port, prepared, "refused", "Different model cannot interrupt", expected=422)
            assert bridge(port, "chat:cancel", held["id"], held["receipt"]) is True
            completed(port, held, "cancelled")

            selected = {"providerId": SOURCE, "modelId": MODEL}
            assert bridge(port, "model-workloads:activate", SOURCE, MODEL) == selected
            completed(port, ticket(port, prepared, "prepared-turn", "Send to the prepared checkpoint"))
            second = control(port, "list")
            assert second["sourceId"] == SOURCE and second["pid"] != first and not first_key.exists()
            entry = json.loads((runtime / f"record-{second['pid']}.json").read_text())
            assert entry["preset"] == (
                f"version = 1\n\n[*]\nstop-timeout = 10\n\n[{MODEL}]\nmodel = {weight}\n"
                "device = Vulkan0\nfit = on\nfit-ctx = 32768\nctx-size = 32768\nparallel = 1\nload-on-startup = false\n")
            key = Path(entry["key_file"])
            assert key.read_text().strip() not in json.dumps([available, configured, second, bridge(port, "conversations:load")])
            bridge(port, "hub:remove", identity, True, status=422)
            held = ticket(port, prepared, "held-prepared", "Hold the current workload")
            active(port, held)
            bridge(port, "workloads:configure", MODEL, peers, status=422)
            assert workload(port)["deployment"]["peers"] == []
            assert bridge(port, "chat:cancel", held["id"], held["receipt"]) is True
            completed(port, held, "cancelled")
            configured = bridge(port, "workloads:configure", MODEL, peers)
            assert configured[0]["deployment"]["peers"] == peers
            assert bridge(port, "workloads:configure", MODEL, peers) == configured
            completed(port, ticket(port, prepared, "new-peers", "Use the updated workload"))
            changed = control(port, "list")
            assert changed["pid"] != second["pid"] and not key.exists()
            switched = json.loads((runtime / f"record-{changed['pid']}.json").read_text())
            assert switched["preset"] == entry["preset"].replace("device = Vulkan0", "rpc = " + ",".join(peers))
            assert peers[0] not in json.dumps([sources(port), changed, bridge(port, "conversations:load")])
            key = Path(switched["key_file"])

        require_port_closed(target_port)
        assert not key.exists()
        selection = profile / "vulkan-workload-selection.json"
        persisted = selection.read_text()
        damaged = json.loads(persisted)
        damaged["deployments"][MODEL]["peers"] = ["host:1\nmodel = bad"]
        selection.write_text(json.dumps(damaged))
        with packaged_server(fixture, room, env) as port:
            wait(lambda: workload(port)["download"]["state"] == "ready", "weights reverified")
            assert SOURCE not in sources(port) and "deployment" not in workload(port)
            bridge(port, "workloads:configure", MODEL, [], status=422)
        selection.write_text(persisted)
        with packaged_server(fixture, room, env) as port:
            wait(lambda: SOURCE in sources(port), "saved workload reverified after process exit")
            assert bridge(port, "model:get") == selected
            completed(port, ticket(port, sources(port)[SOURCE], "restored-turn", "Restore exact verified weights"))
            live = control(port, "list")
            assert workload(port)["deployment"]["peers"] == peers
            restored = json.loads((runtime / f"record-{live['pid']}.json").read_text())
            assert restored["preset"] == switched["preset"]
            key = Path(restored["key_file"])
            weight.write_bytes(METADATA_CONTENT[:-1] + b"x")
            wait(lambda: SOURCE not in sources(port) and not key.exists(), "digest witness revokes changed live workload")
            assert bridge(port, "model:get") is None
            ticket(port, prepared, "changed-turn", "Never send to changed weights", expected=422)
            assert workload(port)["download"]["state"] == "failed"
            require_port_closed(target_port)
            bridge(port, "hub:remove", identity, True)
            wait(lambda: not weight.exists(), "a stopped workload can be removed")
        assert downloads == [(expected_download, None)] and names == ["localhost"], (downloads, names)


if __name__ == "__main__":
    parser = ArgumentParser(description=__doc__)
    for name in ("package", "compiler", "stdlib", "web"):
        parser.add_argument("--" + name, type=Path, required=True)
    options = parser.parse_args()
    with TemporaryDirectory(prefix="antimatter-prepared-workload-") as temporary:
        root = Path(temporary)
        package = options.package.resolve(strict=True)
        compiler = Build(options.compiler.resolve(strict=True), options.stdlib.resolve(strict=True), options.web.resolve(strict=True))
        verify(package, synthetic_catalog_bundle(package, root, compiler), root)
    print("Packaged prepared workload verified trusted download, explicit setup, owned model switching, restart, and changed-file revocation.")
