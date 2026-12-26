#!/usr/bin/env python3
"""Qualify paired Vulkan against two private ELF apps and a synthetic router."""

from argparse import ArgumentParser
from concurrent.futures import ThreadPoolExecutor
import json
from pathlib import Path
import subprocess
import sys
from tempfile import TemporaryDirectory
from uuid import uuid4

from cluster_local_engines import command
from cluster_paired_engines import app_env
from elf_package import bridge, packaged_server, private_env, require_port_closed, unused_port
from inference_node_controller import wait_for
from inference_node_host import configure, copy_node_code, pair_request, parse_code, running_node
from inference_servers import SERVER, fixture_installation
from keyring import keyring_daemon
from llama_vulkan import FIXTURE, ID, control
from llama_vulkan_chat import CHAT_HANDLER, active, completed, foreign_listener, ticket
from movie_media import private_dir
from movie_workbench import OWNER
from remote_tls_host import network
from workspace_bridge import create_threads


HOLD_STOP = """
if mode == 'hold-stop':
    import signal

    def stop_at_gate(_signal, _frame):
        Path('before-exit').touch()
        for _ in range(300):
            if Path('allow-exit').exists():
                break
            time.sleep(0.01)
        raise SystemExit(0)

    signal.signal(signal.SIGTERM, stop_at_gate)
"""


