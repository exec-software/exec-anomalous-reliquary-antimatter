#!/usr/bin/env python3
"""Verify independently pinned Qwen3-Omni weights and projector in packaged Chat."""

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
from llama_vulkan_chat import CHAT_HANDLER, active, completed, thinking_fields, ticket
from movie_media import private_dir
from orchestrator_execution import wait
from vulkan_prepared_workload import Build, MODEL as CODER, REPO as CODER_REPO, REVISION as CODER_REV, SOURCE as CODER_SOURCE, WEIGHT as CODER_FILE
from vulkan_prepared_workload import sources, synthetic_catalog_bundle, workload
from workspace_bridge import create_threads

MODEL = "qwen3-omni-30b-q8"
SOURCE = "workload-" + MODEL
REPO = "ggml-org/Qwen3-Omni-30B-A3B-Thinking-GGUF"
REVISION = "6807f126832efa5bce2969fec85a80594e21df9d"
WEIGHT = "Qwen3-Omni-30B-A3B-Thinking-Q8_0.gguf"
PROJECTOR = "mmproj-" + WEIGHT
WEIGHT_SIZE = 32484493632
PROJECTOR_SIZE = 1325020224
WEIGHT_SHA = "a146426ed58329962e3f9b582123d1e06dad64cb2454728d7be883bc7a5658c7"
PROJECTOR_SHA = "2bd5459571f8230a0c251d3d0dd36267753f0800ed145449a34f220a31f93898"
SYNTHETIC_WEIGHT = METADATA_CONTENT + b"synthetic omni weights"
SYNTHETIC_PROJECTOR = METADATA_CONTENT + b"synthetic independent mmproj"


def resolve(repo, revision, file):
    return f"/{repo}/resolve/{revision}/{file}"


def queued_downloads(port):
    return {item["variantKey"]: item for item in bridge(port, "hub:downloads")}


