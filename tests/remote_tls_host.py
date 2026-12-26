"""Exercise v55 pairing on pinned loopback TLS and explicit desktop hosting."""
from argparse import ArgumentParser
from base64 import b64decode, b64encode
from concurrent.futures import ThreadPoolExecutor
from contextlib import closing
from hashlib import sha256
from http.client import HTTPConnection, HTTPSConnection, RemoteDisconnected
import json
import os
from pathlib import Path
import re
import select
import socket
import ssl
import subprocess
import sys
from tempfile import TemporaryDirectory
import time
from urllib.parse import parse_qs, urlencode

from elf_package import HOST, bridge, packaged_server, private_env, unused_port
from keyring import keyring_daemon
from movie_workbench import OWNER

ROOT = Path(__file__).resolve().parents[1]
PROFILE = "ANTIMATTER_STATE_DIR"


def network(port, method, target, *, host=HOST, pin=None, fields=None, body=None, status=200):
    peer = HTTPConnection(host, port, timeout=17) if pin is None else HTTPSConnection(
        host, port, timeout=17, context=ssl._create_unverified_context())
    with closing(peer):
        peer.connect()
        if pin is not None:
            der = peer.sock.getpeercert(binary_form=True)
            assert "sha256/" + b64encode(sha256(der).digest()).decode() == pin
        headers = {"Connection": "close"} | (fields or {})
        if body is not None:
            headers["Content-Type"] = "application/json"
            body = json.dumps(body)
        peer.request(method, target, body, headers)
        reply = peer.getresponse()
        raw = reply.read()
        assert reply.status == status, (method, target.split("?")[0], reply.status, status)
        if pin is None:
            if reply.getheader("Content-Type", "").startswith("application/json"):
                return json.loads(raw)
            return raw
        assert reply.getheader("Cache-Control") == "no-store"
        assert reply.getheader("X-Content-Type-Options") == "nosniff"
        assert reply.getheader("Referrer-Policy") == "no-referrer"
        assert reply.getheader("Access-Control-Allow-Origin") is None
        return json.loads(raw)


def read_pipe(child):
    assert select.select([child.stdout], [], [], 4)[0], "The private transport fixture did not respond"
    return child.stdout.readline().strip()


def wait_running(read_state):
    deadline = time.monotonic() + 9
    while time.monotonic() < deadline:
        state = read_state()
        if state["running"]:
            return state
        assert state["starting"], state
        time.sleep(0.04)
    raise AssertionError("Remote host startup timed out")


def wait_bind_error(read_state):
    deadline = time.monotonic() + 9
    while time.monotonic() < deadline:
        state = read_state()
        if state["error"]:
            assert not state["running"] and "bind" in state["error"]
            return
        time.sleep(0.04)
    raise AssertionError("Remote did not report the unavailable bind address")


def closed(port, host=HOST):
    family = socket.AF_INET6 if ":" in host else socket.AF_INET
    with socket.socket(family) as local:
        local.settimeout(0.5)
        assert local.connect_ex((host, port)) != 0


def pairing_offer(child, plain, expected_pin):
    network(plain, "GET", "/offer")
    code = read_pipe(child)
    prefix = "ANTIMATTER-PAIRING-V1?"
    assert code.startswith(prefix)
    rows = parse_qs(code[len(prefix):], strict_parsing=True)
    assert set(rows) == {"endpoint", "host", "offer", "secret", "pin", "expires"}
    assert all(len(value) == 1 for value in rows.values())
    offer = {key: value[0] for key, value in rows.items()}
    assert len(offer["secret"]) == 43 and offer["pin"] == expected_pin
    return offer


def pairing_request(port, pin, offer, *, host=HOST, status=201, fields=None):
    body = {"offerId": offer["offer"], "deviceName": "Local synthetic fixture", "clientVersion": "0.55",
            "protocol": {"major": 1, "minor": 0}, "requestedCapabilities": ["chat", "files"]}
    return network(port, "POST", "/v1/pair", host=host, pin=pin, body=body, status=status,
                   fields={"Authorization": "Pair " + offer["secret"]} | (fields or {}))


