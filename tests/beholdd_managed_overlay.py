#!/usr/bin/env python3
"""Verify explicit Beholdd launch and restart with a private synthetic engine."""

import json
import os
from pathlib import Path
import stat
import subprocess
import sys
import tempfile

from beholdd import HOST, MODEL_LIST, listener
from beholdd_overlay import OUTPUT, private_file, profile, read_overlay
from elf_package import private_env, request, require_port_closed, unused_port


ROOT = Path(__file__).resolve().parents[1]
FIXTURE = """
from argparse import ArgumentParser
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
import json
from pathlib import Path
import os
import signal
import sys
import time

parser = ArgumentParser()
parser.add_argument("action", choices=["serve"])
parser.add_argument("--config", type=Path, required=True)
parser.add_argument("--host", choices=["127.0.0.1"], required=True)
parser.add_argument("--port", type=int, required=True)
args = parser.parse_args()
pid = os.getpid()
marker = Path.cwd() / f"started-{pid}.json"
contents = args.config.read_text()
marker.write_text(json.dumps({"args": sys.argv[1:], "contents": contents}))
try:
    config = json.loads(chr(10).join(line for line in contents.splitlines() if not line.startswith("#")))
except json.JSONDecodeError:
    # The plain YAML used by some lifecycle cases has no fixture inventory.
    config = {}
omit = Path.cwd() / "fixture-omit-model"
omitted = omit.read_text().strip() if omit.exists() else ""
models = [{"id": model["id"]} for model in config.get("models", []) if model["id"] != omitted]
def stop(*_):
    (Path.cwd() / f"stopped-{pid}").touch()
    sys.exit(0)
signal.signal(signal.SIGTERM, stop)
class Handler(BaseHTTPRequestHandler):
    def do_GET(self):
        assert self.path == "/v1/models"
        self.send_response(200)
        self.send_header("Content-Type", "application/json")
        body = json.dumps({"object": "list", "data": models}).encode()
        self.send_header("Content-Length", str(len(body)))
        self.end_headers()
        self.wfile.write(body)
    def do_POST(self):
        assert self.path == "/v1/chat/completions", self.path
        request = json.loads(self.rfile.read(int(self.headers["Content-Length"])))
        assert request["model"] in {model["id"] for model in models}
        (Path.cwd() / "fixture-turn-busy").touch()
        self.send_response(200)
        self.send_header("Content-Type", "text/event-stream")
        self.end_headers()
        first = json.dumps({"choices": [{"delta": {"content": "Waiting"}}]})
        self.wfile.write(("data: " + first + chr(10) * 2).encode())
        self.wfile.flush()
        deadline = time.monotonic() + 15
        while not (Path.cwd() / "fixture-release-turn").exists():
            assert time.monotonic() < deadline
            time.sleep(0.03)
        self.wfile.write(("data: [DONE]" + chr(10) * 2).encode())
        self.wfile.flush()
    def log_message(self, *_):
        pass
with ThreadingHTTPServer((args.host, args.port), Handler) as server:
    server.serve_forever()
"""


def launcher_record(state, started, port, configuration):
    assert started["ready"] and started["ownership"] == "app", started
    assert started["configPath"] == str(configuration), started
    record = json.loads((state / f"started-{started['pid']}.json").read_text())
    assert record["args"] == ["serve", "--config", str(configuration), "--host", HOST, "--port", str(port)]
    return record


