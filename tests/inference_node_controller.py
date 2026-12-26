#!/usr/bin/env python3
"""Pair and forget a v55 inference node through the packaged desktop bridge."""

from argparse import ArgumentParser
from base64 import b64encode, urlsafe_b64encode
from concurrent.futures import ThreadPoolExecutor
from contextlib import contextmanager, suppress
from hashlib import sha256
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
import json
import os
from pathlib import Path
import ssl
import stat
import subprocess
import sys
from tempfile import TemporaryDirectory
from threading import Event, Thread
import time
from urllib.parse import urlencode

from elf_package import HOST, bridge, packaged_server, private_env, request
from keyring import keyring_daemon, keyring_secret
from movie_workbench import OWNER


def fixture_token(octet, width):
    return urlsafe_b64encode(bytes([octet]) * width).decode().rstrip("=")


NODE = fixture_token(13, 16)
CONTROLLER = fixture_token(17, 16)
OFFER = fixture_token(29, 16)
PAIR_SECRET = fixture_token(37, 32)
CREDENTIAL = CONTROLLER + "." + fixture_token(51, 32)
ROTATED = CONTROLLER + "." + fixture_token(71, 32)
NAME = "Pinned synthetic inference node"
ROSTER = "paired-inference-nodes.json"


class Fixture:
    def __init__(self):
        self.requests = []
        self.status = 200
        self.overrides = {}
        self.credential = CREDENTIAL
        self.hold = Event()
        self.hold.set()
        self.received = Event()
        self.reporter = None

    def respond(self, payload):
        return {"protocol": "antimatter-node-1", "node": {"id": NODE, "name": NAME},
                "controller": {"id": CONTROLLER, "scopes": payload["scopes"]}, "credential": self.credential} | self.overrides

    def code(self, **adjust):
        return "ANTIMATTER-NODE-V1?" + urlencode({
            "endpoint": self.endpoint, "node": NODE, "offer": OFFER, "secret": PAIR_SECRET, "pin": self.pin,
            "expires": int(time.time() * 1000) + 120_000, "scopes": "inventory,vitals",
        } | adjust)


@contextmanager
def fixture(directory):
    directory.mkdir(mode=0o700)
    subprocess.run(["openssl", "req", "-x509", "-newkey", "rsa:2048", "-nodes", "-days", "1", "-subj",
                    "/CN=synthetic inference node", "-keyout", "leaf.key", "-out", "leaf.pem"],
                   cwd=directory, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL, check=True)
    cert = directory / "leaf.pem"
    plan = Fixture()
    plan.pin = "sha256/" + b64encode(sha256(ssl.PEM_cert_to_DER_cert(cert.read_text())).digest()).decode()

    class Node(BaseHTTPRequestHandler):
        protocol_version = "HTTP/1.1"

        def log_message(self, *_):
            pass

        def do_GET(self):
            plan.requests.append((self.path, self.headers.get("Authorization"), None))
            if plan.reporter is None:
                self.send_error(405)
            else:
                plan.reporter(self)

        def do_POST(self):
            payload = json.loads(self.rfile.read(int(self.headers["Content-Length"])))
            plan.requests.append((self.path, self.headers.get("Authorization"), payload))
            plan.received.set()
            assert plan.hold.wait(8), "The synthetic node was never released"
            body = json.dumps(plan.respond(payload)).encode()
            self.send_response(plan.status)
            self.send_header("Content-Type", "application/json")
            self.send_header("Content-Length", str(len(body)))
            if plan.status == 307:
                self.send_header("Location", "/unexpected-redirect")
            self.end_headers()
            with suppress(BrokenPipeError, ConnectionResetError):
                self.wfile.write(body)

    tls = ssl.SSLContext(ssl.PROTOCOL_TLS_SERVER)
    tls.set_alpn_protocols(["http/1.1"])
    tls.load_cert_chain(cert, directory / "leaf.key")
    with ThreadingHTTPServer((HOST, 0), Node) as server:
        server.socket = tls.wrap_socket(server.socket, server_side=True)
        plan.endpoint = f"https://localhost:{server.server_port}"
        worker = Thread(target=server.serve_forever, daemon=True)
        worker.start()
        try:
            yield plan
        finally:
            plan.hold.set()
            server.shutdown()
            worker.join(timeout=5)


