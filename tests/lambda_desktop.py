"""Exercise the packaged desktop, its private profile, and two independent NIL servers."""
from argparse import ArgumentParser
from contextlib import contextmanager
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
import json
from threading import Thread
import time
from pathlib import Path
import subprocess
from tempfile import TemporaryDirectory

from agent_tasks import application
from local_chat import add_source, MODEL
from workspace_bridge import create_threads
from desktop_window_actions import until
from dimension_settings import SELECT
from elf_package import HOST, bridge
from movie_media import private_dir
from movie_workbench import OWNER
from remote_desktop_view import chromium


@contextmanager
def chat_source(*, prefill=False):
    class Source(BaseHTTPRequestHandler):
        def log_message(self, *_):
            pass

        def do_GET(self):
            assert self.path == "/v1/models"
            self.send_response(200)
            self.send_header("Content-Type", "application/json")
            self.end_headers()
            self.wfile.write(json.dumps({"data": [{"id": MODEL}]}).encode())

        def do_POST(self):
            assert self.path == "/v1/chat/completions"
            request = json.loads(self.rfile.read(int(self.headers["Content-Length"])))
            assert request["model"] == MODEL and request["stream"]
            assert request["messages"][-1]["content"] == "Unsent λ draft"
            self.send_response(200)
            self.send_header("Content-Type", "text/event-stream")
            self.end_headers()
            if prefill:
                assert request.get("return_progress") is True
                event = {"choices": [{"delta": {"role": "assistant", "content": None}, "finish_reason": None}],
                         "prompt_progress": {"total": 100, "cache": 12, "processed": 37, "time_ms": 23.5}}
                self.wfile.write(b"data: " + json.dumps(event).encode() + b"\n\n")
                self.wfile.flush()
                time.sleep(1.5)
            for index, text in enumerate(["Stream begins", *[" · " + str(i) for i in range(64)], " · finished"]):
                event = {"choices": [{"delta": {"content": text}, "finish_reason": None}]}
                self.wfile.write(b"data: " + json.dumps(event).encode() + b"\n\n")
                self.wfile.flush()
                if index == 0:
                    time.sleep(1.5)
            self.wfile.write(b'data: {"choices":[{"delta":{},"finish_reason":"stop"}]}\n\ndata: [DONE]\n\n')

    with ThreadingHTTPServer(("127.0.0.1", 0), Source) as server:
        worker = Thread(target=server.serve_forever, daemon=True)
        worker.start()
        try:
            yield server.server_port
        finally:
            server.shutdown()
            worker.join(timeout=5)


def matrix(port, session, sdk):
    bridge(port, "matrix:start", "invalid", "ignored", status=403)
    ready = bridge(port, "matrix:toolchain", OWNER)
    if not sdk:
        assert not ready["available"], ready
        bridge(port, "matrix:start", OWNER, "ignored", status=422)
        return
    assert ready["available"] and ready["root"] == str(sdk), ready
    for source, outcome in (
        ("book desktop.demo\nmain returns number begin paragraph\n    give 55\nend paragraph\n", "ran"),
        ("book desktop.demo\nthis is invalid\n", "invalid"),
    ):
        token = bridge(port, "matrix:start", OWNER, source)
        bridge(port, "matrix:poll", "invalid", token, status=403)
        bridge(port, "matrix:poll", OWNER, "another-job", status=422)
        result = until(lambda: bridge(port, "matrix:poll", OWNER, token), "Matrix result", timeout=25)
        assert result["outcome"] == outcome, result
        if outcome == "ran":
            assert result["status"] == 55, result
        else:
            assert result["raw"].strip(), result
        assert not (session / token).exists()
        bridge(port, "matrix:poll", OWNER, token, status=422)


def matrix_sdk_locations(package, root, sdk):
    home = private_dir(root / "sdk-home")
    profile = private_dir(root / "sdk-profile")
    locations = [base / name / "sdk" for name in ("exec-nilf", "exec-nil-framework")
                 for base in (home / "Desktop", home)]
    for location in locations:
        location.parent.mkdir(parents=True)
        location.symlink_to(sdk, target_is_directory=True)
    # Each restart removes the previous winner, including the explicit override.
    for index, expected in enumerate([sdk, *locations]):
        env = {"HOME": str(home)}
        if expected == sdk:
            env["ANTIMATTER_NIL_SDK"] = str(sdk)
        with application(package, root / f"sdk-{index}", profile, extra_env=env) as (port, _):
            ready = bridge(port, "matrix:toolchain", OWNER)
            assert ready["available"] and ready["root"] == str(expected), ready
        if expected != sdk:
            expected.unlink()


