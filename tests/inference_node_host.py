#!/usr/bin/env python3
"""Qualify explicit inference node hosting and the native pairing authority."""

from argparse import ArgumentParser
from concurrent.futures import ThreadPoolExecutor
from contextlib import closing, suppress
from hashlib import sha256
from http.client import RemoteDisconnected
import json
import os
from pathlib import Path
import socket
import stat
import subprocess
import sys
from tempfile import TemporaryDirectory
from urllib.parse import parse_qs

from elf_package import HOST, bridge, packaged_server, private_env, unused_port
from inference_node_controller import wait_for
from keyring import keyring_daemon, keyring_secret
from movie_workbench import OWNER
from remote_readonly import pair as pair_remote
from remote_tls_host import closed, network, wait_running


def copy_node_code(port, exchange, offer):
    socket_path = exchange / "remote-clipboard.sock"
    with closing(socket.socket(socket.AF_UNIX)) as local, ThreadPoolExecutor(max_workers=1) as workers:
        local.bind(str(socket_path))
        socket_path.chmod(0o600)
        local.listen(1)
        local.settimeout(5)
        task = workers.submit(bridge, port, "node-agent:pairing-copy", OWNER, offer["id"])
        client, _ = local.accept()
        with closing(client), client.makefile("rb") as incoming:
            client.settimeout(4)
            assert incoming.readline().strip() == OWNER.encode()
            assert incoming.readline().strip() == offer["id"].encode()
            code = incoming.readline(2049).strip().decode()
            marker = exchange / "node-clipboard-offer"
            wait_for(lambda: marker.is_file() and marker.read_text() == offer["id"], "The Node copy was not scoped to its offer")
            client.sendall(b"1")
        assert task.result(timeout=5) is True
    socket_path.unlink()
    return code


def parse_code(code, offer, endpoint, pin):
    assert code.startswith("ANTIMATTER-NODE-V1?")
    fields = parse_qs(code.split("?", 1)[1], strict_parsing=True)
    assert list(fields) == ["endpoint", "node", "offer", "secret", "pin", "expires", "scopes"]
    assert all(len(value) == 1 for value in fields.values())
    result = {name: values[0] for name, values in fields.items()}
    assert result["endpoint"] == endpoint and result["pin"] == pin and result["offer"] == offer["id"]
    assert result["expires"] == str(offer["expiresAt"]) and result["scopes"].split(",") == offer["scopes"]
    assert len(result["node"]) == 22 and len(result["secret"]) == 43
    return result


def pair_request(tls, pin, code, *, body=None, status=200, fields=None):
    default = {"offerId": code["offer"], "secret": code["secret"], "controllerName": "Synthetic controller",
               "clientVersion": "0.55", "scopes": ["inventory", "manage-engines"]}
    return network(tls, "POST", "/v1/pair", pin=pin, fields=fields, body=default | (body or {}), status=status)


def inventory_request(tls, pin, credential=None, *, status):
    fields = {"Authorization": "Bearer " + credential} if credential else None
    return network(tls, "GET", "/v1/report", pin=pin, fields=fields, status=status)


def vitals_request(tls, pin, credential=None, *, status):
    fields = {"Authorization": "Bearer " + credential} if credential else None
    return network(tls, "GET", "/v1/vitals", pin=pin, fields=fields, status=status)


def host_state(port):
    return bridge(port, "node-agent:status", OWNER)


def running_node(port):
    wait_for(lambda: host_state(port)["running"], "The explicit inference listener did not start")
    return host_state(port)


def configure(port, tls):
    return bridge(port, "node-agent:configure", OWNER, {"enabled": True, "address": HOST, "port": tls})