def assert_private(path):
    assert stat.S_IMODE(path.stat().st_mode) == 0o600


def stored_account(profile):
    path = profile / ROSTER
    assert_private(path)
    raw = path.read_text()
    assert all(secret not in raw for secret in (CREDENTIAL, ROTATED, PAIR_SECRET))
    row, = json.loads(raw)["peers"]
    stat_ = profile.stat()
    scope = sha256(f"{profile}:{stat_.st_dev}:{stat_.st_ino}".encode()).hexdigest()
    return f"inference-node:{scope}:{row['keyRef']}"


def failure(port, code, status=422):
    reply, body = request(port, "POST", "/api/bridge",
        headers={"Origin": f"http://{HOST}:{port}", "Content-Type": "application/json"},
        body=json.dumps({"channel": "node-agent:pair", "args": [OWNER, code]}), timeout=17)
    assert reply == status
    text = json.loads(body)["error"]
    assert all(secret not in text for secret in (CREDENTIAL, ROTATED, PAIR_SECRET))
    return text


def wait_for(predicate, description, timeout=15):
    deadline = time.monotonic() + timeout
    while time.monotonic() < deadline:
        if predicate():
            return
        time.sleep(.1)
    raise AssertionError(description)


def verify(bundle, root):
    profile = root / "profile"
    exchange = root / "exchange"
    for path in (profile, exchange):
        path.mkdir(mode=0o700)
    owner = exchange / "window-authority"
    owner.write_text(OWNER)
    owner.chmod(0o600)
    env = dict(os.environ) | {"ANTIMATTER_KEYRING": "on", "ANTIMATTER_STATE_DIR": str(profile),
                              "ANTIMATTER_FOLDER_EXCHANGE": str(exchange)}
    version = (bundle / "share/antimatter/release-version").read_text().strip()
    with fixture(root / "tls") as node:
        with packaged_server(bundle, root, env, use_fixture_exchange=True) as port:
            status = bridge(port, "node-agent:status", OWNER)
            assert status["available"] and status["reportsAvailable"] and not status["running"]
            assert status["vitalsAvailable"] and status["engineControlsAvailable"]
            bridge(port, "node-agent:status", status=403)
            bridge(port, "node-agent:paired", "wrong-owner", status=403)
            bridge(port, "node-agent:pair", "wrong-owner", node.code(), status=403)
            bridge(port, "node-agent:forget", "wrong-owner", "localhost:43210", status=403)
            bridge(port, "node-agent:configure", OWNER, {"enabled": True}, status=422)
            assert bridge(port, "node-agent:paired", OWNER) == [] and node.requests == []
            for invalid in (node.code() + "&node=" + NODE, node.code() + "&unexpected=x", node.code(pin="invalid"),
                            node.code(endpoint=node.endpoint + "/v1/pair"), node.code(scopes="unknown"),
                            node.code(expires=""), node.code(expires=1), node.code(secret="short")):
                assert failure(port, invalid)
            wrong_pin = "sha256/" + b64encode(bytes([42]) * 32).decode()
            assert "certificate" in failure(port, node.code(pin=wrong_pin))
            assert node.requests == []
            node.overrides = {"node": {"id": OFFER, "name": NAME}}
            assert "different box" in failure(port, node.code())
            node.overrides = {"controller": {"id": CONTROLLER, "scopes": ["manage-engines"]}}
            assert "permissions" in failure(port, node.code())
            node.overrides = {"credential": OFFER + "." + fixture_token(51, 32)}
            assert "incomplete" in failure(port, node.code())
            node.overrides = {}
            node.status = 307
            assert "refused" in failure(port, node.code())
            assert all(path == "/v1/pair" and auth is None for path, auth, _ in node.requests)
            assert bridge(port, "node-agent:paired", OWNER) == []
            assert not (profile / ROSTER).exists()

            node.status = 200
            node.hold.clear()
            node.received.clear()
            with ThreadPoolExecutor(max_workers=1) as concurrent:
                pending = concurrent.submit(bridge, port, "node-agent:pair", OWNER, node.code(), timeout=17)
                try:
                    assert node.received.wait(5)
                    assert "Wait" in failure(port, node.code())
                    assert bridge(port, "node-agent:paired", OWNER) == []
                finally:
                    node.hold.set()
                view = pending.result(timeout=12)
            count = len(node.requests)
            assert node.requests[-1][2] == {"offerId": OFFER, "secret": PAIR_SECRET,
                "controllerName": Path("/proc/sys/kernel/hostname").read_text().strip(), "clientVersion": "0.1.0",
                "scopes": ["inventory", "vitals"]}
            assert view == {"endpoint": node.endpoint, "key": node.endpoint.removeprefix("https://"),
                "nodeId": NODE, "name": NAME, "scopes": ["inventory", "vitals"], "pairedAt": view["pairedAt"],
                "lastSeenAt": None, "lastError": None}
            assert view["pairedAt"] > 0
            assert bridge(port, "node-agent:paired", OWNER) == [view]
            path, auth, payload = node.requests[-1]
            assert path == "/v1/pair" and auth is None
            assert set(payload) == {"offerId", "secret", "controllerName", "clientVersion", "scopes"} and payload["controllerName"]
            assert payload["offerId"] == OFFER and payload["secret"] == PAIR_SECRET
            assert payload["clientVersion"] == version and payload["scopes"] == ["inventory", "vitals"]
            account = stored_account(profile)
            assert keyring_secret(account) == CREDENTIAL
            assert len(node.requests) == count

        with packaged_server(bundle, root, env, use_fixture_exchange=True) as port:
            assert bridge(port, "node-agent:paired", OWNER) == [view]
            assert keyring_secret(account) == CREDENTIAL
            node.credential = ROTATED
            node.overrides = {"node": {"id": NODE, "name": ROTATED}}
            updated = bridge(port, "node-agent:pair", OWNER, node.code(), timeout=17)
            assert updated["name"] == "an unnamed box" and updated["key"] == view["key"]
            new_account = stored_account(profile)
            assert account != new_account
            assert keyring_secret(new_account) == ROTATED
            assert keyring_secret(account) == CREDENTIAL

        with packaged_server(bundle, root, env, use_fixture_exchange=True) as port:
            assert bridge(port, "node-agent:paired", OWNER) == [updated]
            wait_for(lambda: keyring_secret(account) == "", "The previous node key was not retired")
            assert bridge(port, "node-agent:forget", OWNER, updated["key"]) == []
            wait_for(lambda: keyring_secret(new_account) == "", "The forgotten node key was not removed")
            assert bridge(port, "node-agent:paired", OWNER) == []
            count = len(node.requests)
            assert all(path == "/v1/pair" and auth is None for path, auth, _ in node.requests)

        with packaged_server(bundle, root, env | {"ANTIMATTER_KEYRING": "off"}, use_fixture_exchange=True) as port:
            assert bridge(port, "node-agent:paired", OWNER) == []
            assert "keyring" in failure(port, node.code())
            assert len(node.requests) == count
            roster = profile / ROSTER
            private_target = profile / "fixture-protected.json"
            roster.rename(private_target)
            roster.symlink_to(private_target)
            before = private_target.read_bytes()
            bridge(port, "node-agent:paired", OWNER, status=422)
            bridge(port, "node-agent:forget", OWNER, updated["key"], status=422)
            assert private_target.read_bytes() == before and roster.is_symlink()


def main():
    parser = ArgumentParser(description=__doc__)
    parser.add_argument("--package", required=True, type=lambda value: Path(value).resolve())
    parser.add_argument("--isolated", type=Path)
    args = parser.parse_args()
    if args.isolated:
        with keyring_daemon():
            verify(args.package, args.isolated)
        return
    with TemporaryDirectory(prefix="am-node-") as directory:
        root = Path(directory)
        subprocess.run(["dbus-run-session", "--", sys.executable, str(Path(__file__).resolve()),
                        "--package", args.package, "--isolated", root], env=private_env(root / "env"),
                       check=True, timeout=110)
    print("The ELF paired an explicitly pasted v55 node over pinned TLS, rotated its keyring entry, and forgot it durably.")


if __name__ == "__main__":
    main()
