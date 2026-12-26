#!/usr/bin/env python3
"""Exercise pinned read-only node inventory, stale data, and scoped cancellation."""

from argparse import ArgumentParser
from base64 import b64encode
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
from inference_node_controller import CREDENTIAL, NODE, OFFER, PAIR_SECRET, ROSTER, ROTATED, fixture, wait_for
from keyring import keyring_daemon
from movie_workbench import OWNER

CAPACITY_NAME = "Capacity fixture box"
GPU_NAME = "Fixture accelerator"
CHECKPOINT = "A prepared synthetic model"
CAPACITY_TOTAL = 24 * 1024 ** 3
CAPACITY_FREE = 13 * 1024 ** 3


def inventory(*, credential=CREDENTIAL, **overrides):
    return {"protocol": "antimatter-node-1", "agentVersion": "0.55", "nodeId": NODE, "name": CAPACITY_NAME,
            "accelerators": [{"name": GPU_NAME, "memoryTotal": CAPACITY_TOTAL, "memoryFree": CAPACITY_FREE,
                              "discarded": credential},
                             {"name": credential, "memoryTotal": None, "memoryFree": None}],
            "memoryTotal": CAPACITY_TOTAL, "memoryFree": CAPACITY_FREE, "observedAt": int(time.time() * 1000),
            "checkpoints": [{"id": "fixture-model", "name": CHECKPOINT, "bytes": 9000},
                            {"id": credential, "name": "Unusable row", "bytes": 4}], "private": credential} | overrides


def send_report(handler, status, value):
    encoded = json.dumps(value).encode()
    handler.send_response(status)
    handler.send_header("Content-Type", "application/json")
    handler.send_header("Content-Length", str(len(encoded)))
    handler.end_headers()
    with suppress(BrokenPipeError, ConnectionResetError):
        handler.wfile.write(encoded)