def verify(bundle, root):
    profile, exchange = root / "profile", root / "exchange"
    for path in (profile, exchange):
        path.mkdir(mode=0o700)
    for key, value in {"window-authority": OWNER, "remote-pairing-window": "f" * 48}.items():
        target = exchange / key
        target.write_text(value)
        target.chmod(0o600)
    env = dict(os.environ) | {"ANTIMATTER_KEYRING": "on", "ANTIMATTER_STATE_DIR": str(profile),
                              "ANTIMATTER_FOLDER_EXCHANGE": str(exchange)}
    tls, remote = unused_port(), unused_port()

    with packaged_server(bundle, root, env, use_fixture_exchange=True) as port:
        baseline = host_state(port)
        assert not baseline["enabled"] and not baseline["running"] and not baseline["starting"]
        assert baseline["available"] and baseline["vitalsAvailable"] and baseline["engineControlsAvailable"]
        assert not baseline["inventoryOnly"] and baseline["port"] == 43129
        closed(tls)
        bridge(port, "node-agent:configure", "wrong-owner", {"enabled": True, "address": HOST, "port": tls}, status=403)
        bridge(port, "node-agent:configure", OWNER, {"enabled": True, "address": "0.0.0.0", "port": tls}, status=422)
        bridge(port, "node-agent:configure", OWNER, {"enabled": True, "address": HOST, "port": 443}, status=422)
        bridge(port, "node-agent:pairing-offer", OWNER, ["inventory"], status=422)
        with closing(socket.socket()) as occupied:
            occupied.bind((HOST, 0))
            occupied.listen(1)
            configure(port, occupied.getsockname()[1])
            wait_for(lambda: "could not bind" in (host_state(port)["error"] or ""), "A failed bind did not report its error")
            assert not host_state(port)["enabled"]
        assert configure(port, tls)["starting"]
        state = running_node(port)
        pin, endpoint = state["certificatePin"], state["endpoint"]
        assert endpoint == f"https://{HOST}:{tls}" and state["controllers"] == []
        assert inventory_request(tls, pin, status=401) == {"error": "UNAUTHORIZED", "message": "This node does not know you."}
        assert vitals_request(tls, pin, status=401)["error"] == "UNAUTHORIZED"
        network(tls, "GET", "/v1/engines", pin=pin, status=401)
        network(tls, "POST", "/v1/engines/action", pin=pin, body={}, status=401)
        bridge(port, "node-agent:pairing-offer", OWNER, ["unknown-scope"], status=422)
        bridge(port, "node-agent:pairing-offer", "wrong-owner", ["inventory"], status=403)

        first = bridge(port, "node-agent:pairing-offer", OWNER, ["inventory"])
        assert set(first) == {"id", "endpoint", "expiresAt", "scopes"} and first["scopes"] == ["inventory"]
        canceled = parse_code(copy_node_code(port, exchange, first), first, endpoint, pin)
        bridge(port, "node-agent:pairing-cancel", "other-window", first["id"], status=403)
        assert bridge(port, "node-agent:pairing-cancel", OWNER, first["id"])
        assert not bridge(port, "node-agent:pairing-copy", OWNER, first["id"])
        assert pair_request(tls, pin, canceled, status=401)["error"] == "PAIRING_REFUSED"

        second = bridge(port, "node-agent:pairing-offer", OWNER, ["inventory"])
        code = parse_code(copy_node_code(port, exchange, second), second, endpoint, pin)
        pair_request(tls, pin, code, fields={"Origin": "http://127.0.0.1"}, status=403)
        pair_request(tls, pin, code, body={"secret": "x" * 43}, status=401)
        issued = pair_request(tls, pin, code)
        credential = issued["credential"]
        controller = issued["controller"]
        assert issued["protocol"] == "antimatter-node-1" and issued["node"]["id"] == code["node"]
        assert controller["scopes"] == ["inventory"] and credential.startswith(controller["id"] + ".")
        assert set(issued) == {"protocol", "node", "controller", "credential"}
        assert set(controller) == {"id", "name", "clientVersion", "scopes", "createdAt", "lastSeenAt", "revokedAt"}
        assert pair_request(tls, pin, code, status=401)["error"] == "PAIRING_REFUSED"
        assert not bridge(port, "node-agent:pairing-copy", OWNER, second["id"])
        assert host_state(port)["controllers"] == [controller]
        assert vitals_request(tls, pin, credential, status=403)["error"] == "SCOPE_REQUIRED"
        bridge(port, "node-agent:controller-revoke", "wrong-owner", controller["id"], status=403)

        node_dir = profile / "node-agent"
        identity = json.loads((node_dir / "tls.json").read_text())
        raw_trust = (node_dir / "trust.json").read_text()
        trust = json.loads(raw_trust)
        assert stat.S_IMODE((node_dir / "trust.json").stat().st_mode) == 0o600
        assert stat.S_IMODE((node_dir / "tls.json").stat().st_mode) == 0o600
        assert "PRIVATE KEY" not in json.dumps(identity)
        assert all(secret not in raw_trust for secret in (credential, code["secret"], canceled["secret"]))
        assert len(trust["controllers"][0]["tokenHash"]) == 64 and len(trust["storeMac"]) == 64
        assert trust["identity"] == identity["hostId"] and identity["name"] == "Antimatter Inference Node"
        details = node_dir.stat()
        scope = sha256(f"{node_dir}:{details.st_dev}:{details.st_ino}".encode()).hexdigest()
        assert "PRIVATE KEY" in keyring_secret(f'inference-node-tls:{scope}:{identity["hostId"]}')
        assert len(keyring_secret(f'inference-node-trust:{scope}:{identity["hostId"]}')) == 43

        bridge(port, "remote:configure", OWNER, {"enabled": True, "address": HOST, "port": remote})
        remote_pin = wait_running(lambda: bridge(port, "remote:state", OWNER))["certificatePin"]
        assert remote_pin != pin
        other = pair_remote(port, remote, remote_pin, exchange, ["chat"])
        assert inventory_request(tls, pin, other, status=401)["error"] == "UNAUTHORIZED"
        assert network(remote, "GET", "/v1/bootstrap", pin=remote_pin, fields={"Authorization": "Bearer " + credential},
                       status=401)["error"]["code"] == "UNAUTHORIZED"

    closed(tls)
    with packaged_server(bundle, root, env, use_fixture_exchange=True) as port:
        reopened = running_node(port)
        assert reopened["certificatePin"] == pin and reopened["controllers"] == [controller]
        revoked = bridge(port, "node-agent:controller-revoke", OWNER, controller["id"])
        assert revoked["controllers"][0]["revokedAt"] > 0
        assert inventory_request(tls, pin, credential, status=401)["error"] == "UNAUTHORIZED"
        assert vitals_request(tls, pin, credential, status=401)["error"] == "UNAUTHORIZED"
        remaining = bridge(port, "node-agent:configure", OWNER, {"enabled": False})
        assert not remaining["enabled"] and not remaining["running"]
        closed(tls)

    with packaged_server(bundle, root, env, use_fixture_exchange=True) as port:
        assert not host_state(port)["running"]
        closed(tls)
        configure(port, tls)
        current = running_node(port)
        assert current["certificatePin"] == pin and current["controllers"][0]["revokedAt"] > 0
        assert inventory_request(tls, pin, credential, status=401)["error"] == "UNAUTHORIZED"
        protected = profile / "node-agent" / "trust.json"
        altered = json.loads(protected.read_text())
        altered["controllers"][0]["revokedAt"] = None
        protected.write_text(json.dumps(altered))
        wait_for(lambda: not host_state(port)["running"], "A replaced trust record did not retire the exact TLS listener")
        closed(tls)