def verify(bundle, root):
    host, client = private_dir(root / "node"), root / "controller"
    target, node_port = unused_port(), unused_port()
    _, _, engine_env = fixture_installation(host, unused_port())
    engine_env = {name: value for name, value in engine_env.items() if name.startswith(("ANTIMATTER_BEHOLDD_", "BEHOLDD_"))}
    vendor = private_dir(host / "Private Vulkan installation")
    runtime = private_dir(vendor / "runtime")
    executable = runtime / "llama-server"
    fixture = FIXTURE.replace("class Handler(BaseHTTPRequestHandler):", HOLD_STOP +
                              "\nclass Handler(BaseHTTPRequestHandler):" + CHAT_HANDLER)
    executable.write_text(f"#!{sys.executable}\n" + fixture)
    executable.chmod(0o700)
    checkpoint = host / "Private Vulkan checkpoint.gguf"
    checkpoint.write_bytes(b"GGUF fixture bytes only")
    host_env, exchange = app_env(host, engine_env | {
        "ANTIMATTER_LLAMA_VULKAN_VENDOR": str(vendor), "ANTIMATTER_LLAMA_VULKAN_BINARY": "",
        "ANTIMATTER_LLAMA_VULKAN_MODEL": str(checkpoint), "ANTIMATTER_LLAMA_VULKAN_PORT": str(target),
    })
    client_env, _ = app_env(client)
    with packaged_server(bundle, host, host_env, use_fixture_exchange=True) as host_port, \
            packaged_server(bundle, client, client_env, use_fixture_exchange=True) as client_port:
        configure(host_port, node_port)
        status = running_node(host_port)
        endpoint, pin = status["endpoint"], status["certificatePin"]
        key = endpoint.removeprefix("https://")
        def offer(scopes):
            issued = bridge(host_port, "node-agent:pairing-offer", OWNER, scopes)
            code = copy_node_code(host_port, exchange, issued)
            return code, parse_code(code, issued, endpoint, pin)

        def pair(scopes):
            code, _ = offer(scopes)
            paired = bridge(client_port, "node-agent:pair", OWNER, code, timeout=15)
            assert paired["key"] == key and paired["scopes"] == scopes

        def authorization(scopes):
            _, parsed = offer(scopes)
            return {"Authorization": "Bearer " + pair_request(node_port, pin, parsed, body={"scopes": scopes})["credential"]}

        def row():
            snapshot = bridge(client_port, "cluster:snapshot", OWNER)
            return next(item for item in snapshot["nodes"] if item["key"] == key)

        def vulkan_status():
            engines = row()["engines"]
            return engines[0] if engines and len(engines) == 1 and engines[0]["id"] == ID else None

        def apply(operation, receipt=None, **fields):
            return command(client_port, operation, receipt, node=key, serverId=ID, **fields)

        def records():
            return {path.stem.removeprefix("record-") for path in runtime.glob("record-*.json")}

        def revoke(scopes):
            grants = bridge(host_port, "node-agent:status", OWNER)["controllers"]
            entry, = (entry for entry in grants if entry["scopes"] == scopes and not entry.get("revokedAt"))
            bridge(host_port, "node-agent:controller-revoke", OWNER, entry["id"])

        direct = {"requestId": str(uuid4()), "serverId": ID, "action": "start", "force": False}
        old_grant = authorization(["manage-engines", "interrupt-engines"])
        old_report = network(node_port, "GET", "/v1/engines", pin=pin, fields=old_grant)
        assert [engine["id"] for engine in old_report["engines"]] == [SERVER]
        assert network(node_port, "POST", "/v1/engines/action", pin=pin, fields=old_grant, body=direct,
                       status=403)["error"] == "SCOPE_REQUIRED"
        both = authorization(["manage-engines", "manage-vulkan", "interrupt-engines"])
        report = network(node_port, "GET", "/v1/engines", pin=pin, fields=both)
        assert {engine["id"] for engine in report["engines"]} == {SERVER, ID}
        assert network(node_port, "POST", "/v1/engines/action", pin=pin, fields=both,
                       body=direct | {"action": "restart", "force": True}, status=403)["error"] == "SCOPE_REQUIRED"
        pair(["inventory", "manage-engines"])
        apply("start", expect=403)
        assert not records()

        scope = ["inventory", "manage-vulkan"]
        pair(scope)
        wait_for(vulkan_status, "the Vulkan-only report contains only the Vulkan row", timeout=15)
        idle = vulkan_status()
        assert idle["startable"] and not idle["running"] and idle["ownership"] is None
        assert set(idle) == {"id", "name", "running", "ready", "ownership", "busy", "startable"}
        assert str(host) not in json.dumps(row()) and "Private Vulkan checkpoint" not in json.dumps(row())
        command(client_port, "start", node=key, expect=403)
        apply("start", owner="wrong-owner", expect=403)
        apply("stop", force=True, expect=403)
        with foreign_listener(target) as observed:
            apply("start", expect=422)
            apply("restart", expect=409)
            assert not records() and observed == []

        start_id = str(uuid4())
        started, = apply("start", start_id)
        first, = records()
        assert started["running"] and started["ready"] and started["ownership"] == "app"
        assert apply("start", start_id) == [started] and records() == {first}
        apply("stop", start_id, expect=409)
        key_file = Path(json.loads((runtime / f"record-{first}.json").read_text())["key_file"])
        assert key_file.read_text().strip() not in json.dumps([started, row()])

        create_threads(host_port, "primary")
        source, = (item for item in bridge(host_port, "providers:list") if item["id"] == ID)
        held = ticket(host_port, source, "paired-vulkan-busy", "Hold paired Vulkan fixture")
        active(host_port, held)
        wait_for(lambda: (vulkan_status() or {}).get("busy"), "the held router reached paired inventory", timeout=15)
        apply("stop", expect=409)
        apply("restart", expect=409)
        apply("restart", force=True, expect=403)
        assert records() == {first} and key_file.exists()
        assert bridge(host_port, "chat:cancel", held["id"], held["receipt"])
        completed(host_port, held, "cancelled")

        restart_id = str(uuid4())
        restarted, = apply("restart", restart_id)
        assert restarted["ready"] and len(records()) == 2 and not key_file.exists()
        assert apply("restart", restart_id) == [restarted] and len(records()) == 2
        stopped, = apply("stop")
        assert not stopped["running"] and not stopped["ready"]
        require_port_closed(target)

        # Revoke the grant precisely after a new child is spawned but before
        # it can bind. A later local or foreign listener is unaffected.
        (runtime / "scenario").write_text("race")
        late_start = str(uuid4())
        with ThreadPoolExecutor(max_workers=1) as workers:
            pending = workers.submit(apply, "start", late_start, expect=403)
            wait_for((runtime / "before-bind").is_file, "the owned router reached the test gate")
            revoke(scope)
            pending.result(timeout=18)
        (runtime / "allow-bind").touch()
        require_port_closed(target)
        assert not control(host_port, "list")["running"]
        count = len(records())
        assert count == 3

        # Revocation while the old process exits must also suppress the new
        # launch queued by an already-admitted restart.
        pair(scope)
        (runtime / "scenario").write_text("hold-stop")
        assert apply("start")[0]["ready"]
        count += 1
        assert len(records()) == count
        with ThreadPoolExecutor(max_workers=1) as workers:
            pending = workers.submit(apply, "restart", expect=403)
            wait_for((runtime / "before-exit").is_file, "restart stopped the exact owned router")
            revoke(scope)
            (runtime / "allow-exit").touch()
            pending.result(timeout=18)
        require_port_closed(target)
        assert len(records()) == count and not control(host_port, "list")["running"]

        pair(["inventory", "manage-engines"])
        apply("start", late_start, expect=403)
        wait_for(lambda: (row()["engines"] or [{}])[0].get("id") == SERVER,
                 "rotation leaves only the newer Beholdd scope", timeout=15)
        assert len(records()) == count
        require_port_closed(target)


def main():
    parser = ArgumentParser(description=__doc__)
    parser.add_argument("--package", type=Path, required=True)
    parser.add_argument("--isolated", type=Path)
    args = parser.parse_args()
    if args.isolated:
        with keyring_daemon():
            verify(args.package, args.isolated)
        return
    with TemporaryDirectory(prefix="am-paired-vulkan-") as temporary:
        root = Path(temporary)
        subprocess.run(["dbus-run-session", "--", sys.executable, str(Path(__file__).resolve()), "--package",
                        str(args.package.resolve()), "--isolated", str(root)], env=private_env(root / "env"),
                       check=True, timeout=100)
    print("Paired Vulkan grants, redaction, pinned lifecycle, duplicate receipts, and pending revocation passed.")


if __name__ == "__main__":
    main()
