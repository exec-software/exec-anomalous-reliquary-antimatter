#!/usr/bin/env python3
"""Exercise Cluster lifecycle controls with only disposable loopback engines."""

from argparse import ArgumentParser
from concurrent.futures import ThreadPoolExecutor
from contextlib import contextmanager
import json
from pathlib import Path
import subprocess
from tempfile import TemporaryDirectory
from uuid import uuid4

from beholdd import HOST, wait_for
from elf_package import bridge, packaged_server, request, require_port_closed, unused_port
from inference_servers import SERVER, add, fixture_installation
from local_chat import start_payload
from movie_workbench import OWNER
from workspace_bridge import create_threads


def command(port, verb, identity=None, *, expect=200, owner=OWNER, node="local", **fields):
    action = {"requestId": identity or str(uuid4()), "serverId": SERVER, "action": verb, "force": False} | fields
    status, raw = request(port, "POST", "/api/bridge", body=json.dumps({
        "channel": "cluster:action", "args": [owner, node, action]}), headers={
        "Origin": f"http://{HOST}:{port}", "Content-Type": "application/json"}, timeout=24)
    received = json.loads(raw)
    assert status == expect and received["ok"] is (expect == 200), (verb, status, received)
    return received["result"] if expect == 200 else received["error"]


def snapshot(port):
    value = bridge(port, "cluster:snapshot", OWNER, timeout=9)
    assert value["localEngineControlsAvailable"] and not value["engineControlsAvailable"]
    [local] = value["nodes"]
    assert local["key"] == "local" and local["local"]
    assert {item["id"] for item in local["engines"]} == {SERVER, "bundled-llama-vulkan"}
    [engine] = [item for item in local["engines"] if item["id"] == SERVER]
    assert set(engine) == {"id", "name", "running", "ready", "ownership", "busy", "startable"}
    assert engine["id"] == SERVER
    return engine, value["actions"]


@contextmanager
def external_engine(executable, root, engine_port):
    root.mkdir()
    config = root / "outside.json"
    config.write_text(json.dumps({"port": engine_port, "directory": str(root)}))
    with subprocess.Popen([executable, "serve", "--config", config, "--host", HOST, "--port", str(engine_port)],
                          stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL) as process:
        def ready():
            assert process.poll() is None, "The disposable external engine exited"
            try:
                return request(engine_port, "GET", "/v1/models", timeout=.3)[0] == 200
            except OSError:
                return False
        wait_for(ready)
        try:
            yield process
        finally:
            assert process.poll() is None, "Cluster signalled the external engine"
            process.terminate()
            process.wait(timeout=6)


