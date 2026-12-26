#!/usr/bin/env python3
"""Verify scoped paired-node Vitals over pinned TLS without host hardware."""

from argparse import ArgumentParser
from contextlib import suppress
import json
import os
from pathlib import Path
import select
import ssl
import subprocess
import sys
from tempfile import TemporaryDirectory
from threading import Event
import time

from elf_package import bridge, packaged_server, private_env
from inference_node_controller import CREDENTIAL, PAIR_SECRET, ROTATED, fixture, wait_for
from inference_node_reports import inventory, send_report
from keyring import keyring_daemon
from movie_workbench import OWNER

VITALS_GPU = "Synthetic Vitals accelerator"


def metrics(credential=ROTATED):
    return {"observedAt": 1700000000123, "uptimeSeconds": 3650, "cpuUsage": .375, "cpuCores": 8,
            "memoryUsed": 2 * 1024 ** 3, "memoryTotal": 8 * 1024 ** 3, "networkRx": 800.5, "networkTx": 16,
            "gpus": [{"name": VITALS_GPU, "usage": .25, "memoryUsed": 1024 ** 3, "memoryTotal": 4 * 1024 ** 3,
                      "celsius": 49, "watts": 72.5, "privateSerial": "fixture-private-serial"},
                     {"name": credential.split(".")[1], "usage": 8, "watts": -1}],
            "disks": [{"used": 1024 ** 3, "total": 5 * 1024 ** 3, "mount": "/fixture-private-mount"},
                      {"used": 5, "total": 1}],
            "processes": [{"name": "fixture-private-command", "credential": credential}]}


def verify(bundle, root):
    profile, exchange = root / "profile", root / "exchange"
    for folder in (profile, exchange):
        folder.mkdir(mode=0o700)
    owner = exchange / "window-authority"
    owner.write_text(OWNER)
    owner.chmod(0o600)
    env = dict(os.environ) | {"ANTIMATTER_KEYRING": "on", "ANTIMATTER_STATE_DIR": str(profile),
                              "ANTIMATTER_FOLDER_EXCHANGE": str(exchange)}
    opened, closed = Event(), Event()

    def hold(request):
        request.send_response(200)
        request.send_header("Content-Type", "application/json")
        request.send_header("Content-Length", "7000")
        request.end_headers()
        request.wfile.write(b"{")
        request.wfile.flush()
        opened.set()
        if select.select([request.connection], [], [], 8)[0]:
            with suppress(ssl.SSLError):
                try:
                    if request.connection.recv(1) == b"":
                        closed.set()
                except ConnectionResetError:
                    closed.set()

    status, payload = 200, metrics()
    with fixture(root / "tls") as node:
        def route(request):
            if request.path == "/v1/report":
                send_report(request, 200, inventory(credential=node.credential))
            elif request.path == "/v1/vitals":
                assert request.headers["Authorization"] == "Bearer " + node.credential
                if payload is None:
                    hold(request)
                else:
                    send_report(request, status, payload)
            else:
                raise AssertionError(f"Unexpected synthetic route {request.path}")

        node.reporter = route
        with packaged_server(bundle, root, env, use_fixture_exchange=True) as port:
            pair = bridge(port, "node-agent:pair", OWNER, node.code(scopes="inventory"), timeout=15)

            def current():
                snapshot = bridge(port, "cluster:snapshot", OWNER)
                assert snapshot["vitalsAvailable"] and snapshot["engineControlsAvailable"]
                assert "fixture-private-" not in json.dumps(snapshot)
                assert all(secret not in json.dumps(snapshot) for secret in (CREDENTIAL, ROTATED, PAIR_SECRET))
                return next((item for item in snapshot["nodes"] if item["key"] == pair["key"]), {})

            def calls():
                return [request for request in node.requests if request[0] == "/v1/vitals"]

            wait_for(lambda: current().get("report"), "Capacity never arrived for the inventory-only grant")
            assert current()["vitals"] is None and not calls()

            node.credential = ROTATED
            fresh = bridge(port, "node-agent:pair", OWNER, node.code(), timeout=15)
            assert fresh["scopes"] == ["inventory", "vitals"] and fresh["key"] == pair["key"]
            assert bridge(port, "node-agent:paired", OWNER)[0]["lastSeenAt"] is None
            bridge(port, "nodes:list", OWNER)
            time.sleep(.3)
            assert not calls(), "A capacity-only roster triggered the Vitals route"

            wait_for(lambda: current().get("vitals"), "Pinned Vitals did not arrive")
            observed = current()["vitals"]
            assert calls() == [("/v1/vitals", "Bearer " + ROTATED, None)]
            assert observed == {"observedAt": 1700000000123, "uptimeSeconds": 3650, "cpuUsage": .375, "cpuCores": 8,
                "memoryUsed": 2 * 1024 ** 3, "memoryTotal": 8 * 1024 ** 3, "networkRx": 800.5, "networkTx": 16,
                "gpus": [{"name": VITALS_GPU, "usage": .25, "memoryUsed": 1024 ** 3, "memoryTotal": 4 * 1024 ** 3,
                          "celsius": 49, "watts": 72.5},
                         {"name": "GPU", "usage": None, "memoryUsed": None, "memoryTotal": None, "celsius": None, "watts": None}],
                "disks": [{"used": 1024 ** 3, "total": 5 * 1024 ** 3}]}

            payload = metrics() | {"observedAt": "unusable"}
            wait_for(lambda: "invalid vitals" in current()["errors"].get("vitals", ""), "Invalid Vitals never settled", timeout=15)
            assert current()["vitals"] == observed, "A transient failure erased or refreshed the previous sample"

            status, payload = 403, {"secret": ROTATED}
            wait_for(lambda: "Pair again" in current()["errors"].get("vitals", ""), "Scope revocation never settled", timeout=15)
            assert current()["vitals"] is None and current()["report"] is not None
            assert bridge(port, "node-agent:paired", OWNER)[0]["lastSeenAt"] is not None

            payload = None
            ticket = bridge(port, "node-agent:pair", OWNER, node.code(scopes="vitals"), timeout=15)
            assert ticket["scopes"] == ["vitals"]
            prior = len(node.requests)

            def requested_vitals():
                entry = current()
                assert entry["report"] is None and "inventory" not in entry["errors"]
                return opened.is_set()

            wait_for(requested_vitals, "A Vitals-only pairing never requested its reading", timeout=15)
            assert [path for path, *_ in node.requests[prior:]] == ["/v1/vitals"]
            assert bridge(port, "node-agent:forget", OWNER, ticket["key"]) == []
            assert closed.wait(5), "Forgetting the node did not close the in-flight Vitals exchange"
            assert current() == {}


def main():
    parser = ArgumentParser(description=__doc__)
    parser.add_argument("--package", type=Path, required=True)
    parser.add_argument("--isolated", type=Path)
    args = parser.parse_args()
    if args.isolated:
        with keyring_daemon():
            verify(args.package, args.isolated)
        return
    with TemporaryDirectory(prefix="am-node-vitals-") as room:
        root = Path(room)
        subprocess.run(["dbus-run-session", "--", sys.executable, str(Path(__file__).resolve()),
                        "--package", args.package.resolve(), "--isolated", root], env=private_env(root / "env"),
                       check=True, timeout=85)
    print("Paired Vitals verified explicit scope, redacted data, stale and revoked access, and cancellation on Forget.")


if __name__ == "__main__":
    main()