def relay(hub, client):
    bridge(hub, "lambda-relay:status", "invalid", status=403)
    bridge(hub, "lambda-relay:send", OWNER, {}, status=422)
    here = bridge(hub, "lambda-relay:status", OWNER)
    assert here["role"] == "hub", here
    there = bridge(client, "lambda-relay:status", OWNER)
    assert there["role"] == "client", there
    until(lambda: bridge(hub, "lambda-relay:status", OWNER)["peers"] == 1, "Peer registration")
    for sender, receiver, origin in ((hub, client, here), (client, hub, there)):
        item = {"channel": "example", "from": "fixture", "at": 45, "value": {"sample": "λ\nvalue"}}
        bridge(sender, "lambda-relay:send", OWNER, item | {"origin": "forged"})
        messages = until(lambda: bridge(receiver, "lambda-relay:receive", OWNER), "Carried value")
        assert messages == [item | {"origin": origin["instance"]}], messages
        assert bridge(sender, "lambda-relay:receive", OWNER) == []


def check(package, root, sdk, chrome, node=None):
    runtime = private_dir(root / "shared")
    profile = private_dir(root / "profile")
    env = {"XDG_RUNTIME_DIR": str(runtime)}
    if sdk:
        env["ANTIMATTER_NIL_SDK"] = str(sdk)
    with application(package, root / "peer", private_dir(root / "other"), extra_env=env) as (peer, _):
        with application(package, root / "first", profile, extra_env=env) as (port, _):
            assert bridge(port, "surface:get") == "lambda"
            bridge(port, SELECT, OWNER, {"surface": "unknown"}, status=422)
            assert bridge(port, SELECT, OWNER, {"surface": "legacy"}) == "legacy"
            assert bridge(peer, "surface:get") == "lambda"
            assert bridge(port, "surface:layout") == {}
            bridge(port, "surface:save-layout", "bad", status=422)
            assert bridge(port, "surface:save-layout", {"antimatter.lambda.snap": "on"})
            assert bridge(peer, "surface:layout") == {}
            matrix(port, root / "first/session", sdk)
            relay(port, peer)
        until(lambda: bridge(peer, "lambda-relay:status", OWNER)["role"] == "hub", "Hub replacement")
    with chat_source(prefill=True) as upstream, application(package, root / "second", profile, extra_env=env) as (port, _):
        assert bridge(port, "surface:get") == "legacy"
        assert bridge(port, "surface:layout") == {"antimatter.lambda.snap": "on"}
        (profile / "desktop-surface.json").write_text("{")
        assert bridge(port, "surface:get") == "legacy"
        assert bridge(port, SELECT, OWNER, {"surface": "lambda"}) == "lambda"
        if chrome:
            bridge(port, "setup:complete")
            provider = add_source(port, f"http://127.0.0.1:{upstream}/v1", MODEL)["id"]
            create_threads(port, "lambda-draft")
            store = bridge(port, "conversations:load")
            store["threads"][0].update(providerId=provider, modelId=MODEL)
            bridge(port, "conversations:save", store)
            with chromium(root, chrome) as debugger:
                subprocess.run([node or package / "vendor/nodejs/bin/node", Path(__file__).with_suffix(".mjs"),
                                debugger, f"http://{HOST}:{port}/", OWNER], check=True, timeout=75)
            assert bridge(port, "surface:get") == "lambda"
            rows = bridge(port, "conversations:load")["threads"][0]["messages"]
            assert [item["content"] for item in rows] == [
                "Unsent λ draft", "Stream begins" + "".join(f" · {i}" for i in range(64)) + " · finished",
            ]
    print("Lambda profile, Matrix cards, and private two-instance relay passed.")


if __name__ == "__main__":
    parser = ArgumentParser()
    parser.add_argument("package", type=Path)
    parser.add_argument("--sdk", type=Path)
    parser.add_argument("--chrome", type=Path)
    parser.add_argument("--node", type=Path, help="Node.js 22 executable for builds without a bundled Node runtime")
    args = parser.parse_args()
    with TemporaryDirectory(prefix="lambda-") as folder:
        package = args.package.resolve()
        sdk = args.sdk and args.sdk.resolve()
        if sdk:
            matrix_sdk_locations(package, Path(folder), sdk)
        check(package, Path(folder), sdk, args.chrome, args.node)
