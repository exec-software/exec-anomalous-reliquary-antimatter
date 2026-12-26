#!/usr/bin/env python3
"""Verify the packaged Vulkan compatibility lifecycle without a model or GPU."""

from argparse import ArgumentParser
from concurrent.futures import ThreadPoolExecutor
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
import json
import os
from pathlib import Path
import signal
import sys
from tempfile import TemporaryDirectory
from threading import Thread
from uuid import uuid4

from cluster_local_engines import command
from elf_package import HOST, bridge, packaged_server, private_env, request, require_port_closed, unused_port
from movie_media import private_dir, put_private
from movie_workbench import OWNER
from orchestrator_execution import wait

ID = "bundled-llama-vulkan"
MODEL = "qwen3-coder-30b"
FIXTURE = r"""
from http.server import BaseHTTPRequestHandler, HTTPServer
import json
import os
from pathlib import Path
import stat
import sys
import time
import traceback

def record_error(kind, error, stack):
    Path('fixture-error.log').write_text(''.join(traceback.format_exception(kind, error, stack)))

sys.excepthook = record_error

args = sys.argv[1:]
assert args[0] == '--models-preset' and args[2:7] == ['--models-max', '1', '--models-autoload', '--host', '127.0.0.1'], args
assert args[7] == '--port' and args[9] == '--api-key-file' and args[11:] == ['--cors-origins', 'localhost', '--no-webui'], args
assert 'PRIVATE_AMBIENT' not in os.environ
preset, key_file = Path(args[1]), Path(args[10])
private = preset.parent.parent
assert key_file.parent == preset.parent and stat.S_IMODE(preset.parent.stat().st_mode) == 0o700
assert [stat.S_IMODE(file.stat().st_mode) for file in [key_file, preset]] == [0o600, 0o600]
assert os.environ['LLAMA_CACHE'] == str(private / 'cache') and os.environ['XDG_CONFIG_HOME'] == str(private / 'config')
assert (private / 'cache').is_dir() and (private / 'config').is_dir()
key = key_file.read_text().strip()
assert len(key) == 64 and all(char in '0123456789abcdef' for char in key)
assert key not in args
pid = os.getpid()
Path(f'record-{pid}.json').write_text(json.dumps({'key_file': str(key_file), 'preset': preset.read_text()}))
scenario = Path('scenario')
mode = scenario.read_text().strip() if scenario.exists() else ''
if mode == 'exit':
    raise SystemExit(7)
if mode == 'race':
    Path('before-bind').touch()
    for _ in range(500):
        if Path('allow-bind').exists():
            break
        time.sleep(0.01)
print(key + ' PRIVATE-ROUTER-OUTPUT', flush=True)

class Handler(BaseHTTPRequestHandler):
    def log_message(self, *_):
        pass
    def do_GET(self):
        assert self.path == '/v1/models'
        accepted = self.headers.get('Authorization') == 'Bearer ' + key
        if accepted:
            with Path(f'probes-{pid}').open('a') as output:
                output.write('owned\n')
        data = json.dumps({'data': [{'id': 'other' if mode == 'wrong-model' else 'qwen3-coder-30b'}]}).encode()
        self.send_response(200 if accepted else 401)
        self.send_header('Content-Length', str(len(data)))
        self.end_headers()
        self.wfile.write(data)

class Loopback(HTTPServer):
    allow_reuse_address = True
with Loopback(('127.0.0.1', int(args[8])), Handler) as server:
    server.serve_forever()
"""


def control(port, action, *, expected=200):
    args = [] if action == "list" else [ID]
    status, body = request(port, "POST", "/api/bridge", timeout=24, headers={
        "Origin": f"http://{HOST}:{port}", "Content-Type": "application/json",
    }, body=json.dumps({"channel": "inference-servers:" + action, "args": args}))
    result = json.loads(body)
    assert status == expected and result["ok"] is (expected == 200), (status, result)
    assert "PRIVATE-ROUTER-OUTPUT" not in body.decode()
    if expected != 200:
        return result["error"]
    rows = result["result"]
    assert [row["id"] for row in rows] == ["bundled-beholdd", ID], rows
    return rows[-1]


