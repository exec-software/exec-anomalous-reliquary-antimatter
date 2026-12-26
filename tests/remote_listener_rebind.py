"""Rebind the packaged Remote listener while a paired Chat reply is held."""

from argparse import ArgumentParser
import os
from pathlib import Path
import socket
import subprocess
import sys
from tempfile import TemporaryDirectory
from threading import Event
from urllib.parse import urlencode

from chat_partial_recovery import PREFIX, provider, stored_thread
from desktop_window_actions import until
from elf_package import HOST, bridge, packaged_server, private_env
from image_preview import choose
from keyring import keyring_daemon
from local_chat import MODEL, add_source
from movie_media import private_dir, put_private
from movie_workbench import OWNER
from remote_readonly import local_pairing_offer, pair
from remote_tls_host import closed, network, pairing_request, wait_bind_error, wait_running
from workspace_bridge import create_threads


IPV6_LOOPBACK = "::1"


def listener_socket(address):
    return socket.socket(socket.AF_INET6 if address == IPV6_LOOPBACK else socket.AF_INET)


def verify(bundle, room, address_only=False):
    profile = private_dir(room / "profile")
    exchange = private_dir(room / "exchange")
    project = private_dir(room / "Confirmed workspace")
    put_private(exchange / "window-authority", OWNER.encode())
    put_private(exchange / "remote-pairing-window", b"f" * 48)
    env = os.environ | {"ANTIMATTER_KEYRING": "on", "ANTIMATTER_STATE_DIR": str(profile), "ANTIMATTER_FOLDER_EXCHANGE": str(exchange)}
    prompts = ("Held across listener rebind", "Held until the phone stops", "Held until device revocation", "Held until a failed bind",
               "Held until Remote is disabled")
    releases = {name: Event() for name in prompts}
    ports = set()

    def fresh_port(address):
        while True:
            with listener_socket(address) as probe:
                probe.bind((address, 0))
                port = probe.getsockname()[1]
            if port not in ports:
                ports.add(port)
                return port

    with provider() as (url, plans, requests), packaged_server(bundle, room, env, use_fixture_exchange=True) as main:
        plans.update({name: (releases[name], "complete") for name in prompts})
        create_threads(main, "primary")
        choose(main, exchange, "primary", project)
        source = add_source(main, url, MODEL)
        model = {"providerId": source["id"], "modelId": MODEL}
        address = HOST
        remote = fresh_port(address)
        bridge(main, "remote:configure", OWNER, {"address": address, "port": remote, "enabled": True})

        def state():
            return bridge(main, "remote:state", OWNER)

        pin = wait_running(state)["certificatePin"]
        device = pair(main, remote, pin, exchange, ["chat"])
        observer = pair(main, remote, pin, exchange, ["chat"])

        def api(method, path, *, bearer=device, payload=None, status=200):
            return network(remote, method, path, host=address, pin=pin, fields={"Authorization": "Bearer " + bearer},
                           body=payload, status=status)

        def bootstrap(bearer=device):
            return api("GET", "/v1/bootstrap?threadId=primary", bearer=bearer)

        def events(cursor, bearer=device):
            query = urlencode({"epoch": cursor["epoch"], "after": cursor["sequence"], "waitMs": 0})
            page = api("GET", "/v1/events?" + query, bearer=bearer)
            assert page["kind"] == "events", page
            return [record["event"] for record in page["events"]], page["cursor"]

        def text_reply(answer):
            thread = stored_thread(main)
            return next(message["content"] for message in thread["messages"] if message["id"] == answer)

        def start(index, bearer=device):
            snapshot = bootstrap(bearer)
            ids = {"threadId": "primary", "requestId": f"rebind-{index}-run", "userMessageId": f"rebind-{index}-user",
                   "responseMessageId": f"rebind-{index}-answer"}
            accepted = api("POST", "/v1/commands", bearer=bearer, status=202, payload={
                "protocolVersion": 1, "workspaceId": snapshot["workspace"]["id"], "projectId": snapshot["projects"][0]["id"],
                "commandId": f"rebind-{index}-start", "expectedThreadRevision": snapshot["selectedThread"]["revision"], "kind": "turn.start",
                "payload": ids | {"model": model, "content": prompts[index], "attachmentIds": [], "accessMode": "read"},
            })
            assert accepted["receipt"]["requestId"] == ids["requestId"]
            until(lambda: text_reply(ids["responseMessageId"]) == PREFIX, "held provider text checkpoint", timeout=9)
            return ids

        def switch():
            nonlocal address, remote
            old_address, old_port = address, remote
            if address_only:
                address = IPV6_LOOPBACK if address == HOST else HOST
                change = {"address": address}
            else:
                remote = fresh_port(address)
                change = {"port": remote}
            starting = bridge(main, "remote:configure", OWNER, change)
            assert starting["enabled"] and starting["starting"] and not starting["running"] and not starting["certificatePin"], starting
            closed(old_port, old_address)
            resumed = wait_running(state)
            authority = f"[{address}]" if address == IPV6_LOOPBACK else address
            assert resumed["certificatePin"] == pin and resumed["endpoint"] == f"https://{authority}:{remote}"

        initial = start(0)
        old_offer = local_pairing_offer(main, exchange)
        old_snapshot = bootstrap(observer)
        switch()
        new_snapshot = bootstrap(observer)
        assert new_snapshot["workspace"] == old_snapshot["workspace"]
        assert new_snapshot["activeTurns"], ("the listener change retired the held paired reply", text_reply(initial["responseMessageId"]), len(requests))
        resumed, = new_snapshot["activeTurns"]
        assert resumed["requestId"] == initial["requestId"] and resumed["responseMessageId"] == initial["responseMessageId"]
        assert len(requests) == 1 and text_reply(initial["responseMessageId"]) == PREFIX
        pairing_request(remote, pin, old_offer, host=address, status=401)
        offer = local_pairing_offer(main, exchange)
        assert offer["endpoint"] == state()["endpoint"]
        if address_only:
            issued = pairing_request(remote, pin, offer, host=address)
            assert bootstrap(issued["credential"]["token"])["workspace"] == old_snapshot["workspace"]
        releases[prompts[0]].set()

        def first_terminal():
            replay, _ = events(old_snapshot["cursor"], observer)
            return replay if any(event["kind"] == "turn.finished" for event in replay) else None

        replay = until(first_terminal, "original paired reply finishing on the rebound listener", timeout=10)
        assert [event["payload"]["content"] for event in replay if event["kind"] == "text.delta"] == ["finished"]
        assert text_reply(initial["responseMessageId"]) == PREFIX + "finished" and len(requests) == 1

        stopping = start(1)
        switch()
        snapshot = bootstrap()
        command = {"protocolVersion": 1, "workspaceId": snapshot["workspace"]["id"], "projectId": snapshot["projects"][0]["id"],
                   "commandId": "rebind-stopped", "kind": "turn.cancel", "payload": {"requestId": stopping["requestId"]}}
        assert api("POST", "/v1/commands", bearer=observer, payload=command, status=403)["error"]["code"] == "TURN_OWNERSHIP"
        api("POST", "/v1/commands", payload=command, status=202)
        releases[prompts[1]].set()
        assert bootstrap()["activeTurns"] == [] and text_reply(stopping["responseMessageId"]) == PREFIX

        revoked = start(2)
        switch()
        device_id = device.split(".", 1)[0]
        bridge(main, "remote:device-revoke", OWNER, device_id)
        api("GET", "/v1/bootstrap", status=401)
        assert bootstrap(observer)["activeTurns"] == []
        releases[prompts[2]].set()
        assert text_reply(revoked["responseMessageId"]) == PREFIX

        failed = start(3, observer)
        with listener_socket(address) as occupied:
            bad = fresh_port(address)
            occupied.bind((address, bad))
            occupied.listen(1)
            bridge(main, "remote:configure", OWNER, {"port": bad})
            wait_bind_error(state)
            closed(remote, address)
            assert bridge(main, "chat:remote-turns-get", OWNER)["turns"] == []
        releases[prompts[3]].set()
        assert text_reply(failed["responseMessageId"]) == PREFIX and len(requests) == 4
        remote = fresh_port(address)
        bridge(main, "remote:configure", OWNER, {"port": remote})
        assert wait_running(state)["certificatePin"] == pin
        turning_off = start(4, observer)
        bridge(main, "remote:configure", OWNER, {"enabled": False})
        disabled = state()
        assert not disabled["enabled"] and not disabled["running"] and not disabled["certificatePin"]
        closed(remote, address)
        assert bridge(main, "chat:remote-turns-get", OWNER)["turns"] == []
        releases[prompts[4]].set()
        assert text_reply(turning_off["responseMessageId"]) == PREFIX and len(requests) == 5


if __name__ == "__main__":
    parser = ArgumentParser(description=__doc__)
    parser.add_argument("--package", type=Path, required=True)
    parser.add_argument("--address-only", action="store_true", help="Switch between IPv4 and IPv6 loopback on the same port")
    parser.add_argument("--isolated", type=Path)
    args = parser.parse_args()
    bundle = args.package.resolve(strict=True)
    if args.isolated:
        with keyring_daemon():
            verify(bundle, args.isolated, args.address_only)
    else:
        with TemporaryDirectory(prefix="antimatter-remote-listener-rebind-") as directory:
            room = Path(directory)
            command = ["dbus-run-session", "--", sys.executable, Path(__file__).resolve(),
                       "--package", bundle, "--isolated", room]
            if args.address_only:
                command.append("--address-only")
            subprocess.run(command, env=private_env(room / "env"), check=True, timeout=150)
        print("The paired reply continued exactly once across a verified Remote rebind. Stop, revocation and a failed bind still ended live work.")
