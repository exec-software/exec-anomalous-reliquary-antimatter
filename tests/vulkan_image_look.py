#!/usr/bin/env python3
"""Check scoped Qwen3-Omni image looks using one synthetic prepared model and PNG."""

from argparse import ArgumentParser
from base64 import b64encode
from contextlib import contextmanager, suppress
from hashlib import sha256
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
import json
from pathlib import Path
import sys
from tempfile import TemporaryDirectory
from threading import Thread

from agent_tasks import application
from chat_partial_recovery import prepare
from elf_package import bridge, request as http_request, unused_port
from hosted_chat import tls_server
from image_preview import choose, image
from llama_vulkan import FIXTURE, control
from local_chat import add_source, wait_for_update
from movie_media import private_dir
from movie_workbench import OWNER
from orchestrator_execution import wait
from vulkan_omni_workload import MODEL, PROJECTOR, PROJECTOR_SHA, PROJECTOR_SIZE, REPO, REVISION, SOURCE
from vulkan_omni_workload import SYNTHETIC_PROJECTOR, SYNTHETIC_WEIGHT, WEIGHT, WEIGHT_SHA, WEIGHT_SIZE
from vulkan_prepared_workload import Build, synthetic_catalog_bundle, workload
from workspace_bridge import create_threads

PAGE = "image-vision-page"
PARENT = "local-text-fixture"
TOOL = "look_at_image"
DESCRIPTION = "A small teal fixture."
PNG = image(3, 2)
URI = "data:image/png;base64," + b64encode(PNG).decode()
ROUTER = r"""
from base64 import b64decode
from contextlib import suppress
from hashlib import sha256
from select import select

model = next(line[1:-1] for line in preset.read_text().splitlines() if line.startswith('[qwen3-'))
assert model == 'qwen3-omni-30b-q8' and 'mmproj = ' in preset.read_text()
props_path = '/props?model=' + model

def current_mode():
    setting = Path('vision-mode')
    return setting.read_text() if setting.exists() else 'direct'

class Handler(BaseHTTPRequestHandler):
    def log_message(self, *_):
        pass

    def reply(self, payload, status=200, **headers):
        raw = json.dumps(payload).encode()
        self.send_response(status)
        self.send_header('Content-Type', 'application/json')
        self.send_header('Content-Length', str(len(raw)))
        for name, val in headers.items():
            self.send_header(name, val)
        self.end_headers()
        with suppress(BrokenPipeError, ConnectionResetError):
            self.wfile.write(raw)

    def checked(self):
        assert self.headers.get('Authorization') == 'Bearer ' + key
        assert self.headers.get('Host') == '127.0.0.1:' + args[8]

    def do_GET(self):
        self.checked()
        with Path('vision-probes').open('a') as log:
            log.write(self.path + '\n')
        vision = current_mode()
        if self.path == '/v1/models':
            row = {'id': 'foreign-model' if vision == 'wrong-model' else model}
            if vision not in ('legacy', 'legacy-denied', 'stale'):
                row['capabilities'] = ['completion'] if vision == 'text-only' else ['completion', 'vision']
            return self.reply({'object': 'list', 'data': [row]})
        assert self.path == props_path
        if vision == 'stale':
            Path('held-props').touch()
            for tick in range(300):
                if Path('release-props').exists():
                    break
                time.sleep(.01)
        return self.reply({'modalities': {'vision': vision != 'legacy-denied'}})

    def do_POST(self):
        self.checked()
        assert self.path == '/v1/chat/completions' and self.headers.get('Content-Type') == 'application/json'
        body = self.rfile.read(int(self.headers['Content-Length']))
        assert key.encode() not in body
        sent = json.loads(body)
        assert set(sent) == {'model', 'messages', 'max_tokens', 'temperature', 'stream'}
        assert sent['model'] == model and sent['stream'] is False and sent['max_tokens'] == 800 and sent['temperature'] == 0
        system, user = sent['messages']
        assert system['role'] == 'system' and 'Describe' in system['content']
        question, raster = user['content']
        assert user['role'] == 'user' and question == {'type': 'text', 'text': 'Which color?'}
        assert raster['type'] == 'image_url'
        uri = raster['image_url']['url']
        prefix, data = uri.split(',', 1)
        assert prefix == 'data:image/png;base64'
        digest = sha256(b64decode(data, validate=True)).hexdigest()
        with Path('vision-posts').open('a') as log:
            log.write(digest + '\n')
        vision = current_mode()
        if vision == 'hold':
            Path('waiting-look').touch()
            ready, _, _ = select([self.connection], [], [], 8)
            if ready and self.connection.recv(1) == b'':
                Path('cancelled-look').touch()
            return
        if vision == 'redirect':
            return self.reply({}, 307, Location='/forbidden-redirect')
        result = 'A small teal fixture.'
        if vision == 'key-echo':
            result = key
        if vision == 'image-echo':
            result = data
        payload = {'model': model, 'choices': [{'message': {'content': result}, 'finish_reason': 'stop'}]}
        return self.reply(payload)

class Loopback(HTTPServer):
    allow_reuse_address = True
with Loopback(('127.0.0.1', int(args[8])), Handler) as server:
    server.serve_forever()
"""