def verify(bundle, root):
    profile, exchange = root / "profile", root / "exchange"
    for folder in (profile, exchange):
        folder.mkdir(mode=0o700)
    owner = exchange / "window-authority"
    owner.write_text(OWNER)
    owner.chmod(0o600)
    env = dict(os.environ) | {"ANTIMATTER_KEYRING": "on", "ANTIMATTER_STATE_DIR": str(profile),
                              "ANTIMATTER_FOLDER_EXCHANGE": str(exchange)}
    held = Event()
    stopped = Event()

    def held_report(handler):
        handler.send_response(200)
        handler.send_header("Content-Type", "application/json")
        handler.send_header("Content-Length", "7000")
        handler.end_headers()
        handler.wfile.write(b"{")
        handler.wfile.flush()
        held.set()
        readable, _, _ = select.select([handler.connection], [], [], 8)
        if readable:
            try:
                if handler.connection.recv(1) == b"":
                    stopped.set()
            except (ConnectionResetError, ssl.SSLError):
                stopped.set()

    def only_inventory(handle):
        def dispatch(request):
            if request.path == "/v1/report":
                handle(request)
            else:
                send_report(request, 403, {"error": "SCOPE_REQUIRED"})
        return dispatch

    with fixture(root / "tls") as node:
        node.reporter = only_inventory(lambda handler: send_report(handler, 200, inventory()))
        with packaged_server(bundle, root, env, use_fixture_exchange=True) as port:
            for channel in ("nodes:list", "cluster:snapshot", "cluster:action"):
                bridge(port, channel, status=403)
                bridge(port, channel, None, status=403)
                bridge(port, channel, "wrong-owner", status=403)
            for channel in ("nodes:list", "cluster:snapshot"):
                bridge(port, channel, OWNER, "unexpected", status=400)
            bridge(port, "cluster:action", OWNER, status=400)
            bridge(port, "cluster:action", OWNER, "127.0.0.1:43129", {}, status=422)
            peer = bridge(port, "node-agent:pair", OWNER, node.code(scopes="inventory"), timeout=15)
            no_inventory = bridge(port, "node-agent:pair", OWNER,
                node.code(endpoint=node.endpoint.replace("localhost", "127.0.0.1"), scopes="vitals"), timeout=15)
            key = peer["key"]
            assert bridge(port, "node-agent:paired", OWNER) == [peer, no_inventory]
            assert all(method == "/v1/pair" for method, _, _ in node.requests)

            def cluster():
                snapshot = bridge(port, "cluster:snapshot", OWNER)
                assert snapshot["vitalsAvailable"] and snapshot["engineControlsAvailable"] and snapshot["actions"] == []
                for secret in (CREDENTIAL, ROTATED, PAIR_SECRET):
                    assert secret not in json.dumps(snapshot)
                return snapshot

            def row(snapshot, wanted):
                return next((entry for entry in snapshot["nodes"] if entry["key"] == wanted), {})

            def report_requests():
                return [args for args in node.requests if args[0] == "/v1/report"]

            def current():
                return row(cluster(), key)

            def reached(message):
                wait_for(lambda: message in current()["errors"].get("inventory", ""), message, timeout=14)

            roster = profile / ROSTER
            expected_disk = json.loads(roster.read_text())
            pinned = json.loads(json.dumps(expected_disk))
            pinned["peers"][0]["certificatePin"] = "sha256/" + b64encode(bytes([9]) * 32).decode()
            roster.write_text(json.dumps(pinned))
            reached("different certificate")
            assert report_requests() == [], "A bearer was sent despite the wrong TLS pin"
            roster.write_text(json.dumps(expected_disk))
            no_scope = row(cluster(), no_inventory["key"])
            assert no_scope["report"] is None and "inventory" not in no_scope["errors"]
            no_capacity = next(item for item in bridge(port, "nodes:list", OWNER) if item["key"] == no_inventory["key"])
            assert "inventory access" in no_capacity["agentError"]

            wait_for(lambda: current()["report"] is not None, "Bound node never returned its capacity")
            original = current()["report"]
            assert original["name"] == CAPACITY_NAME and original["nodeId"] == NODE
            assert original["memoryTotal"] == CAPACITY_TOTAL and original["memoryFree"] == CAPACITY_FREE
            assert [item["name"] for item in original["accelerators"]] == [GPU_NAME, "an accelerator"]
            assert [item["name"] for item in original["checkpoints"]] == [CHECKPOINT]
            assert report_requests() == [("/v1/report", "Bearer " + CREDENTIAL, None)]
            workforce = next(item for item in bridge(port, "nodes:list", OWNER) if item["key"] == key)
            assert workforce["capacityFrom"] == "agent" and workforce["paired"] and workforce["reachable"]
            assert workforce["memoryFree"] == CAPACITY_FREE and workforce["checkpoints"] == original["checkpoints"]
            seen = next(item for item in bridge(port, "node-agent:paired", OWNER) if item["key"] == key)["lastSeenAt"]
            assert seen and seen > 0

            node.reporter = only_inventory(lambda handler: send_report(handler, 200, inventory(nodeId=OFFER, name="Untrusted replacement")))
            reached("different node identity")
            assert current()["report"] == original and current()["peer"]["lastSeenAt"] == seen
            node.reporter = only_inventory(lambda handler: send_report(handler, 401, {"message": CREDENTIAL, "secret": PAIR_SECRET}))
            reached("no longer trusts")
            count = len(report_requests())
            check_end = time.monotonic() + 6.3
            while time.monotonic() < check_end:
                assert current()["report"] == original
                time.sleep(.2)
            assert len(report_requests()) == count, "The revoked key was retried"

        with packaged_server(bundle, root, env, use_fixture_exchange=True) as port:
            reopened = current()
            assert reopened["report"] is None and "no longer trusts" in reopened["errors"]["inventory"]
            assert reopened["peer"]["lastSeenAt"] == seen
            time.sleep(.4)
            assert len(report_requests()) == count, "Restart re-enabled a revoked credential"
            node.credential = ROTATED
            node.reporter = only_inventory(held_report)
            replaced = bridge(port, "node-agent:pair", OWNER, node.code(scopes="inventory"), timeout=15)
            assert replaced["key"] == key
            assert current()["report"] is None
            assert held.wait(6), "The newly paired bearer never entered the held report"
            assert report_requests()[-1] == ("/v1/report", "Bearer " + ROTATED, None)
            remaining = bridge(port, "node-agent:forget", OWNER, key)
            assert stopped.wait(5), "Forgetting the node left its pinned report connection alive"
            assert [item["key"] for item in remaining] == [no_inventory["key"]]
            assert not current()

            node.reporter = only_inventory(lambda handler: send_report(handler, 200, inventory(credential=ROTATED)))
            latest = bridge(port, "node-agent:pair", OWNER, node.code(scopes="inventory"), timeout=15)
            assert latest["lastSeenAt"] is None
            wait_for(lambda: current()["report"] is not None, "The replacement node did not return its capacity")
            saved_at = current()["peer"]["lastSeenAt"]
            count = len(report_requests())

        with packaged_server(bundle, root, env, use_fixture_exchange=True) as port:
            assert next(item for item in bridge(port, "node-agent:paired", OWNER) if item["key"] == key)["lastSeenAt"] == saved_at
            assert len(report_requests()) == count, "Opening the saved roster triggered a network request"
            assert bridge(port, "node-agent:forget", OWNER, key)[0]["key"] == no_inventory["key"]


def main():
    parser = ArgumentParser(description=__doc__)
    parser.add_argument("--package", required=True, type=lambda value: Path(value).resolve())
    parser.add_argument("--isolated", type=Path)
    args = parser.parse_args()
    if args.isolated:
        with keyring_daemon():
            verify(args.package, args.isolated)
        return
    with TemporaryDirectory(prefix="am-node-inventory-") as directory:
        root = Path(directory)
        subprocess.run(["dbus-run-session", "--", sys.executable, str(Path(__file__).resolve()),
                        "--package", args.package, "--isolated", root], env=private_env(root / "env"),
                       check=True, timeout=110)
    print("The ELF read pinned capacity, retained verified data, persisted the last success, and cancelled forgotten or revoked node access.")


if __name__ == "__main__":
    main()