def authenticate_events(port, pin, token, *, epoch="initial", after=0, wait=0, status=200):
    path = "/v1/events?" + urlencode({"epoch": epoch, "after": after, "waitMs": wait})
    return network(port, "GET", path, pin=pin, status=status, fields={"Authorization": "Bearer " + token})


def assert_pairing(issued, offer):
    assert set(issued) == {"protocol", "host", "workspace", "device", "credential"}
    assert issued["protocol"] == {"major": 1, "minor": 0}
    assert set(issued["host"]) == {"id", "name", "createdAt", "certificatePin"}
    assert issued["workspace"] == {key: issued["host"][key] for key in ("id", "name")}
    assert issued["host"]["id"] == offer["host"] and issued["host"]["certificatePin"] == offer["pin"]
    assert set(issued["device"]) == {"id", "name", "clientVersion", "capabilities", "maxAccess",
                                      "createdAt", "lastSeenAt", "revokedAt"}
    assert issued["device"]["capabilities"] == ["chat"]
    assert issued["device"]["revokedAt"] is None and issued["device"]["maxAccess"] == "full"
    assert issued["credential"]["scheme"] == "Bearer"
    assert issued["credential"]["token"].startswith(issued["device"]["id"] + ".")


def verify_wire(profile, sdk, stdlib, web):
    plain, tls = unused_port(), unused_port()
    while tls == plain:
        tls = unused_port()
    artifact = profile.parent / "remote-fixture.nil"
    subprocess.run([sdk / "bin/nilcompiler", "--quiet", "--no-bundle", "--emit-binary-nil",
                    "-I", stdlib, "-I", web / "src", "-I", ROOT / "backend", "-o", artifact,
                    ROOT / "tests/fixtures/remote_tls_host.matrix"], check=True, timeout=30)
    with subprocess.Popen([sdk / "bin/nilinterpreter", "--no-ai", artifact, "--", profile, str(plain), str(tls)],
                          stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True) as child:
        try:
            assert read_pipe(child) == "ready"
            assert network(plain, "GET", "/offer", status=422)
            closed(tls)
            network(plain, "GET", "/start")
            state = wait_running(lambda: network(plain, "GET", "/state"))
            pin = state["certificatePin"]
            assert state["endpoint"] == f"https://{HOST}:{tls}"
            network(tls, "GET", "/v1/events", pin=pin, status=401)
            obsolete = pairing_offer(child, plain, pin)
            offer = pairing_offer(child, plain, pin)
            assert offer["endpoint"] == state["endpoint"] and obsolete["offer"] != offer["offer"]
            assert pairing_request(tls, pin, obsolete, status=401)["error"]["code"] == "PAIRING_OFFER_INVALID"
            pairing_request(tls, pin, offer, fields={"Origin": "https://local.fixture"}, status=403)
            network(tls, "POST", "/v1/pair", pin=pin, fields={"Authorization": "Bearer " + offer["secret"]},
                    body={}, status=401)
            issued = pairing_request(tls, pin, offer)
            assert_pairing(issued, offer)
            token = issued["credential"]["token"]
            device = issued["device"]["id"]
            assert pairing_request(tls, pin, offer, status=401)["error"]["code"] == "PAIRING_OFFER_INVALID"
            view = network(plain, "GET", "/state")
            assert view["devices"] == [issued["device"]]
            assert token not in json.dumps(view) and offer["secret"] not in json.dumps(view)
            network(tls, "POST", "/v1/commands", pin=pin, fields={"Authorization": "Bearer " + token},
                    body={}, status=404)
            initial = authenticate_events(tls, pin, token)
            assert initial["kind"] == "reset" and initial["reason"] == "epoch_changed" and initial["minimumSequence"] == 0
            epoch = initial["cursor"]["epoch"]
            assert authenticate_events(tls, pin, token, epoch=epoch, after=4)["reason"] == "cursor_ahead"
            with ThreadPoolExecutor(max_workers=3) as workers:
                start = time.monotonic()
                deferred = workers.submit(authenticate_events, tls, pin, token, epoch=epoch, wait=11000)
                assert network(plain, "GET", "/health") == b"plain engine"
                expired = deferred.result(timeout=15)
                assert expired["events"] == [] and expired["cursor"]["epoch"] == epoch
                assert time.monotonic() - start >= 10.8
                subscriber = workers.submit(authenticate_events, tls, pin, token, epoch=epoch, wait=20000, status=401)
                time.sleep(0.35)
                network(plain, "GET", f"/revoke/{device}")
                assert subscriber.result(timeout=4)["error"]["code"] == "UNAUTHORIZED"
                assert authenticate_events(tls, pin, token, status=401)["error"]["code"] == "UNAUTHORIZED"

                survivor_offer = pairing_offer(child, plain, pin)
                paired = pairing_request(tls, pin, survivor_offer)
                survivor = paired["credential"]["token"]
                earlier_epoch = authenticate_events(tls, pin, survivor)["cursor"]["epoch"]
                lingering = pairing_offer(child, plain, pin)
                waiting = workers.submit(authenticate_events, tls, pin, survivor, epoch=earlier_epoch, wait=20000)
                time.sleep(0.35)
                network(plain, "GET", "/stop")
                try:
                    waiting.result(timeout=4)
                except (RemoteDisconnected, ConnectionResetError, ssl.SSLEOFError):
                    pass
                else:
                    raise AssertionError("A subscription survived listener stop")
            closed(tls)
            assert network(plain, "GET", "/health") == b"plain engine"
            assert network(plain, "GET", "/state")["running"] is False
            network(plain, "GET", "/start")
            assert wait_running(lambda: network(plain, "GET", "/state"))["certificatePin"] == pin
            assert pairing_request(tls, pin, lingering, status=401)["error"]["code"] == "PAIRING_OFFER_INVALID"
            authenticate_events(tls, pin, token, status=401)
            reopened = authenticate_events(tls, pin, survivor, epoch=earlier_epoch)
            assert reopened["kind"] == "reset" and reopened["cursor"]["epoch"] != earlier_epoch
            assert network(tls, "DELETE", "/v1/session", pin=pin, fields={"Authorization": "Bearer " + survivor}) == {"revoked": True}
            authenticate_events(tls, pin, survivor, status=401)
            network(plain, "GET", "/end")
            assert child.wait(timeout=5) == 0
            assert child.stdout.read() == "" and child.stderr.read() == ""
        except Exception as error:
            try:
                child.wait(timeout=0.1)
            except subprocess.TimeoutExpired:
                pass
            if child.poll() is not None:
                diagnostic = re.sub(r"[A-Za-z0-9_-]{22}\.[A-Za-z0-9_-]{43}|[A-Za-z0-9_-]{43,}", "<redacted>", child.stderr.read())
                raise AssertionError(f"The TLS fixture exited ({child.returncode}): {diagnostic[:500]}") from error
            if isinstance(error, RemoteDisconnected):
                state = network(plain, "GET", "/state")
                raise AssertionError(("TLS disconnected", state["running"], state["error"])) from error
            raise
        finally:
            if child.poll() is None:
                child.kill()
                child.wait(timeout=5)