@contextmanager
def outer_model():
    plans = {}
    receipts = {}

    class Outer(BaseHTTPRequestHandler):
        def log_message(self, *_):
            pass

        def respond(self, data):
            content = json.dumps(data).encode()
            self.send_response(200)
            self.send_header("Content-Type", "application/json")
            self.send_header("Content-Length", str(len(content)))
            self.end_headers()
            self.wfile.write(content)

        def do_GET(self):
            assert self.path == "/v1/models"
            self.respond({"data": [{"id": PARENT}]})

        def do_POST(self):
            assert self.path == "/v1/chat/completions" and self.headers.get("Authorization") is None
            raw = self.rfile.read(int(self.headers["Content-Length"]))
            assert URI.encode() not in raw and b"image_url" not in raw
            request = json.loads(raw)
            assert request["model"] == PARENT and request["stream"]
            prompt = next(message["content"] for message in reversed(request["messages"]) if message["role"] == "user")
            if request["messages"][-1]["role"] == "tool":
                receipts[prompt] = request["messages"][-1]["content"]
                self.respond({"choices": [{"message": {"content": "Image tool settled."}, "finish_reason": "stop"}]})
                return
            path, offered = plans[prompt]
            names = {tool["function"]["name"] for tool in request.get("tools", [])}
            assert (TOOL in names) == offered, (prompt, names)
            if not names:
                self.respond({"choices": [{"message": {"content": "No tools for this conversation."}, "finish_reason": "stop"}]})
                return
            self.respond({"choices": [{"message": {"tool_calls": [{"id": "fixture-look", "type": "function",
                          "function": {"name": TOOL, "arguments": json.dumps({"path": path, "question": "Which color?"})}}]},
                          "finish_reason": "tool_calls"}]})

    with ThreadingHTTPServer(("127.0.0.1", 0), Outer) as server:
        worker = Thread(target=server.serve_forever, daemon=True)
        worker.start()
        try:
            yield f"http://127.0.0.1:{server.server_port}/v1", plans, receipts
        finally:
            server.shutdown()
            worker.join(timeout=5)