def verify(bundle, root):
    engine_port = unused_port()
    config, executable, env = fixture_installation(root, engine_port)
    profile = Path(env["ANTIMATTER_STATE_DIR"])
    exchange = root / "exchange"
    exchange.mkdir(mode=0o700)
    authority = exchange / "window-authority"
    authority.write_text(OWNER)
    authority.chmod(0o600)
    env |= {"ANTIMATTER_FOLDER_EXCHANGE": str(exchange), "ANTIMATTER_KEYRING": "off"}
    gate = root / "fixture-ready"
    config.write_text(json.dumps({"port": engine_port, "directory": str(root), "readyGate": str(gate)}))

    with packaged_server(bundle, root, env, use_fixture_exchange=True) as port, ThreadPoolExecutor(max_workers=2) as concurrent:
        idle, audit = snapshot(port)
        assert not idle["running"] and idle["startable"] and audit == []
        bridge(port, "cluster:snapshot", "wrong-owner", status=403)
        command(port, "start", owner="wrong-owner", expect=403)
        command(port, "start", node="127.0.0.1:43129", expect=501)
        command(port, "start", serverId="engine:fixture", expect=422)
        command(port, "start", pid=1, expect=422)
        command(port, "start", force=True, expect=422)
        command(port, "restart", expect=409)
        command(port, "stop", force=True, expect=409)
        assert not list(root.glob("started-*"))

        retired = root / "displaced-profile"
        profile.rename(retired)
        profile.mkdir(mode=0o700)
        try:
            assert "state folder changed" in command(port, "start", expect=409)
            assert not list(root.glob("started-*"))
        finally:
            profile.rename(root / "unused-substitute")
            retired.rename(profile)

        start_id = str(uuid4())
        first = concurrent.submit(command, port, "start", start_id)
        wait_for(lambda: len(list(root.glob("started-*"))) == 1)
        second = concurrent.submit(command, port, "start", start_id)
        assert "another action" in command(port, "stop", start_id, expect=409)
        assert "already running" in command(port, "stop", expect=409)
        gate.touch()
        started = first.result(timeout=20)
        assert second.result(timeout=20) == started
        assert command(port, "start", start_id) == started
        [proc] = [int(path.name.rsplit("-", 1)[1]) for path in root.glob("started-*")]
        assert started[0]["ownership"] == "app" and started[0]["ready"]
        assert len([item for item in snapshot(port)[1] if item["action"] == "start" and item["outcome"] == "succeeded"]) == 1

        create_threads(port, "cluster-test")
        source = add(port, "cluster-fixture", engine_port)
        payload = start_payload(source, "cluster-busy", "Hold chat.")
        payload.update(threadId="cluster-test", useTools=False)
        chat = bridge(port, "chat:stream", payload)
        wait_for((root / "chat-active").is_file)
        assert snapshot(port)[0]["busy"]
        assert "serving a request" in command(port, "stop", expect=409)
        assert "serving a request" in command(port, "restart", expect=409)
        assert not (root / f"stopped-{proc}").exists()
        command(port, "restart", force=True, owner="wrong-owner", expect=403)
        restart_id = str(uuid4())
        restarted = command(port, "restart", restart_id, force=True)
        assert restarted[0]["ready"] and (root / f"stopped-{proc}").exists()
        assert bridge(port, "chat:drain", chat["id"], chat["receipt"], 0)["phase"] == "failed"
        assert command(port, "restart", restart_id, force=True) == restarted
        assert "another action" in command(port, "restart", restart_id, expect=409)
        [replacement] = [int(path.name.rsplit("-", 1)[1]) for path in root.glob("started-*") if path.name != f"started-{proc}"]
        assert any(row["action"] == "restart" and row["forced"] and row["outcome"] == "succeeded" for row in snapshot(port)[1])
        (root / "finish-inference").touch()

        stop_id = str(uuid4())
        stopped = command(port, "stop", stop_id)
        assert command(port, "stop", stop_id) == stopped
        assert not stopped[0]["running"] and (root / f"stopped-{replacement}").exists()
        require_port_closed(engine_port)

        release = root / "release-owned-listener"
        config.write_text(json.dumps({"port": engine_port, "directory": str(root), "releaseListener": str(release)}))
        assert command(port, "start")[0]["ready"]
        [remaining] = [int(path.name.rsplit("-", 1)[1]) for path in root.glob("started-*")
                       if path.name not in (f"started-{proc}", f"started-{replacement}")]
        release.touch()
        wait_for((root / f"released-{remaining}").is_file)
        with external_engine(executable, root / "replacement", engine_port) as external:
            assert "owns this inference listener" in command(port, "stop", force=True, expect=409)
            assert external.poll() is None and not (root / f"stopped-{remaining}").exists()
            assert request(engine_port, "GET", "/v1/models")[0] == 200

    with external_engine(executable, root / "independent", engine_port) as external:
        with packaged_server(bundle, root, env, use_fixture_exchange=True) as port:
            engine, _ = snapshot(port)
            assert engine["ownership"] == "external" and engine["ready"]
            for verb in ("start", "stop"):
                assert "managed outside Antimatter" in command(port, verb, expect=403)
            assert "managed outside Antimatter" in command(port, "restart", force=True, expect=403)
            assert external.poll() is None and request(engine_port, "GET", "/v1/models")[0] == 200


def main():
    parser = ArgumentParser(description=__doc__)
    parser.add_argument("--package", type=Path, required=True)
    args = parser.parse_args()
    with TemporaryDirectory(prefix="am-cluster-owned-engines-") as directory:
        verify(args.package.resolve(), Path(directory))
    print("Local Cluster interrupted a held turn only on explicit restart, kept idempotent receipts, and refused stale or external targets.")


if __name__ == "__main__":
    main()
