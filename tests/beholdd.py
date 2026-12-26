#!/usr/bin/env python3
"""Test Beholdd lifecycle using private fixture processes and loopback listeners."""

from argparse import ArgumentParser
from concurrent.futures import ThreadPoolExecutor
from contextlib import contextmanager
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
import json
from pathlib import Path
import shutil
import sys
from threading import Thread
import tempfile
import time

from elf_package import packaged_server, private_env, request, require_port_closed, unused_port
from smoke import serve


HOST = "127.0.0.1"
MODEL_LIST = {"object": "list", "data": [{"id": "fixture-model"}]}
FIXTURE = """
from argparse import ArgumentParser
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
import json
import os
from pathlib import Path
import signal
import sys
import time
from threading import Thread

parser = ArgumentParser()
parser.add_argument("action", choices=["serve"])
parser.add_argument("--config", required=True, type=Path)
parser.add_argument("--host", required=True, choices=["127.0.0.1"])
parser.add_argument("--port", required=True, type=int)
args = parser.parse_args()
assert not any(os.isatty(descriptor) for descriptor in range(3))
assert os.read(0, 1) == b""
config = json.loads(args.config.read_text())
assert args.port == config["port"]
directory = Path(config["directory"])
pid = os.getpid()

def stop(*_):
    if config.get("shutdownDelay"):
        (directory / f"stopping-{pid}").touch()
        time.sleep(config["shutdownDelay"])
    (directory / f"stopped-{pid}").touch()
    sys.exit(0)

signal.signal(signal.SIGTERM, stop)
(directory / f"started-{pid}").write_text(json.dumps(sys.argv[1:]))
print("fixture standard output", flush=True)
print("fixture standard error", file=sys.stderr, flush=True)

if config.get("hold"):
    while True:
        signal.pause()

class Handler(BaseHTTPRequestHandler):
    def document(self, data):
        body = json.dumps(data).encode()
        self.send_response(200)
        self.send_header("Content-Type", "application/json")
        self.send_header("Content-Length", str(len(body)))
        self.end_headers()
        self.wfile.write(body)

    def do_GET(self):
        assert self.path == "/v1/models"
        gate = config.get("readyGate")
        if gate and not Path(gate).is_file():
            self.send_error(503)
            return
        self.document({"object": "list", "data": [{"id": "fixture-model"}]})

    def do_POST(self):
        assert self.path in ("/chat/completions", "/v1/chat/completions"), self.path
        payload = json.loads(self.rfile.read(int(self.headers["Content-Length"])))
        assert payload["model"] == "fixture-model"
        prompt = payload["messages"][-1]["content"]
        if prompt == "Hold chat." or prompt == "Hold rewrite.":
            marker = directory / ("chat-active" if payload["stream"] else "rewrite-active")
            marker.touch()
            limit = time.monotonic() + 10
            while time.monotonic() < limit and not (directory / "finish-inference").exists():
                time.sleep(0.025)
        try:
            self.document({"choices": [{"message": {"content": "Fixture reply."}, "finish_reason": "stop"}]})
        except (BrokenPipeError, ConnectionResetError):
            pass

    def log_message(self, *args):
        pass

def release_listener(server, flag):
    while not Path(flag).is_file():
        time.sleep(0.025)
    server.shutdown()

time.sleep(0.2)
with ThreadingHTTPServer((args.host, args.port), Handler) as server:
    release = config.get("releaseListener")
    if release:
        Thread(target=release_listener, args=(server, release), daemon=True).start()
    server.serve_forever()
(directory / f"released-{pid}").touch()
while True:
    signal.pause()
"""


def call(port, action, *arguments, expected=200):
    status, payload = request(port, "POST", "/api/bridge", timeout=20, headers={
        "Content-Type": "application/json",
        "Origin": f"http://{HOST}:{port}",
    }, body=json.dumps({"channel": f"beholdd:{action}", "args": arguments}))
    assert status == expected, (action, status, payload)
    reply = json.loads(payload)
    assert reply["ok"] is (expected == 200), reply
    return reply["result"] if expected == 200 else reply["error"]


@contextmanager
def listener(payload, port=0):
    body = json.dumps(payload).encode()

    class Handler(BaseHTTPRequestHandler):
        def do_GET(self):
            assert self.path == "/v1/models"
            self.send_response(200)
            self.send_header("Content-Type", "application/json")
            self.send_header("Content-Length", str(len(body)))
            self.end_headers()
            self.wfile.write(body)

        def log_message(self, *args):
            pass

    with ThreadingHTTPServer((HOST, port), Handler) as server:
        worker = Thread(target=server.serve_forever, daemon=True)
        worker.start()
        try:
            yield server.server_port
        finally:
            server.shutdown()
            worker.join(5)


def wait_for(check):
    deadline = time.monotonic() + 4
    while time.monotonic() < deadline:
        result = check()
        if result:
            return result
        time.sleep(0.025)
    raise AssertionError("Fixture condition timed out")


