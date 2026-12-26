#!/usr/bin/env python3
"""Exercise the Qwen4 preset, cold vision dispatch and revocation with disposable files."""

from argparse import ArgumentParser
from base64 import b64encode
from http.server import BaseHTTPRequestHandler
import json
from pathlib import Path
import sys
from tempfile import TemporaryDirectory

from catalog_downloads import METADATA_CONTENT
from agent_tasks import application
from chat_partial_recovery import prepare
from elf_package import bridge, packaged_server, private_env, require_port_closed, unused_port
from hosted_chat import tls_server
from image_preview import choose, image
from llama_vulkan import FIXTURE, control
from local_chat import wait_for_update
from movie_media import private_dir
from movie_workbench import OWNER
from orchestrator_execution import wait
from vulkan_prepared_workload import Build, sources, synthetic_catalog_bundle, workload
from workspace_bridge import create_threads

MODEL = "qwen4-35b-a3b-q4"
SOURCE = "workload-" + MODEL
REPO = "unsloth/Qwen4-35B-A3B-GGUF"
REVISION = "3260a77d6f04ad2a5b227b1915b6a1d148140fad"
VARIANT = "UD-Q4_K_XL/Qwen4-35B-A3B-UD-Q4_K_XL"
PROJECTOR = "mmproj-F16.gguf"
FILES = (
    (VARIANT + "-00001-of-00002.gguf", 24719106144, "df7f699db92f4950ec820c89925eb40d912ea6a4c3f0388610b37ffe8a9421e6"),
    (VARIANT + "-00002-of-00002.gguf", 11520258240, "419b93856e79a6f2338160d98d3b6b75042c57786af92c3010405b7b808dc4b4"),
    (PROJECTOR, 899283200, "3805de49141d2695d7d399ec67766b9f9d9b5f7b00050c1f3e78b3793be77ac6"),
)
CONTENT = {name: METADATA_CONTENT + name.encode() for name, _, _ in FILES}
PAGE = "qwen4-cold-start"
PNG = image(3, 2)
ROUTER = r"""
from base64 import b64decode

class Handler(BaseHTTPRequestHandler):
    def log_message(self, *_):
        pass

    def reply(self, payload):
        raw = json.dumps(payload).encode()
        self.send_response(200)
        self.send_header('Content-Type', 'application/json')
        self.send_header('Content-Length', str(len(raw)))
        self.end_headers()
        self.wfile.write(raw)

    def do_GET(self):
        assert self.path == '/v1/models'
        assert self.headers.get('Authorization') == 'Bearer ' + key
        # A cold b12986 router has an exact preset ID but no capabilities array.
        self.reply({'data': [{'id': MODEL, 'source': 'preset', 'status': {'value': 'unloaded'}}]})

    def do_POST(self):
        assert self.path == '/v1/chat/completions'
        assert self.headers.get('Authorization') == 'Bearer ' + key
        raw = self.rfile.read(int(self.headers['Content-Length']))
        assert key.encode() not in raw
        body = json.loads(raw)
        assert body['model'] == MODEL
        if body['stream']:
            # The opening turn and the image tool follow-up use the saved native effort.
            assert body['max_tokens'] == 16384 and 'reasoning_budget_tokens' not in body
            assert body['chat_template_kwargs'] == {'reasoning_effort': 'low', 'enable_thinking': True}
            assert 'reasoning_effort' not in body and 'reasoning_budget' not in body
        if not body['stream']:
            assert body['max_tokens'] == 800
            uri = body['messages'][-1]['content'][-1]['image_url']['url']
            Path('inspected.png').write_bytes(b64decode(uri.split(',', 1)[1], validate=True))
            answer = {'content': 'The fixture image is teal.'}
        elif body['messages'][-1]['role'] == 'tool':
            assert MODEL + ' on view.png (3×2)' in body['messages'][-1]['content']
            assert 'The fixture image is teal.' in body['messages'][-1]['content']
            answer = {'content': 'Qwen4 inspected the image.'}
        else:
            assert any(item['function']['name'] == 'look_at_image' for item in body['tools'])
            answer = {'tool_calls': [{'id': 'look', 'type': 'function',
                       'function': {'name': 'look_at_image', 'arguments': json.dumps({'path': 'view.png'})}}]}
        reason = 'tool_calls' if 'tool_calls' in answer else 'stop'
        self.reply({'model': MODEL, 'choices': [{'message': answer, 'finish_reason': reason}]})

with HTTPServer(('127.0.0.1', int(args[8])), Handler) as server:
    server.serve_forever()
"""