def verify_inventory_fixture(sdk, stdlib, web, root):
    source = Path(__file__).with_name("inference_node_host_fixture.matrix")
    compiler = sdk / "bin/nilcompiler"
    interpreter = sdk / "bin/nilinterpreter"
    for name, flags in (("text", []), ("binary", ["--emit-binary-nil"])):
        profile = root / name
        profile.mkdir(mode=0o700)
        emitted = profile / "node-host.nil"
        subprocess.run([compiler, "--quiet", "--no-bundle", *flags, "-I", stdlib, "-I", web / "src",
                        "-I", source.parents[1] / "backend", "-o", emitted, source], check=True, timeout=20)
        node, control = unused_port(), unused_port()
        with subprocess.Popen([interpreter, emitted, profile, str(node), str(control)], stdout=subprocess.PIPE,
                              stderr=subprocess.PIPE, text=True) as child:
            try:
                def state():
                    assert child.poll() is None, f"The {name} node fixture exited unexpectedly: {child.stderr.read()[:300]}"
                    try:
                        return network(control, "GET", "/status")
                    except OSError:
                        return {}

                wait_for(lambda: state().get("running"), f"The {name} production node host did not bind")
                status = state()
                endpoint, pin = status["endpoint"], status["certificatePin"]
                offer = network(control, "GET", "/offer")
                fields = parse_code(offer["code"], offer["offer"], endpoint, pin)
                issued = pair_request(node, pin, fields)
                report = inventory_request(node, pin, issued["credential"], status=200)
                assert set(report) == {"protocol", "agentVersion", "nodeId", "name", "accelerators", "memoryFree", "memoryTotal",
                                       "checkpoints", "observedAt"}
                assert report["nodeId"] == issued["node"]["id"] and report["protocol"] == "antimatter-node-1"
                assert report["accelerators"] == [] and report["memoryTotal"] is None and report["memoryFree"] is None
                [checkpoint] = report["checkpoints"]
                assert checkpoint["name"] == "Owned synthetic checkpoint" and checkpoint["bytes"] == len(b"fixture model bytes")
                assert issued["credential"] not in json.dumps(report) and str(profile) not in json.dumps(report)
                assert vitals_request(node, pin, issued["credential"], status=403)["error"] == "SCOPE_REQUIRED"
                advanced = network(control, "POST", "/offer", body=["inventory", "vitals"])
                advanced_fields = parse_code(advanced["code"], advanced["offer"], endpoint, pin)
                detailed = pair_request(node, pin, advanced_fields, body={"scopes": ["inventory", "vitals", "manage-engines"]})
                assert detailed["controller"]["scopes"] == ["inventory", "vitals"]
                metrics = vitals_request(node, pin, detailed["credential"], status=200)
                assert metrics == {"observedAt": 1700000000123, "uptimeSeconds": 3607.5, "cpuUsage": .375, "cpuCores": 8,
                    "memoryUsed": 1342177280, "memoryTotal": 4294967296, "networkRx": 320, "networkTx": 128,
                    "gpus": [{"name": "Fixture accelerator", "usage": .25, "memoryUsed": 2147483648, "memoryTotal": 8589934592,
                              "celsius": 49, "watts": 72.5},
                             {"name": "Unknown gauge", "usage": None, "memoryUsed": None, "memoryTotal": 8,
                              "celsius": None, "watts": None}], "disks": [{"total": 8000, "used": 2048}]}
                assert "fixture-private-" not in json.dumps(metrics)
                cluster = network(control, "GET", "/cluster")
                [local] = cluster["nodes"]
                assert local["local"] and local["key"] == "local" and local["scopes"] == ["inventory", "vitals"]
                assert local["vitals"] == metrics and local["errors"] == {}
                assert local["report"] is None and local["engines"] is None
                failed = network(control, "GET", "/cluster-unavailable")["nodes"][0]
                assert failed["vitals"] is None and failed["errors"] == {"vitals": "Vitals could not be read."}
                assert "fixture-private-" not in json.dumps(failed)
                [local_roster] = network(control, "GET", "/roster")
                assert local_roster["local"] and "vitals" not in local_roster and local_roster["memoryTotal"] is None
                assert vitals_request(node, pin, issued["credential"], status=403)["error"] == "SCOPE_REQUIRED"
                roster = state()["controllers"]
                assert [entry["scopes"] for entry in roster] == [["inventory"], ["inventory", "vitals"]]
                network(control, "POST", "/revoke", body=detailed["controller"]["id"])
                assert vitals_request(node, pin, detailed["credential"], status=401)["error"] == "UNAUTHORIZED"
                expired = network(control, "GET", "/offer")
                expired_fields = parse_code(expired["code"], expired["offer"], endpoint, pin)
                network(control, "GET", "/expire")
                assert pair_request(node, pin, expired_fields, status=401)["error"] == "PAIRING_REFUSED"
                with suppress(RemoteDisconnected, ConnectionResetError):
                    network(control, "GET", "/quit")
                assert child.wait(timeout=6) == 0
                print(f"Verified the {name} NIL host and local Cluster shared the same bounded synthetic vitals, with scoped host revocation and isolated roster reads.")
            finally:
                if child.poll() is None:
                    child.terminate()
                    child.wait(timeout=5)