def verify(fixture, root):
    vendor = private_dir(root / "Vulkan fixture")
    runtime = private_dir(vendor / "runtime")
    synthetic_executable = runtime / "llama-server"
    synthetic_executable.write_text(f"#!{sys.executable}\n" + FIXTURE.split("class Handler", 1)[0] + ROUTER)
    synthetic_executable.chmod(0o700)
    trust = private_dir(root / "trust")
    workspace = private_dir(root / "confirmed workspace")
    alternate = private_dir(root / "alternate workspace")
    (workspace / "view.png").write_bytes(PNG)
    (workspace / "over-edge.png").write_bytes(image(1921, 2))
    (alternate / "private.png").write_bytes(PNG)
    (workspace / "outside.png").symlink_to(alternate / "private.png")
    exchange = root / "native" / "exchange"
    paths = {f"/{REPO}/resolve/{REVISION}/{WEIGHT}": SYNTHETIC_WEIGHT,
             f"/{REPO}/resolve/{REVISION}/{PROJECTOR}": SYNTHETIC_PROJECTOR}

    class Catalog(BaseHTTPRequestHandler):
        def log_message(self, *_):
            pass

        def do_GET(self):
            assert self.path in paths and self.headers.get("Authorization") is None
            payload = paths[self.path]
            self.send_response(200)
            self.send_header("Content-Length", str(len(payload)))
            self.end_headers()
            self.wfile.write(payload)

    with tls_server(trust, Catalog) as (catalog, _), outer_model() as (endpoint, plans, receipts):
        env = {
            "ANTIMATTER_BEHOLDD_PORT": str(unused_port()), "ANTIMATTER_LLAMA_VULKAN_PORT": str(unused_port()),
            "ANTIMATTER_LLAMA_VULKAN_VENDOR": str(vendor), "ANTIMATTER_TEST_CATALOG_PORT": str(catalog),
            "ANTIMATTER_CA_FILE": str(trust / "root.pem"),
        }
        with application(fixture, root / "native", root / "profile", extra_env=env) as (port, _):
            create_threads(port, "primary", "stale", "unbound", "screenshots")
            choose(port, exchange, "primary", workspace)
            choose(port, exchange, "stale", workspace)
            source = add_source(port, endpoint, PARENT)
            assert bridge(port, "chat:renderer-ready", OWNER, PAGE)
            bridge(port, "workloads:download", MODEL)
            wait(lambda: workload(port, MODEL)["download"]["state"] == "ready", "prepared vision assets", seconds=20)
            bridge(port, "workloads:configure", MODEL, [])
            bridge(port, "model-workloads:activate", SOURCE, MODEL)
            assert control(port, "start")["ready"]

            def intent(label, path="view.png", *, offered=True, thread="primary"):
                plans[label] = (path, offered)
                request = prepare(port, source, label, label, thread)
                request["accessMode"] = "read"
                return bridge(port, "chat:stream", request, OWNER, PAGE)

            def finished(token, phase="complete"):
                result = wait_for_update(port, token, 0, lambda row: row["phase"] != "running")
                assert result["phase"] == phase, result
                combined = json.dumps(result)
                assert URI not in combined and b64encode(PNG).decode() not in combined
                return combined

            def lines(name):
                path = runtime / name
                return path.read_text().splitlines() if path.is_file() else []

            props = "/props?model=" + MODEL
            baseline_probes = lines("vision-probes")
            assert baseline_probes and set(baseline_probes) == {"/v1/models"}
            for mode in ("direct", "legacy"):
                (runtime / "vision-mode").write_text(mode)
                assert DESCRIPTION in finished(intent(mode))
                assert DESCRIPTION in receipts[mode] and "view.png (3×2)" in receipts[mode]
            assert lines("vision-probes").count(props) == 1
            assert lines("vision-posts") == [sha256(PNG).hexdigest()] * 2
            for mode in ("text-only", "legacy-denied", "wrong-model"):
                (runtime / "vision-mode").write_text(mode)
                finished(intent(mode))
                assert "did not confirm image support" in receipts[mode]
            assert lines("vision-probes").count(props) == 2 and len(lines("vision-posts")) == 2

            (runtime / "vision-mode").write_text("direct")
            for label, path in (("symlink", "outside.png"), ("escaped", str(alternate / "private.png")), ("oversize", "over-edge.png")):
                finished(intent(label, path))
                assert DESCRIPTION not in receipts[label]
            assert len(lines("vision-posts")) == 2
            finished(intent("unbound", offered=False, thread="unbound"))
            assert len(lines("vision-posts")) == 2

            for mode in ("redirect", "key-echo", "image-echo"):
                (runtime / "vision-mode").write_text(mode)
                finished(intent(mode))
                assert "not complete successfully" in receipts[mode] or "did not return a readable" in receipts[mode]
            assert "/forbidden-redirect" not in lines("vision-probes")

            (runtime / "vision-mode").write_text("stale")
            token = intent("stale", thread="stale")
            wait((runtime / "held-props").is_file, "capability reply pending")
            moved = root / "temporarily moved workspace"
            workspace.rename(moved)
            workspace.mkdir(mode=0o700)
            try:
                (workspace / "view.png").write_bytes(image(4, 3))
                (runtime / "release-props").touch()
                finished(token)
                assert "workspace or owned vision model changed" in receipts["stale"]
                assert len(lines("vision-posts")) == 5
            finally:
                (workspace / "view.png").unlink()
                workspace.rmdir()
                moved.rename(workspace)

            (runtime / "vision-mode").write_text("hold")
            token = intent("stop-look")
            wait((runtime / "waiting-look").is_file, "the router received the image before cancellation")
            assert bridge(port, "chat:cancel", token["id"], token["receipt"])
            finished(token, "cancelled")
            wait((runtime / "cancelled-look").is_file, "cancellation closed the owned image exchange")
            assert "stop-look" not in receipts and len(lines("vision-posts")) == 6
            assert not (runtime / "fixture-error.log").exists()

            def upload(operation, payload, owner=OWNER, origin=None):
                status, body = http_request(port, "POST", "/api/chat-image", body=payload, headers={
                    "Origin": origin or f"http://127.0.0.1:{port}", "Content-Type": "application/octet-stream",
                    "X-Antimatter-Window": owner, "X-Antimatter-Operation": operation,
                })
                return status, json.loads(body)

            assert upload("inspect", PNG)[1]["result"] == "image/png"
            assert upload("inspect", b"not an image")[0] != 200
            assert upload("inspect", image(16385, 1))[0] != 200
            assert upload("save", image(1921, 2))[0] != 200
            assert upload("save", PNG, owner="f" * 48)[0] == 403
            assert upload("save", PNG, origin="http://untrusted.invalid")[0] == 403
            status, saved = upload("save", PNG)
            assert status == 200, saved
            attachment = {**saved["result"], "name": "Teal fixture.png"}
            asset = attachment["imageAssetId"]
            assert asset == sha256(PNG).hexdigest() and attachment["content"] == "" and attachment["size"] == len(PNG)
            same = upload("save", PNG)[1]["result"]
            assert same["imageAssetId"] == asset and same["id"] != attachment["id"]

            images = root / "profile" / "chat-images"
            stored = images / f"{asset}.png"
            assert stored.read_bytes() == PNG and stored.stat().st_mode & 0o777 == 0o600
            assert images.stat().st_mode & 0o777 == 0o700
            def thumbnail(id, owner=OWNER):
                return http_request(port, "POST", "/api/bridge", body=json.dumps({
                    "channel": "chat-attachments:image-thumbnail", "args": [id, owner],
                }), headers={"Origin": f"http://127.0.0.1:{port}", "Content-Type": "application/json"})
            assert thumbnail(asset) == (200, PNG)
            assert thumbnail(asset, "f" * 48)[0] == 403
            assert thumbnail("../view.png")[0] == 422

            (runtime / "vision-mode").write_text("direct")
            path = f"chat-image:{asset}"
            finished(intent("unrelated-attachment", path))
            assert "unavailable in this chat" in receipts["unrelated-attachment"]
            assert len(lines("vision-posts")) == 6

            document = bridge(port, "conversations:load")
            thread = next(row for row in document["threads"] if row["id"] == "screenshots")
            thread["messages"].append({"id": "attached-image", "role": "user", "content": "", "attachments": [attachment]})
            bridge(port, "conversations:save", document)
            finished(intent("attached-screenshot", path, thread="screenshots"))
            assert "the chat screenshot (3×2)" in receipts["attached-screenshot"]
            assert len(lines("vision-posts")) == 7 and lines("vision-posts")[-1] == asset

            stored.write_bytes(image(4, 3))
            assert thumbnail(asset)[0] == 422
            finished(intent("damaged-screenshot", path, thread="screenshots"))
            assert "unavailable" in receipts["damaged-screenshot"]
            assert len(lines("vision-posts")) == 7


if __name__ == "__main__":
    parser = ArgumentParser(description=__doc__)
    for name in ("package", "compiler", "stdlib", "web"):
        parser.add_argument("--" + name, type=Path, required=True)
    args = parser.parse_args()
    build = Build(args.compiler.resolve(strict=True), args.stdlib.resolve(strict=True), args.web.resolve(strict=True))
    with TemporaryDirectory(prefix="antimatter-vulkan-image-look-") as directory:
        root = Path(directory)
        fixture = synthetic_catalog_bundle(args.package.resolve(strict=True), root, build, (
            (WEIGHT_SIZE, WEIGHT_SHA, SYNTHETIC_WEIGHT), (PROJECTOR_SIZE, PROJECTOR_SHA, SYNTHETIC_PROJECTOR)))
        verify(fixture, root)
    print("Scoped Qwen3-Omni PNG look passed in the packaged ELF with private inventory, props, and Chat Completion fixtures.")