def verify(stock, fixture, root):
    profile = root / "profile"
    vendor = private_dir(root / "Vulkan fixture")
    runtime = private_dir(vendor / "runtime")
    binary = runtime / "llama-server"
    binary.write_text(f"#!{sys.executable}\nMODEL = {MODEL!r}\n" + FIXTURE.split("class Handler", 1)[0] + ROUTER)
    binary.chmod(0o700)
    exchange = root / "native" / "exchange"
    workspace = private_dir(root / "workspace")
    (workspace / "view.png").write_bytes(PNG)
    router_port = unused_port()
    env = private_env(root / "env") | {
        "ANTIMATTER_STATE_DIR": str(profile),
        "ANTIMATTER_BEHOLDD_PORT": str(unused_port()), "ANTIMATTER_LLAMA_VULKAN_PORT": str(router_port),
        "ANTIMATTER_LLAMA_VULKAN_VENDOR": str(vendor),
    }
    with packaged_server(stock, root, env) as port:
        row = workload(port, MODEL)
        files = [{"path": path, "size": size, "sha256": digest} for path, size, digest in FILES]
        assert row["repoId"] == REPO and row["revision"] == REVISION and row["variantKey"] == VARIANT
        assert row["files"] == files[:2] and row["projector"] == {"variantKey": PROJECTOR, "file": files[2]}
        assert row["bytes"] == sum(file["size"] for file in files) and row["modalities"] == ["images"]
        assert row["engine"] == "llama.cpp Vulkan b12986" and row["quantization"] == "UD-Q4_K_XL"
        assert row["download"] is None and SOURCE not in sources(port)
        bridge(port, "workloads:configure", MODEL, [], status=422)
        bridge(port, "model-workloads:setThinking", SOURCE, MODEL, None, "low", status=422)

    routes = {f"/{REPO}/resolve/{REVISION}/{name}": data for name, data in CONTENT.items()}
    seen = []

    class Catalog(BaseHTTPRequestHandler):
        def log_message(self, *_):
            pass

        def do_GET(self):
            assert self.path in routes and self.headers.get("Authorization") is None
            seen.append(self.path)
            data = routes[self.path]
            self.send_response(200)
            self.send_header("Content-Length", str(len(data)))
            self.end_headers()
            self.wfile.write(data)

    trust = private_dir(root / "trust")
    with tls_server(trust, Catalog) as (catalog, _):
        env |= {"ANTIMATTER_TEST_CATALOG_PORT": str(catalog), "ANTIMATTER_CA_FILE": str(trust / "root.pem")}
        with application(fixture, root / "native", profile, extra_env=env) as (port, _):
            create_threads(port, "primary")
            choose(port, exchange, "primary", workspace)
            assert bridge(port, "chat:renderer-ready", OWNER, PAGE)
            bridge(port, "workloads:download", MODEL)
            wait(lambda: workload(port, MODEL)["download"]["state"] == "ready", "both weights and projector checked")
            assert seen == list(routes)
            records = {item["variantKey"]: item for item in bridge(port, "hub:downloads")}
            primary, projector = records[VARIANT], records[PROJECTOR]
            assert primary["id"] != projector["id"] and projector["role"] == "projector"
            directory = Path(primary["root"]) / primary["id"]
            first, second = [directory / row[0] for row in FILES[:2]]
            projection = Path(projector["path"])
            assert [file.read_bytes() for file in (first, second, projection)] == list(CONTENT.values())
            bridge(port, "workloads:configure", MODEL, [])
            source = sources(port)[SOURCE]
            assert source["models"] == [{"id": MODEL, "name": "Qwen4 35B", "contextWindow": 131072,
                                         "quantization": "UD-Q4_K_XL", "vision": True}]
            assert not list(runtime.glob("record-*"))
            choice = bridge(port, "model-workloads:activate", SOURCE, MODEL)
            assert choice == {"providerId": SOURCE, "modelId": MODEL}
            resolved = bridge(port, "model-workloads:resolve", SOURCE, MODEL)
            assert resolved["maxOutputTokens"] == row["maxOutputTokens"] == 16384
            assert resolved["maxToolCallsPerMessage"] == row["maxToolCallsPerMessage"] == 16
            assert resolved["contextTokens"] == row["contextTokens"] == 131072
            assert resolved["thinkingLevel"] == "default"
            saved = bridge(port, "model-workloads:setThinking", SOURCE, MODEL, None, "low")
            assert saved == {**resolved, "thinkingLevel": "low"}
            for patch in ({"instructions": "Change the system prompt."}, {"contextTokens": 4096},
                          {"thinkingLevel": "off", "maxOutputTokens": 512}, {"maxToolCallsPerMessage": 1},
                          {"compaction": "drop"}, {"thinkingLevel": "unknown"}):
                bridge(port, "model-workloads:setDefaultSettings", SOURCE, MODEL, patch, status=422)
            bridge(port, "model-workloads:setThinking", SOURCE, MODEL, "other", "high", status=422)
            bridge(port, "model-workloads:setThinking", SOURCE, MODEL, None, "max", status=422)
            bridge(port, "model-workloads:setThinking", SOURCE, "qwen3-omni-30b-q8", None, "high", status=422)
            assert bridge(port, "model-workloads:resolve", SOURCE, MODEL, None) == saved
            assert not list(runtime.glob("record-*"))
            request = prepare(port, source, "Describe the image.", "qwen4-look")
            request.pop("maxTokens")
            request["accessMode"] = "read"
            turn = bridge(port, "chat:stream", request, OWNER, PAGE)
            result = wait_for_update(port, turn, 0, lambda update: update["phase"] != "running")
            assert result["phase"] == "complete" and "Qwen4 inspected the image." in json.dumps(result), result
            assert (runtime / "inspected.png").read_bytes() == PNG and b64encode(PNG).decode() not in json.dumps(result)
            running = control(port, "list")
            record = json.loads((runtime / f"record-{running['pid']}.json").read_text())
            assert record["preset"] == (
                f"version = 1\n\n[*]\nstop-timeout = 10\n\n[{MODEL}]\nmodel = {first}\nmmproj = {projection}\n"
                "device = Vulkan0\nfit = on\nfit-ctx = 131072\nctx-size = 131072\nparallel = 1\n"
                "load-mode = mmap\nlazy-mode = on\nload-on-startup = false\n")
            for owned in (primary, projector):
                bridge(port, "hub:remove", owned["id"], True, status=422)
        require_port_closed(router_port)
        with packaged_server(fixture, root, env) as port:
            wait(lambda: SOURCE in sources(port), "three verified assets restored on restart")
            assert bridge(port, "model:get") == choice
            assert bridge(port, "model-workloads:resolve", SOURCE, MODEL) == saved
            assert control(port, "start")["ready"]
            second.write_bytes(second.read_bytes()[:-1] + b"x")
            wait(lambda: SOURCE not in sources(port) and not control(port, "list")["running"], "changed second shard revoked")
            assert bridge(port, "model:get") is None
            bridge(port, "model-workloads:setThinking", SOURCE, MODEL, None, "off", status=422)
            assert projection.read_bytes() == CONTENT[PROJECTOR]


if __name__ == "__main__":
    parser = ArgumentParser(description=__doc__)
    for name in ("package", "compiler", "stdlib", "web"):
        parser.add_argument("--" + name, type=Path, required=True)
    args = parser.parse_args()
    build = Build(args.compiler.resolve(strict=True), args.stdlib.resolve(strict=True), args.web.resolve(strict=True))
    package = args.package.resolve(strict=True)
    with TemporaryDirectory(prefix="antimatter-qwen4-workload-") as directory:
        root = Path(directory)
        extra = tuple((size, digest, CONTENT[name]) for name, size, digest in FILES)
        verify(package, synthetic_catalog_bundle(package, root, build, extra), root)
    print("Qwen4 shards, projector, mapped preset, cold image look, context, restart and revocation passed.")