def verify(package, root):
    target = unused_port()
    profile = root / "profile"
    environment = private_env(root / "environment") | {
        "ANTIMATTER_STATE_DIR": str(profile), "ANTIMATTER_BEHOLDD_PORT": str(unused_port()),
        "ANTIMATTER_LLAMA_VULKAN_PORT": str(target), "PRIVATE_AMBIENT": "fixture-only",
        "ANTIMATTER_LLAMA_VULKAN_VENDOR": str(root / "missing vendor"),
        "ANTIMATTER_LLAMA_VULKAN_BINARY": "", "ANTIMATTER_LLAMA_VULKAN_MODEL": "",
    }
    with packaged_server(package, root, environment) as app:
        unavailable = control(app, "list")
        assert not unavailable["startable"] and not unavailable["running"] and unavailable["ownership"] is None, unavailable
        assert "Install llama-server" in control(app, "start", expected=422)
        assert not (profile / "llama-vulkan").exists()

    vendor = private_dir(root / "Vulkan distribution")
    runtime = private_dir(vendor / "runtime")
    model = root / "Compatibility checkpoint.gguf"
    model.write_bytes(b"GGUF synthetic fixture; no model data")
    executable = runtime / "llama-server"
    executable.write_text(f"#!{sys.executable}\n" + FIXTURE)
    executable.chmod(0o700)
    environment |= {"ANTIMATTER_LLAMA_VULKAN_VENDOR": str(vendor), "ANTIMATTER_LLAMA_VULKAN_MODEL": str(model)}
    foreign_requests = []

    class Foreign(BaseHTTPRequestHandler):
        def log_message(self, *_):
            pass
        def do_GET(self):
            foreign_requests.append(self.headers.get("Authorization"))
            payload = json.dumps({"data": [{"id": MODEL}]}).encode()
            self.send_response(200)
            self.send_header("Content-Length", str(len(payload)))
            self.end_headers()
            self.wfile.write(payload)

    with packaged_server(package, root, environment) as app:
        available = control(app, "list")
        assert available["startable"] and not available["running"] and available["detail"] == str(model), available
        denied, _ = request(app, "POST", "/api/bridge", headers={
            "Origin": "https://outside.invalid", "Content-Type": "application/json",
        }, body=json.dumps({"channel": "inference-servers:start", "args": [ID]}))
        assert denied == 403 and not list(runtime.glob("record-*"))
        with ThreadingHTTPServer((HOST, target), Foreign) as foreign:
            assert "already in use" in control(app, "start", expected=422)
            assert not control(app, "stop")["running"] and not foreign_requests

        # A foreign listener also wins the port in the gap after admission but before the child binds.
        scenario = runtime / "scenario"
        scenario.write_text("race")
        with ThreadPoolExecutor(max_workers=1) as workers:
            pending = workers.submit(control, app, "start", expected=422)
            wait(lambda: (runtime / "before-bind").exists() or pending.done(), "router passed launch admission")
            error_log = runtime / "fixture-error.log"
            assert (runtime / "before-bind").exists(), (pending.result(), error_log.read_text() if error_log.exists() else "")
            with ThreadingHTTPServer((HOST, target), Foreign) as foreign:
                worker = Thread(target=foreign.serve_forever, daemon=True)
                worker.start()
                try:
                    (runtime / "allow-bind").touch()
                    assert "exited before becoming ready" in pending.result(timeout=8)
                    assert not control(app, "stop")["running"] and not foreign_requests
                finally:
                    foreign.shutdown()
                    worker.join(timeout=5)
        scenario.unlink()

        def record(status):
            pid = status["pid"]
            entry = json.loads((runtime / f"record-{pid}.json").read_text())
            key = Path(entry["key_file"])
            assert (runtime / f"probes-{pid}").read_text().splitlines() == ["owned", "owned"]
            assert entry["preset"] == (
                f"version = 1\n\n[*]\nstop-timeout = 10\n\n[{MODEL}]\nmodel = {model}\n"
                "device = Vulkan0\nfit = on\nfit-ctx = 8192\nctx-size = 32768\nparallel = 1\nload-on-startup = false\n"
            )
            assert key.read_text().strip() not in json.dumps(status)
            return key

        started = control(app, "start")
        assert started["ready"] and started["running"] and started["ownership"] == "app", started
        first_key = record(started)
        secret = first_key.read_text()
        assert control(app, "start")["pid"] == started["pid"]
        restarted = control(app, "restart")
        second_key = record(restarted)
        assert restarted["pid"] != started["pid"] and not first_key.exists() and second_key.read_text() != secret
        stopped = control(app, "stop")
        assert not stopped["running"] and not second_key.exists()
        require_port_closed(target)

        scenario.write_text("wrong-model")
        assert "did not advertise the compatibility model" in control(app, "start", expected=422)
        assert not control(app, "list")["running"] and not list((profile / "llama-vulkan").glob("run-*"))
        scenario.write_text("exit")
        assert "exited before becoming ready" in control(app, "start", expected=422)
        assert control(app, "list")["lastExit"]["code"] == 7
        scenario.unlink()

        owned = control(app, "start")
        key = record(owned)
        # Start a fresh supervised generation after an unexpected exit of the fixture.
        os.kill(owned["pid"], signal.SIGTERM)
        wait(lambda: not control(app, "list")["running"] and not key.exists(), "unexpected fixture exit was retired")
        assert control(app, "list")["lastExit"]["signal"] == "SIGTERM"
        final_key = record(control(app, "start"))
    require_port_closed(target)
    assert not final_key.exists(), final_key

    override = environment | {"ANTIMATTER_LLAMA_VULKAN_VENDOR": str(root / "missing vendor"),
                              "ANTIMATTER_LLAMA_VULKAN_BINARY": str(executable)}
    with packaged_server(package, root, override) as app:
        assert control(app, "start")["ready"]
        assert not control(app, "stop")["running"]

    exchange = private_dir(root / "cluster-exchange")
    put_private(exchange / "window-authority", OWNER.encode())
    cluster_env = environment | {"ANTIMATTER_FOLDER_EXCHANGE": str(exchange), "ANTIMATTER_KEYRING": "off"}
    with packaged_server(package, root, cluster_env, use_fixture_exchange=True) as app:
        [local] = bridge(app, "cluster:snapshot", OWNER)["nodes"]
        engine, = (row for row in local["engines"] if row["id"] == ID)
        assert engine["startable"] and not engine["running"] and engine["ownership"] is None
        assert set(engine) == {"id", "name", "running", "ready", "ownership", "busy", "startable"}
        command(app, "start", serverId=ID, owner="invalid-window", expect=403)
        started = command(app, "start", serverId=ID)
        assert next(row for row in started if row["id"] == ID)["ready"]
        pid = control(app, "list")["pid"]
        restart_id = str(uuid4())
        restarted = command(app, "restart", restart_id, serverId=ID)
        assert next(row for row in restarted if row["id"] == ID)["ready"]
        replacement_pid = control(app, "list")["pid"]
        assert replacement_pid != pid
        assert command(app, "restart", restart_id, serverId=ID) == restarted
        assert "another action" in command(app, "restart", restart_id, expect=409)
        assert control(app, "list")["pid"] == replacement_pid
        [action] = [entry for entry in bridge(app, "cluster:snapshot", OWNER)["actions"] if entry["action"] == "restart"]
        assert action["serverId"] == ID and action["outcome"] == "succeeded"
        stopped = command(app, "stop", serverId=ID)
        assert not next(row for row in stopped if row["id"] == ID)["running"]
        require_port_closed(target)
        with ThreadingHTTPServer((HOST, target), Foreign):
            command(app, "start", serverId=ID, expect=422)
            command(app, "stop", serverId=ID, expect=409, force=True)
            assert not foreign_requests


if __name__ == "__main__":
    parser = ArgumentParser(description=__doc__)
    parser.add_argument("--package", type=Path, required=True)
    with TemporaryDirectory(prefix="antimatter-vulkan-router-") as temporary:
        verify(parser.parse_args().package.resolve(strict=True), Path(temporary))
    print("Packaged Vulkan router verified preset, private credentials, listener ownership, restart, and shutdown.")
