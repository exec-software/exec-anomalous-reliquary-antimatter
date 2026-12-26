#!/usr/bin/env python3
"""Exercise paired Cluster engine control between two disposable Antimatter ELF instances."""

from argparse import ArgumentParser
from pathlib import Path
import json
import os
import subprocess
import sys
from tempfile import TemporaryDirectory
from uuid import uuid4

from cluster_local_engines import command, external_engine
from elf_package import bridge, packaged_server, private_env, require_port_closed, unused_port
from inference_node_controller import wait_for
from inference_node_host import configure, copy_node_code, pair_request, parse_code, running_node
from inference_servers import SERVER, add, fixture_installation
from keyring import keyring_daemon
from local_chat import start_payload
from movie_workbench import OWNER
from remote_tls_host import network
from workspace_bridge import create_threads


def app_env(root, additions=None):
    root.mkdir(mode=0o700, exist_ok=True)
    profile, exchange = root / "profile", root / "exchange"
    for folder in (profile, exchange):
        folder.mkdir(mode=0o700)
    for name, lease in (("window-authority", OWNER), ("remote-pairing-window", "f" * 48)):
        path = exchange / name
        path.write_text(lease)
        path.chmod(0o600)
    env = dict(os.environ) | (additions or {}) | {"ANTIMATTER_KEYRING": "on",
        "ANTIMATTER_STATE_DIR": str(profile), "ANTIMATTER_FOLDER_EXCHANGE": str(exchange)}
    return env, exchange