def verify_desktop(bundle, workspace):
    profile = workspace / "desktop-profile"
    profile.mkdir(mode=0o700)
    exchange = workspace / "desktop-exchange"
    exchange.mkdir(mode=0o700)
    authority = exchange / "window-authority"
    authority.write_text(OWNER)
    authority.chmod(0o600)
    env = private_env(workspace / "desktop-env") | {
        "ANTIMATTER_KEYRING": "on", "DBUS_SESSION_BUS_ADDRESS": os.environ["DBUS_SESSION_BUS_ADDRESS"],
        PROFILE: str(profile), "ANTIMATTER_FOLDER_EXCHANGE": str(exchange),
    }
    tls = unused_port()
    with packaged_server(bundle, workspace, env, use_fixture_exchange=True) as main:
        state = bridge(main, "remote:state", OWNER)
        assert state["hostAvailable"] and not state["enabled"] and not state["running"]
        closed(tls)
        options = {"address": HOST, "port": tls, "enabled": True}
        read_state = lambda: bridge(main, "remote:state", OWNER)
        bridge(main, "remote:configure", "_" * 48, options, status=403)
        bridge(main, "remote:configure", OWNER, options | {"address": "0.0.0.0"}, status=422)
        closed(tls)
        with socket.socket() as occupied:
            occupied.bind((HOST, tls))
            occupied.listen(1)
            bridge(main, "remote:configure", OWNER, options)
            wait_bind_error(read_state)
        bridge(main, "remote:configure", OWNER, options)
        running = wait_running(read_state)
        pin = running["certificatePin"]
        assert running["endpoint"] == f"https://{HOST}:{tls}"
        network(tls, "GET", "/v1/events", pin=pin, status=401)
        bridge(main, "remote:pairing-offer", OWNER, status=422)
        bridge(main, "remote:pairing-offer", "_" * 48, status=403)
        lease = exchange / "remote-pairing-window"
        lease.write_text("f" * 48)
        lease.chmod(0o600)
        first = bridge(main, "remote:pairing-offer", OWNER)
        assert set(first) == {"id", "endpoint", "expiresAt", "capabilities", "maxAccess", "qrDataUrl"}
        assert first["endpoint"] == running["endpoint"] and first["capabilities"] == ["chat", "approvals"]
        prefix = "data:image/png;base64,"
        assert first["qrDataUrl"].startswith(prefix)
        png = b64decode(first["qrDataUrl"][len(prefix):], validate=True)
        assert png[:8] == b"\x89PNG\r\n\x1a\n" and png[16:24] == bytes((0, 0, 1, 0)) * 2
        assert bridge(main, "remote:pairing-active", OWNER, first["id"]) is True
        bridge(main, "remote:pairing-copy", OWNER, first["id"], status=422)
        second = bridge(main, "remote:pairing-offer", OWNER)
        assert second["id"] != first["id"] and second["qrDataUrl"] != first["qrDataUrl"]
        assert bridge(main, "remote:pairing-active", OWNER, first["id"]) is False
        assert bridge(main, "remote:pairing-cancel", OWNER, second["id"]) is True
        assert bridge(main, "remote:pairing-active", OWNER, second["id"]) is False
        third = bridge(main, "remote:pairing-offer", OWNER)
        lease.write_text("a" * 48)
        assert bridge(main, "remote:pairing-active", OWNER, third["id"]) is False
        bridge(main, "remote:configure", OWNER, {"enabled": False})
        closed(tls)
        assert not bridge(main, "remote:state", OWNER)["running"]
        bridge(main, "remote:configure", OWNER, {"enabled": True})
        assert wait_running(read_state)["certificatePin"] == pin
        network(tls, "GET", "/v1/events", pin=pin, status=401)
    closed(tls)
    with packaged_server(bundle, workspace, env, use_fixture_exchange=True) as main:
        state = bridge(main, "remote:state", OWNER)
        assert not state["enabled"] and not state["running"] and state["address"] == HOST
        closed(tls)
        cleared = bridge(main, "remote:configure", OWNER, {"address": None})
        assert not cleared["enabled"] and cleared["address"] is None