def main():
    parser = ArgumentParser(description=__doc__)
    parser.add_argument("--package", type=Path)
    package = parser.parse_args().package
    if package:
        package = package.resolve(strict=True)
    with tempfile.TemporaryDirectory(prefix="beholdd-parity-") as scratch:
        root = Path(scratch)
        env = private_env(root)
        config_home = root / "profile with spaces"
        config_home.mkdir()
        config = config_home / "config.v2.yaml"
        (config_home / "config.yaml").write_text("legacy: true\n")
        distribution = root / "fixture installation"
        executable = distribution / "bin/beholdd"
        executable.parent.mkdir(parents=True)
        executable.write_text(f"#!{sys.executable}\n" + FIXTURE)
        executable.chmod(0o700)
        manifest = {"version": "fixture", "runtime": "fixture"}
        (distribution / "manifest.json").write_text(json.dumps(manifest))
        example = distribution / "share/config.example.yaml"
        example.parent.mkdir()
        example.write_text("example: true\n")
        env |= {
            "ANTIMATTER_BEHOLDD_BINARY": str(executable),
            "BEHOLDD_HOME": str(config_home),
        }

        def application(target, **overrides):
            state = root / "antimatter-state"
            settings = env | {"ANTIMATTER_BEHOLDD_PORT": str(target)} | overrides
            if package:
                return packaged_server(package, root, settings | {"ANTIMATTER_STATE_DIR": str(state)})
            return serve(state, settings)

        target = unused_port()
        config.write_text(json.dumps({"port": target, "directory": str(root)}))
        with application(target) as port:
            assert call(port, "info") == {
                "binaryPath": str(executable), "defaultConfigPath": str(config),
                "defaultHost": HOST, "defaultPort": target, "installed": True,
                "exampleConfigPath": str(example), "manifest": manifest,
            }
            assert call(port, "status")["running"] is False
            for options in ({"host": "0.0.0.0"}, {"port": 0}, {"port": True},
                            {"port": 65536}, {"configPath": "relative.yaml"}, {"argv": []}):
                call(port, "start", options, expected=422)
            call(port, "stop", {}, expected=400)
            start = call(port, "start")
            assert start["ready"] and start["running"] and start["ownership"] == "app", start
            pid = start["pid"]
            assert start["startedAt"] > 0 and start["configPath"] == str(config), start
            assert (start["host"], start["port"]) == (HOST, target), start
            assert json.loads((root / f"started-{pid}").read_text()) == [
                "serve", "--config", str(config), "--host", HOST, "--port", str(target),
            ]
            assert call(port, "start")["pid"] == pid
            status = call(port, "status")
            assert status["ready"] and set(status["logs"]) >= {"fixture standard output", "fixture standard error"}, status
            call(port, "restart", {"configPath": str(root / "missing.yaml")}, expected=422)
            assert call(port, "status")["pid"] == pid
            restarted = call(port, "restart")
            assert restarted["ready"] and restarted["pid"] != pid and (root / f"stopped-{pid}").is_file(), restarted
            stopped = call(port, "stop")
            assert not stopped["running"] and stopped["ownership"] is None and stopped["lastExit"]["code"] == 0, stopped
            assert (root / f"stopped-{restarted['pid']}").is_file()
            require_port_closed(target)
            closing = call(port, "start")
            assert closing["ready"], closing
        wait_for(lambda: (root / f"stopped-{closing['pid']}").is_file())
        require_port_closed(target)

        with listener(MODEL_LIST) as target:
            absent = str(root / "missing Beholdd")
            with application(target, ANTIMATTER_BEHOLDD_BINARY=absent) as port:
                assert not call(port, "info")["installed"]
                for operation in ("status", "start", "restart", "stop"):
                    status = call(port, operation)
                    assert (status["ownership"], status["ready"], status["pid"]) == ("external", True, None), status
                assert request(target, "GET", "/v1/models")[0] == 200

        path_dir = root / "fixture tools"
        path_dir.mkdir()
        path_executable = path_dir / "beholdd"
        shutil.copy2(executable, path_executable)
        with application(unused_port(), ANTIMATTER_BEHOLDD_BINARY="",
                         ANTIMATTER_BEHOLDD_VENDOR=str(root / "no vendor"),
                         PATH=f"relative:{path_dir}:/usr/bin:/bin") as port:
            info = call(port, "info")
            assert info["installed"] and info["binaryPath"] == str(path_executable), info

        with application(unused_port(), ANTIMATTER_BEHOLDD_BINARY="",
                         ANTIMATTER_BEHOLDD_VENDOR=str(distribution),
                         PATH=f"{path_dir}:/usr/bin:/bin") as port:
            info = call(port, "info")
            assert info["installed"] and info["binaryPath"] == str(executable), info

        with listener({"error": "unrelated service"}) as target:
            config.write_text(json.dumps({"port": target, "directory": str(root)}))
            with application(target) as port:
                assert not call(port, "status")["running"]
                error = call(port, "start", expected=422)
                assert "already in use" in error, error
                assert request(target, "GET", "/v1/models")[0] == 200

        target = unused_port()
        config.write_text(json.dumps({"port": target, "directory": str(root), "hold": True}))
        previously_started = set(root.glob("started-*"))
        with application(target) as port, ThreadPoolExecutor(max_workers=1) as pool:
            result = pool.submit(call, port, "start", expected=422)
            markers = wait_for(lambda: set(root.glob("started-*")) - previously_started)
            assert len(markers) == 1
            pid = next(iter(markers)).name.split("-", 1)[1]
            with listener(MODEL_LIST, target):
                assert "different process" in result.result(5)
                wait_for(lambda: (root / f"stopped-{pid}").is_file())
                assert request(target, "GET", "/v1/models")[0] == 200

    print("Beholdd lifecycle passed with private executable, external and competing loopback listeners")


if __name__ == "__main__":
    main()