def verify(bundle, root):
    host, client = root / "node", root / "controller"
    host.mkdir(mode=0o700)
    engine_port, node_port = unused_port(), unused_port()
    _, executable, engine_env = fixture_installation(host, engine_port)
    engine_config = {name: value for name, value in engine_env.items() if name.startswith(("ANTIMATTER_BEHOLDD_", "BEHOLDD_"))}
    host_env, host_exchange = app_env(host, engine_config)
    client_env, _ = app_env(client)
    with packaged_server(bundle, host, host_env, use_fixture_exchange=True) as host_port, \
            packaged_server(bundle, client, client_env, use_fixture_exchange=True) as client_port:
        configure(host_port, node_port)
        state = running_node(host_port)
        assert state["engineControlsAvailable"] is True
        endpoint, pin = state["endpoint"], state["certificatePin"]
        key = endpoint.removeprefix("https://")
        engine_route = "/v1/engines"
        action_route = engine_route + "/action"
        assert network(node_port, "GET", engine_route, pin=pin, status=401)["error"] == "UNAUTHORIZED"

        def create_offer(scopes):
            offer = bridge(host_port, "node-agent:pairing-offer", OWNER, scopes)
            code = copy_node_code(host_port, host_exchange, offer)
            return code, parse_code(code, offer, endpoint, pin)

        bridge(host_port, "node-agent:pairing-offer", OWNER, ["interrupt-engines"], status=422)

        def engine(scopes=None):
            snapshot = bridge(client_port, "cluster:snapshot", OWNER, timeout=8)
            assert snapshot["engineControlsAvailable"] is True, snapshot
            row = next(item for item in snapshot["nodes"] if item["key"] == key)
            if scopes is not None:
                assert row["scopes"] == scopes
            return row

        code, _ = create_offer(["inventory"])
        assert bridge(client_port, "node-agent:pair", OWNER, code, timeout=15)["key"] == key
        assert engine(["inventory"])["engines"] is None
        command(client_port, "start", node=key, expect=403)
        assert not list(host.glob("started-*"))
        assert bridge(client_port, "node-agent:forget", OWNER, key) == []

        _, read_ticket = create_offer(["inventory"])
        read_credential = pair_request(node_port, pin, read_ticket)["credential"]
        unauthorized = {"Authorization": "Bearer " + read_credential}
        assert network(node_port, "GET", engine_route, pin=pin, fields=unauthorized, status=403)["error"] == "SCOPE_REQUIRED"

        _, admin_ticket = create_offer(["manage-engines"])
        admin = pair_request(node_port, pin, admin_ticket, body={"scopes": ["manage-engines"]})
        authorization = {"Authorization": "Bearer " + admin["credential"]}
        report = network(node_port, "GET", engine_route, pin=pin, fields=authorization)
        assert list(report) == ["engines"] and report["engines"][0]["id"] == SERVER

        code, _ = create_offer(["inventory", "vitals", "manage-engines"])
        peer = bridge(client_port, "node-agent:pair", OWNER, code, timeout=15)
        assert peer["key"] == key and peer["scopes"] == ["inventory", "vitals", "manage-engines"]
        try:
            wait_for(lambda: engine()["engines"], "The paired TLS snapshot never returned engines", timeout=15)
        except AssertionError as error:
            raise AssertionError(engine()["errors"]) from error
        [idle] = engine()["engines"]
        assert idle["id"] == SERVER and idle["startable"] and not idle["running"]
        assert set(idle) == {"id", "name", "running", "ready", "ownership", "busy", "startable"}
        assert str(host) not in json.dumps(engine()) and read_credential not in json.dumps(engine())
        command(client_port, "start", node=key, owner="wrong-owner", expect=403)
        command(client_port, "restart", node=key, expect=409)
        command(client_port, "stop", node=key, expect=403, force=True)

        action_id = str(uuid4())
        [active] = command(client_port, "start", action_id, node=key)
        assert active["running"] and active["ready"] and active["ownership"] == "app"
        assert len(list(host.glob("started-*"))) == 1 and engine()["engines"] == [active]
        [replayed] = command(client_port, "start", action_id, node=key)
        assert replayed == active and len(list(host.glob("started-*"))) == 1
        command(client_port, "stop", action_id, node=key, expect=409)
        assert engine()["engines"] is None

        create_threads(host_port, "cluster-paired-test")
        source = add(host_port, "cluster-paired-fixture", engine_port)
        turn = start_payload(source, "cluster-paired-busy", "Hold chat.")
        turn.update(threadId="cluster-paired-test", useTools=False)
        chat = bridge(host_port, "chat:stream", turn)
        wait_for((host / "chat-active").is_file, "The disposable engine never entered its Chat request")
        wait_for(lambda: next(iter(engine()["engines"] or []), {}).get("busy"), "Active inference did not reach the paired inventory", timeout=15)
        command(client_port, "stop", node=key, expect=409)
        command(client_port, "restart", node=key, expect=409)
        assert "permission to interrupt" in command(client_port, "restart", node=key, expect=403, force=True)
        direct_force = {"requestId": str(uuid4()), "serverId": SERVER, "action": "restart", "force": True}
        assert network(node_port, "POST", action_route, pin=pin, fields=authorization, body=direct_force,
                       status=403)["error"] == "SCOPE_REQUIRED"
        assert not list(host.glob("stopped-*"))
        assert bridge(host_port, "chat:cancel", chat["id"], chat["receipt"])
        (host / "finish-inference").touch()

        [previous] = [path.name.removeprefix("started-") for path in host.glob("started-*")]
        restart_id = str(uuid4())
        [replacement] = command(client_port, "restart", restart_id, node=key)
        assert replacement["running"] and replacement["ready"] and replacement["ownership"] == "app"
        assert (host / f"stopped-{previous}").exists() and len(list(host.glob("started-*"))) == 2
        assert command(client_port, "restart", restart_id, node=key) == [replacement]
        assert len(list(host.glob("started-*"))) == 2
        [stopped] = command(client_port, "stop", node=key)
        assert not stopped["running"] and engine()["engines"] == [stopped]
        require_port_closed(engine_port)

        with external_engine(executable, root / "unowned", engine_port):
            command(client_port, "start", node=key, expect=403)
            command(client_port, "stop", node=key, expect=403)
            command(client_port, "restart", node=key, expect=403)

        network(node_port, "POST", action_route, pin=pin, fields=authorization | {"Origin": "https://example.invalid"},
                body={}, status=403)
        network(node_port, "POST", action_route, pin=pin, fields=authorization, body={}, status=422)
        grants = bridge(host_port, "node-agent:status", OWNER)["controllers"]
        grant = next(row for row in grants if row["scopes"] == peer["scopes"])
        bridge(host_port, "node-agent:controller-revoke", OWNER, grant["id"])
        command(client_port, "start", node=key, expect=401)
        wait_for(lambda: "no longer trusts" in engine()["errors"].get("engines", ""),
                 "Revoked engine data stayed available", timeout=12)
        assert engine()["engines"] is None and len(list(host.glob("started-*"))) == 2
        command(client_port, "start", node=key, expect=403)
        assert bridge(client_port, "node-agent:forget", OWNER, key) == []
        audit = bridge(client_port, "cluster:snapshot", OWNER)["actions"]
        assert any(row["node"] == key and row["action"] == "start" and row["outcome"] == "succeeded" for row in audit)
        assert any(row["node"] == key and row["action"] == "restart" and row["outcome"] == "succeeded" for row in audit)
        assert any(row["node"] == key and row["action"] == "stop" and row["outcome"] == "succeeded" for row in audit)
        require_port_closed(engine_port)

        active_scope = ["inventory", "manage-engines", "interrupt-engines"]
        code, _ = create_offer(active_scope)
        peer = bridge(client_port, "node-agent:pair", OWNER, code, timeout=15)
        assert peer["scopes"] == active_scope
        wait_for(lambda: any(item["startable"] and item["ownership"] != "external" for item in (engine()["engines"] or [])),
                 "The newly paired controller never observed that the former external listener was gone", timeout=20)
        [active] = command(client_port, "start", node=key)
        assert active["ready"] and active["ownership"] == "app"
        before = {path.name.removeprefix("started-") for path in host.glob("started-*")}
        (host / "chat-active").unlink()
        (host / "finish-inference").unlink()
        renewed = dict(turn, requestId="cluster-paired-approved")
        chat = bridge(host_port, "chat:stream", renewed)
        wait_for((host / "chat-active").is_file, "The disposable engine never entered its second Chat request")
        wait_for(lambda: next(iter(engine()["engines"] or []), {}).get("busy"), "The paired engine never reported its second turn", timeout=15)
        [forced] = command(client_port, "restart", direct_force["requestId"], node=key, force=True)
        assert forced["ready"] and forced["ownership"] == "app"
        assert bridge(host_port, "chat:drain", chat["id"], chat["receipt"], 0)["phase"] == "failed"
        assert command(client_port, "restart", direct_force["requestId"], node=key, force=True) == [forced]
        command(client_port, "restart", direct_force["requestId"], node=key, expect=409)
        after = {path.name.removeprefix("started-") for path in host.glob("started-*")}
        assert len(after - before) == 1
        assert any(row["node"] == key and row["action"] == "restart" and row["forced"] and row["outcome"] == "succeeded"
                   for row in bridge(client_port, "cluster:snapshot", OWNER)["actions"])
        command(client_port, "stop", node=key)
        require_port_closed(engine_port)
        grants = bridge(host_port, "node-agent:status", OWNER)["controllers"]
        grant = next(row for row in grants if row["scopes"] == active_scope)
        bridge(host_port, "node-agent:controller-revoke", OWNER, grant["id"])
        command(client_port, "restart", node=key, force=True, expect=401)
        require_port_closed(engine_port)


def main():
    parser = ArgumentParser(description=__doc__)
    parser.add_argument("--package", type=Path, required=True)
    parser.add_argument("--isolated", type=Path)
    args = parser.parse_args()
    if args.isolated is not None:
        with keyring_daemon():
            verify(args.package, args.isolated)
        return
    with TemporaryDirectory(prefix="am-cluster-engine-pair-") as room:
        root = Path(room)
        subprocess.run(["dbus-run-session", "--", sys.executable, str(Path(__file__).resolve()), "--package",
            str(args.package.resolve()), "--isolated", str(root)], env=private_env(root / "env"), check=True, timeout=115)
    print("Paired Cluster verified scoped lifecycle, separate interruption consent, pinned TLS, idempotence, and revocation.")


if __name__ == "__main__":
    main()