def verify(stock, fixture, room):
    profile = room / "profile"
    vendor = private_dir(room / "Vulkan runtime")
    runtime = private_dir(vendor / "runtime")
    binary = runtime / "llama-server"
    body = FIXTURE.replace("scenario = Path('scenario')", """reported_model = next(
    line[1:-1] for line in preset.read_text().splitlines() if line.startswith('[qwen3-'))
scenario = Path('scenario')""").replace("else 'qwen3-coder-30b'", "else reported_model")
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
        omni = workload(port, MODEL)
        assert omni["repoId"] == REPO and omni["revision"] == REVISION and omni["variantKey"] == WEIGHT
        assert omni["files"] == [{"path": WEIGHT, "size": WEIGHT_SIZE, "sha256": WEIGHT_SHA}]
        assert omni["projector"] == {"variantKey": PROJECTOR,
                                      "file": {"path": PROJECTOR, "size": PROJECTOR_SIZE, "sha256": PROJECTOR_SHA}}
        assert omni["bytes"] == WEIGHT_SIZE + PROJECTOR_SIZE and omni["contextTokens"] == 65536
        assert omni["modalities"] == ["images", "audio"] and omni["supportsPeers"]
        assert omni["download"] is None and SOURCE not in sources(port)
        bridge(port, "workloads:configure", MODEL, [], status=422)

    paths = {
        resolve(REPO, REVISION, WEIGHT): SYNTHETIC_WEIGHT,
        resolve(REPO, REVISION, PROJECTOR): SYNTHETIC_PROJECTOR,
        resolve(CODER_REPO, CODER_REV, CODER_FILE): METADATA_CONTENT,
    }
    captures = []
    projector_started = Event()
    release_projector = Event()

    class Origin(BaseHTTPRequestHandler):
        def log_message(self, *_):
            pass

        def do_GET(self):
            captures.append((self.path, self.headers.get("Authorization")))
            assert self.path in paths and self.headers.get("Accept-Encoding") == "identity"
            data = paths[self.path]
            if data == SYNTHETIC_PROJECTOR:
                projector_started.set()
                assert release_projector.wait(35)
            self.send_response(200)
            self.send_header("Content-Length", str(len(data)))
            self.end_headers()
            self.wfile.write(data)

    trust = private_dir(room / "trust")
    with tls_server(trust, Origin) as (fixture_port, names):
        env |= {"ANTIMATTER_TEST_CATALOG_PORT": str(fixture_port), "ANTIMATTER_CA_FILE": str(trust / "root.pem")}
        with packaged_server(fixture, room, env) as port:
            create_threads(port, "primary")
            bridge(port, "workloads:download", CODER)
            wait(lambda: workload(port, CODER)["download"]["state"] == "ready", "independent coder setup ready")
            bridge(port, "workloads:configure", CODER, [])
            bridge(port, "workloads:download", MODEL)
            assert projector_started.wait(10)
            try:
                downloads = queued_downloads(port)
                assert downloads[WEIGHT]["state"] == "ready" and downloads[PROJECTOR]["state"] == "downloading"
                partial = workload(port, MODEL)["download"]
                assert partial["state"] == "downloading" and partial["bytesDone"] == len(SYNTHETIC_WEIGHT)
                assert CODER_SOURCE in sources(port) and SOURCE not in sources(port)
                bridge(port, "workloads:configure", MODEL, [], status=422)
                bridge(port, "model-workloads:activate", SOURCE, MODEL, status=422)
                assert not list(runtime.glob("record-*"))
            finally:
                release_projector.set()
            wait(lambda: workload(port, MODEL)["download"]["state"] == "ready", "both pinned files ready")
            downloaded = queued_downloads(port)
            primary, project = downloaded[WEIGHT], downloaded[PROJECTOR]
            assert primary["id"] != project["id"] and project["role"] == "projector"
            weights, projector = Path(primary["path"]), Path(project["path"])
            assert weights.read_bytes() == SYNTHETIC_WEIGHT and projector.read_bytes() == SYNTHETIC_PROJECTOR
            assert weights.parent != projector.parent
            bridge(port, "workloads:configure", MODEL, [])
            bindings = profile / "vulkan-workload-selection.json"
            saved = json.loads(bindings.read_text())["deployments"]
            assert set(saved) == {CODER, MODEL}
            assert saved[MODEL] == {"downloadId": primary["id"], "projectorDownloadId": project["id"], "peers": []}
            assert bindings.stat().st_mode & 0o777 == 0o600
            model_choice = {"providerId": SOURCE, "modelId": MODEL}
            assert bridge(port, "model-workloads:activate", SOURCE, MODEL) == model_choice
            omni = sources(port)[SOURCE]
            assert omni["models"] == [{"id": MODEL, "name": "Qwen3-Omni 30B", "contextWindow": 65536, "quantization": "Q8_0", "vision": True}]
            defaults = bridge(port, "model-workloads:resolve", SOURCE, MODEL)
            disabled = bridge(port, "model-workloads:setDefaultSettings", SOURCE, MODEL, {"thinkingLevel": "off"})
            assert disabled == {**defaults, "thinkingLevel": "off"}
            bridge(port, "model-workloads:setThinking", CODER_SOURCE, CODER, None, "low", status=422)
            assert bridge(port, "model-workloads:resolve", CODER_SOURCE, CODER)["thinkingLevel"] == "default"
            completed(port, ticket(port, omni, "omni-initial", "Use the exact prepared Omni model"))
            status = control(port, "list")
            assert status["sourceId"] == SOURCE and status["ready"], status
            off = {"reasoning_budget_tokens": 0, "reasoning_effort": "none", "chat_template_kwargs": {"enable_thinking": False}}
            assert thinking_fields(runtime, status["pid"]) == off
            entry = json.loads((runtime / f"record-{status['pid']}.json").read_text())
            assert entry["preset"] == (
                f"version = 1\n\n[*]\nstop-timeout = 10\n\n[{MODEL}]\n" +
                f"model = {weights}\nmmproj = {projector}\ndevice = Vulkan0\nfit = on\n" +
                "fit-ctx = 65536\nctx-size = 65536\nparallel = 1\nload-on-startup = false\n")
            for owned in (primary, project):
                bridge(port, "hub:remove", owned["id"], True, status=422)
            key = Path(entry["key_file"])
            assert key.read_text().strip() not in json.dumps([omni, saved, status, bridge(port, "conversations:load")])
        require_port_closed(router_port)
        assert not key.exists()

        with packaged_server(fixture, room, env) as port:
            wait(lambda: SOURCE in sources(port) and CODER_SOURCE in sources(port), "both deployments restored after digest recheck")
            assert bridge(port, "model:get") == model_choice
            assert bridge(port, "model-workloads:resolve", SOURCE, MODEL) == disabled
            restored = sources(port)[SOURCE]
            completed(port, ticket(port, restored, "omni-restored", "Use the saved setting"))
            pid = control(port, "list")["pid"]
            assert thinking_fields(runtime, pid) == off
            bridge(port, "model-workloads:setThinking", SOURCE, MODEL, None, "high")
            completed(port, ticket(port, restored, "omni-capped", "Keep thinking within a short reply", max_tokens=128))
            assert thinking_fields(runtime, pid) == {"reasoning_budget_tokens": 127, "chat_template_kwargs": {"enable_thinking": True}}
            assert bridge(port, "model-workloads:setThinking", SOURCE, MODEL, None, "default") == defaults
            running = ticket(port, restored, "mutated-projector", "Hold the verified model while its projector changes")
            active(port, running)
            owned = control(port, "list")
            assert owned["pid"] == pid and thinking_fields(runtime, pid) == {}
            key = Path(json.loads((runtime / f"record-{owned['pid']}.json").read_text())["key_file"])
            # Exact size no longer proves anything when another inode occupies the admitted path.
            replacement = projector.with_suffix(".replacement")
            replacement.write_bytes(SYNTHETIC_PROJECTOR[:-1] + b"x")
            replacement.chmod(0o600)
            replacement.replace(projector)
            completed(port, running, "failed")
            wait(lambda: not key.exists() and SOURCE not in sources(port), "prepared router retired after projector replacement")
            assert CODER_SOURCE in sources(port) and bridge(port, "model:get") is None
            assert workload(port, MODEL)["download"]["state"] == "failed"
            assert weights.read_bytes() == SYNTHETIC_WEIGHT
            ticket(port, omni, "blocked-mutated-projector", "Do not start from substituted files", expected=422)
            bridge(port, "hub:remove", project["id"], True)
            wait(lambda: not projector.exists(), "stopped projector removed")
            assert workload(port, MODEL)["download"]["state"] == "downloading"
        assert len(captures) == len(paths) and {path for path, _ in captures} == set(paths)
        assert all(token is None for _, token in captures) and names == ["localhost"] * len(paths)


if __name__ == "__main__":
    parser = ArgumentParser(description=__doc__)
    for name in ("package", "compiler", "stdlib", "web"):
        parser.add_argument("--" + name, type=Path, required=True)
    args = parser.parse_args()
    build = Build(args.compiler.resolve(strict=True), args.stdlib.resolve(strict=True), args.web.resolve(strict=True))
    package = args.package.resolve(strict=True)
    with TemporaryDirectory(prefix="antimatter-omni-workload-") as temporary:
        room = Path(temporary)
        fixture = synthetic_catalog_bundle(package, room, build, (
            (WEIGHT_SIZE, WEIGHT_SHA, SYNTHETIC_WEIGHT), (PROJECTOR_SIZE, PROJECTOR_SHA, SYNTHETIC_PROJECTOR)))
        verify(package, fixture, room)
    print("Packaged Qwen3-Omni verified two independent assets, partial admission, owned text inference, restart, and projector revocation.")