def verify(run, root, cache):
    config_home = profile(root, "Beholdd configuration")
    initial = b"# Original comment\nmemory_budget_bytes: 12000000000\nmodels: [{id: existing, path: relative/model.gguf}]\n"
    config = private_file(config_home / "config.v2.yaml", initial)
    custom = private_file(config_home / "custom/config.yaml", initial)
    updated = private_file(root / "changed base.yaml", initial.replace(b"12000000000", b"16000000000"))

    state = profile(root, "private state")
    target = unused_port()
    started, restarted, stopped = run("cycle", target, config_home, state, "qwen3moe", custom, updated)
    generated = state / OUTPUT
    first = launcher_record(state, started, target, generated)
    second = launcher_record(state, restarted, target, generated)
    first_models = read_overlay(first["contents"])
    second_models = read_overlay(second["contents"])
    assert first_models["memory_budget_bytes"] == 12_000_000_000
    assert [entry["id"] for entry in first_models["models"]] == ["existing", "fixture-q4_k_m"]
    assert started["served"] == restarted["served"] == ["fixture-q4_k_m"] and stopped["served"] == []
    assert first_models["models"][0]["path"] == str(custom.parent / "relative/model.gguf")
    assert second_models["memory_budget_bytes"] == 16_000_000_000
    assert second_models["models"] == first_models["models"]
    assert custom.read_bytes() == updated.read_bytes() and config.read_bytes() == initial
    assert generated.read_text() == second["contents"] and stat.S_IMODE(generated.stat().st_mode) == 0o600
    assert started["pid"] != restarted["pid"] and not stopped["running"]
    assert all((state / f"stopped-{stage['pid']}").exists() for stage in (started, restarted))
    require_port_closed(target)

    state = profile(root, "status only")
    target = unused_port()
    (status,) = run("status-only", target, config_home, state, "qwen3")
    assert not status["running"] and status["served"] == [] and not list(state.iterdir())
    require_port_closed(target)

    state = profile(root, "models already in base")
    existing = config_home / "already serves candidate.yaml"
    path = str(cache / "00112233-4455-4677-8899-123456789abc/fixture.gguf")
    existing.write_text(json.dumps({"models": [{"id": "explicit-id", "path": path}]}))
    target = unused_port()
    started, stopped = run("once", target, config_home, state, "qwen3", existing)
    assert launcher_record(state, started, target, existing)["contents"] == existing.read_text()
    assert started["served"] == ["explicit-id"] and stopped["served"] == [] and not (state / OUTPUT).exists()
    require_port_closed(target)

    state = profile(root, "unsupported state")
    target = unused_port()
    started, stopped = run("once", target, config_home, state, "unsupported")
    assert launcher_record(state, started, target, config)["contents"] == initial.decode()
    assert not (state / OUTPUT).exists() and not stopped["running"] and started["served"] == []
    require_port_closed(target)

    empty = profile(root, "no original configuration")
    state = profile(root, "initial generation")
    target = unused_port()
    started, stopped = run("once", target, empty, state, "qwen3")
    defaults = launcher_record(state, started, target, state / OUTPUT)
    assert read_overlay(defaults["contents"])["models"][0]["weight_mode"] == "streaming"
    assert not list(empty.iterdir()) and not stopped["running"]
    require_port_closed(target)

    state = profile(root, "ineligible without base")
    target = unused_port()
    (failure,) = run("once", target, empty, state, "unsupported")
    assert "readable regular Beholdd configuration" in failure["error"], failure
    assert not list(state.iterdir())
    require_port_closed(target)

    state = profile(root, "occupied overlay state")
    occupied = private_file(state / OUTPUT, b"unrelated file")
    target = unused_port()
    started, stopped = run("once", target, config_home, state, "qwen3")
    assert launcher_record(state, started, target, config)["contents"] == initial.decode()
    assert any("Model downloads were left out" in line for line in started["logs"]), started
    assert occupied.read_bytes() == b"unrelated file" and not stopped["running"] and started["served"] == []
    require_port_closed(target)

    state = profile(root, "external owner state")
    with listener(MODEL_LIST) as target:
        started, restarted, dashboard, stopped = run("external", target, config_home, state, "qwen3")
        assert all(stage["ownership"] == "external" and stage["ready"] and stage["pid"] is None and stage["served"] == []
                   for stage in (started, restarted, stopped))
        assert "outside Antimatter" in dashboard["error"], dashboard
        assert not list(state.iterdir())
        assert request(target, "GET", "/v1/models")[0] == 200


def main():
    sdk = Path(os.environ.get("NIL_SDK", ROOT / "build/nil-sdk"))
    std = Path(os.environ.get("NIL_STD", ROOT / "build/deps/nil/nilstd/src"))
    web = Path(os.environ.get("NIL_WEB_ROOT", ROOT / "build/deps/nil-web"))
    compiler = Path(os.environ.get("NIL_COMPILER", sdk / "bin/nilcompiler"))
    interpreter = Path(os.environ.get("NIL_INTERPRETER", sdk / "bin/nilinterpreter"))
    with tempfile.TemporaryDirectory(prefix="beholdd-managed-overlay-") as scratch:
        root = Path(scratch)
        env = private_env(root)
        artifact = root / "beholdd-managed-overlay.nil"
        subprocess.run([compiler, "--quiet", "--no-bundle", "-I", std, "-I", web / "src", "-I",
                        ROOT / "backend", "-o", artifact, ROOT / "tests/beholdd_managed_overlay.matrix"],
                       check=True, timeout=45)
        fixture = root / "private launcher"
        fixture.write_text(f"#!{sys.executable}\n" + FIXTURE)
        fixture.chmod(0o700)
        cache = profile(root, "private download cache")
        private_file(cache / "00112233-4455-4677-8899-123456789abc/fixture.gguf")

        def run(mode, port, config_home, state, architecture, selected="", updated=""):
            result = subprocess.run(
                [interpreter, "--no-ai", artifact, "--", mode, fixture, str(port), config_home, state,
                 cache, architecture, selected, updated], env=env, capture_output=True, text=True, timeout=40,
            )
            assert result.returncode == 0 and not result.stderr, (result.stdout, result.stderr)
            return [json.loads(line) for line in result.stdout.splitlines()]

        verify(run, root, cache)
    print("Beholdd used the private overlay only for explicit managed starts and restarts.")


if __name__ == "__main__":
    main()