def verify(args):
    assert Path(os.environ["XDG_DATA_HOME"]).is_relative_to(args.isolated)
    profile = args.isolated / "wire-profile"
    profile.mkdir(mode=0o700)
    with keyring_daemon():
        verify_wire(profile, args.sdk, args.stdlib, args.web)
        verify_desktop(args.package, args.isolated)


def main():
    parser = ArgumentParser(description=__doc__)
    for option in ("package", "sdk", "stdlib", "web"):
        parser.add_argument(f"--{option}", required=True, type=lambda value: Path(value).resolve())
    parser.add_argument("--isolated", type=Path)
    args = parser.parse_args()
    if args.isolated:
        verify(args)
        return
    with TemporaryDirectory(prefix="antimatter-remote-tls-") as temporary:
        workspace = Path(temporary)
        command = ["dbus-run-session", "--", sys.executable, str(Path(__file__).resolve()), "--isolated", workspace]
        for option in ("package", "sdk", "stdlib", "web"):
            command.extend([f"--{option}", getattr(args, option)])
        subprocess.run(command, env=private_env(workspace / "env"), check=True, timeout=90)
    print("Remote pinned TLS pair, auth, revocation, subscriber expiry, restart, and plaintext app coexistence passed.")


if __name__ == "__main__":
    main()
