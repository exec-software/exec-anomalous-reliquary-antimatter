#!/usr/bin/env python3
"""Exercise the standalone inference dashboard with disposable Beholdd fixtures."""

import argparse
from concurrent.futures import ThreadPoolExecutor
import json
from pathlib import Path
import sys
import tempfile

from beholdd import FIXTURE, HOST, MODEL_LIST, call, listener, wait_for
from elf_package import packaged_server, private_env, request, require_port_closed, unused_port
from local_chat import start_payload, wait_for_update
from model_residency import engine
from smoke import bridge, serve
from workspace_bridge import create_threads

SERVER = "bundled-beholdd"
MODEL = "fixture-model"


def fixture_installation(root, port):
    config_root = root / "fixture config"
    config_root.mkdir()
    path = config_root / "config.v2.yaml"
    path.write_text(json.dumps({"port": port, "directory": str(root)}))
    executable = root / "fixture beholdd"
    executable.write_text(f"#!{sys.executable}\n" + FIXTURE)
    executable.chmod(0o700)
    env = private_env(root / "runtime") | {
        "ANTIMATTER_BEHOLDD_BINARY": str(executable),
        "ANTIMATTER_BEHOLDD_PORT": str(port),
        "BEHOLDD_HOME": str(config_root),
        "ANTIMATTER_STATE_DIR": str(root / "profile"),
    }
    return path, executable, env


def control(port, operation, *arguments, expected=200):
    status, payload = request(port, "POST", "/api/bridge", timeout=20, headers={
        "Origin": f"http://{HOST}:{port}", "Content-Type": "application/json",
    }, body=json.dumps({"channel": f"inference-servers:{operation}", "args": arguments}))
    document = json.loads(payload)
    assert status == expected and document["ok"] is (expected == 200), (operation, arguments, status, document)
    if expected != 200:
        return document["error"]
    states = document["result"]
    assert [state["id"] for state in states] == [SERVER, "bundled-llama-vulkan"], states
    return states[0]


def add(port, source_id, upstream, *, kind="beholdd", suffix="/v1"):
    return bridge(port, "providers:add", {
        "id": source_id, "name": source_id, "kind": kind, "protocol": "openai-chat",
        "baseUrl": f"http://{HOST}:{upstream}{suffix}", "apiKey": "", "supportsStreaming": True,
        "models": [{"id": MODEL, "name": "Fixture model"}],
    })