def main():
    parser = ArgumentParser(description=__doc__)
    parser.add_argument("--package", required=True, type=lambda value: Path(value).resolve())
    parser.add_argument("--isolated", type=Path)
    parser.add_argument("--sdk", type=Path)
    parser.add_argument("--stdlib", type=Path)
    parser.add_argument("--web", type=Path)
    args = parser.parse_args()
    fixture_args = (args.sdk, args.stdlib, args.web)
    if any(fixture_args) and not all(fixture_args):
        parser.error("--sdk, --stdlib, and --web must be provided together for the synthetic inventory fixture.")
    if args.isolated:
        with keyring_daemon():
            verify(args.package, args.isolated)
            if all(fixture_args):
                verify_inventory_fixture(*fixture_args, args.isolated)
        return
    with TemporaryDirectory(prefix="am-node-host-") as directory:
        root = Path(directory)
        nested = ["dbus-run-session", "--", sys.executable, str(Path(__file__).resolve()),
                  "--package", args.package, "--isolated", root]
        if all(fixture_args):
            nested += ["--sdk", args.sdk.resolve(), "--stdlib", args.stdlib.resolve(), "--web", args.web.resolve()]
        subprocess.run(nested, env=private_env(root / "env"), check=True, timeout=145)
    print("The packaged inference node hosted explicit v55 pairing, kept Node and Remote credentials separate, and preserved revocation.")


if __name__ == "__main__":
    main()