def check(root, package):
    default = unused_port()
    config, executable, env = fixture_installation(root, default)

    def app(**overrides):
        profile = root / "profile"
        return packaged_server(package, root, env | overrides) if package else serve(profile, env | overrides, ready_timeout=25)

    with app() as port, ThreadPoolExecutor(max_workers=2) as workers:
        create_threads(port, "fixture-chat")
        idle = control(port, "list")
        assert idle == {
            "id": SERVER, "name": "Beholdd (native)", "role": "Serves local models using the installed Beholdd runtime.",
            "running": False, "ready": False, "ownership": None, "pid": None, "startedAt": None,
            "endpoint": None, "detail": None, "sourceId": None, "sourceName": None,
            "busy": False, "startable": True, "lastExit": None, "logs": [], "statusError": None,
        }, idle

        control(port, "list", "unexpected", expected=400)
        control(port, "start", SERVER, {"port": 1}, expected=400)
        for target in ("engine:openai", "/usr/bin/beholdd", "123"):
            control(port, "stop", target, {"force": True}, expected=422)
        for option in (["force"], {"force": "true"}, {"signal": "KILL"}, {"force": True, "pid": 1}, {"force": None}):
            control(port, "restart", SERVER, option, expected=400)

        started = control(port, "start", SERVER)
        assert started["ready"] and started["ownership"] == "app" and started["detail"] == str(config), started
        assert started["endpoint"] == f"http://{HOST}:{default}" and started["pid"] > 0, started
        assert set(started["logs"]) >= {"fixture standard output", "fixture standard error"}, started
        pid = started["pid"]
        assert control(port, "start", SERVER)["pid"] == pid
        reached = control(port, "stop", SERVER)
        assert not reached["running"] and reached["lastExit"]["code"] == 0, reached
        assert (root / f"stopped-{pid}").exists()
        require_port_closed(default)

        different = unused_port()
        custom = root / "custom settings.yaml"
        gate = root / "model-list-ready"
        gate.touch()
        custom.write_text(json.dumps({"port": different, "directory": str(root), "shutdownDelay": 0.3, "readyGate": str(gate)}))
        alias = add(port, "fixture-alias", different, kind="openai-compatible", suffix="")
        add(port, "fixture-beholdd", different)
        manual = call(port, "start", {"port": different, "configPath": str(custom)})
        assert manual["ready"] and manual["ownership"] == "app", manual
        before = control(port, "list")
        assert before["sourceId"] == "fixture-beholdd" and before["sourceName"] == "fixture-beholdd", before
        assert before["endpoint"] == f"http://{HOST}:{different}" and before["detail"] == str(custom), before

        chat = start_payload(alias, "held-chat", "Hold chat.")
        chat.update(threadId="fixture-chat", useTools=False)
        token = bridge(port, "chat:stream", chat)
        wait_for((root / "chat-active").is_file)
        assert control(port, "list")["busy"]
        for operation in ("stop", "restart"):
            assert "serving a request" in control(port, operation, SERVER, {"force": False}, expected=422)
            assert "serving a request" in call(port, operation, expected=422)
        assert control(port, "list")["pid"] == before["pid"]

        configuration = custom.read_bytes()
        custom.unlink()
        assert "readable regular Beholdd configuration" in control(port, "restart", SERVER, {"force": True}, expected=422)
        assert control(port, "list")["pid"] == before["pid"]
        assert bridge(port, "chat:drain", token["id"], token["receipt"], 0)["phase"] == "running"
        custom.write_bytes(configuration)

        rewrite_payload = {"providerId": "fixture-beholdd", "modelId": MODEL, "text": "Hold rewrite."}
        rewrite = workers.submit(bridge, port, "prompt-library:reinterpret", rewrite_payload, status=422)
        wait_for((root / "rewrite-active").is_file)
        assert bridge(port, "chat:cancel", token["id"], token["receipt"])
        assert control(port, "list")["busy"]
        assert "serving a request" in control(port, "stop", SERVER, expected=422)

        second = bridge(port, "chat:stream", {**chat, "requestId": "forced-chat"})
        gate.unlink()
        pid = before["pid"]
        restarting = workers.submit(control, port, "restart", SERVER, {"force": True})
        wait_for((root / f"stopping-{pid}").is_file)
        bridge(port, "chat:stream", {**chat, "requestId": "blocked-chat"}, status=422)
        bridge(port, "prompt-library:reinterpret", rewrite_payload, status=422)
        failure = wait_for_update(port, second, 0, lambda update: update["phase"] != "running")
        assert failure["phase"] == "failed" and "stopped or restarted" in failure["error"], failure
        rewrite.result(timeout=5)
        gate.touch()
        after = restarting.result(timeout=7)
        assert after["ready"] and not after["busy"] and after["pid"] != pid, after
        assert after["endpoint"] == before["endpoint"] and after["detail"] == before["detail"], after
        assert json.loads((root / f"started-{after['pid']}").read_text()) == [
            "serve", "--config", str(custom), "--host", HOST, "--port", str(different),
        ]
        recovering = bridge(port, "chat:stream", {**chat, "requestId": "recovered-chat",
                                                      "messages": [{"id": "recovered", "role": "user", "content": "Recovered."}]})
        assert wait_for_update(port, recovering, 0, lambda item: item["phase"] != "running")["phase"] == "complete"
        with engine("beholdd", MODEL_LIST) as unrelated:
            unrelated_source = add(port, "unrelated-backend", unrelated.server_port)
            external_chat = start_payload(unrelated_source, "unrelated-chat", "Continue on a different port.")
            external_chat.update(threadId="fixture-chat", useTools=False)
            independent = bridge(port, "chat:stream", external_chat)
            assert unrelated.chat_started.wait(3)
            assert not control(port, "list")["busy"]
            assert not control(port, "stop", SERVER)["running"]
            assert bridge(port, "chat:drain", independent["id"], independent["receipt"], 0)["phase"] == "running"
            assert bridge(port, "chat:cancel", independent["id"], independent["receipt"])
            unrelated.chat_release.set()
        require_port_closed(different)

        release_listener = root / "release-listener"
        data = json.loads(custom.read_text())
        custom.write_text(json.dumps({**data, "releaseListener": str(release_listener)}))
        ownership = call(port, "start", {"port": different, "configPath": str(custom)})
        (root / "chat-active").unlink()
        unowned = bridge(port, "chat:stream", {**chat, "requestId": "lost-listener-chat"})
        wait_for((root / "chat-active").is_file)
        release_listener.touch()
        wait_for((root / f"released-{ownership['pid']}").is_file)
        assert "owns this inference listener" in control(port, "stop", SERVER, {"force": True}, expected=422)
        assert bridge(port, "chat:drain", unowned["id"], unowned["receipt"], 0)["phase"] == "running"
        assert bridge(port, "chat:cancel", unowned["id"], unowned["receipt"])
        assert not control(port, "stop", SERVER)["running"]

    with listener(MODEL_LIST) as external, app(ANTIMATTER_BEHOLDD_PORT=str(external),
                                               ANTIMATTER_BEHOLDD_BINARY=str(executable.with_name("missing"))) as port:
        for operation, arguments in (("stop", (SERVER, {"force": True})), ("start", (SERVER,)), ("restart", (SERVER,))):
            assert "managed outside Antimatter" in control(port, operation, *arguments, expected=422)
        outside = control(port, "list")
        assert outside["ownership"] == "external" and outside["ready"] and outside["pid"] is None, outside
        assert request(external, "GET", "/v1/models")[0] == 200

    with app(ANTIMATTER_BEHOLDD_BINARY=str(root / "missing")) as port:
        assert not control(port, "list")["startable"]
        control(port, "start", SERVER, expected=422)


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--package", type=Path)
    options = parser.parse_args()
    with tempfile.TemporaryDirectory(prefix="antimatter-engine-dashboard-") as scratch:
        check(Path(scratch), options.package.resolve() if options.package else None)
    print("Beholdd inference dashboard ownership, busy turns, force and supervised restart passed.")
