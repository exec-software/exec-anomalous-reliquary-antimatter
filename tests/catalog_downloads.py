#!/usr/bin/env python3
"""Exercise verified GGUF downloads through the packaged bridge and private TLS."""

import argparse
from contextlib import contextmanager
from hashlib import sha256
from http.server import BaseHTTPRequestHandler
import json
from pathlib import Path
import socket
import struct
import tempfile
from threading import Event
import time
from urllib.parse import parse_qs, urlsplit

from discover import bridge_error, verify_browser
from elf_package import packaged_server, private_env
from hosted_chat import tls_server
from smoke import bridge
from workspace_bridge import create_threads

REVISION = "a" * 40
FILENAME = "weights/Fixture-Q4_K_M.gguf"
PREFIX = 768 * 1024
CONTENT = b"GGUF" + bytes(range(256)) * 8192
PRIVATE = "this fixture must never be sent as a Hub credential"


def gguf_fixture():
    def gguf_text(content):
        raw = content.encode()
        return struct.pack("<Q", len(raw)) + raw

    fields = {
        "general.architecture": "qwen3",
        "general.name": "Verified local fixture",
        "qwen3.context_length": 32768,
        "general.file_type": 15,
    }
    header = b"GGUF" + struct.pack("<IQQ", 3, 0, len(fields))
    for key, value in fields.items():
        field = struct.pack("<I", 8) + gguf_text(value) if isinstance(value, str) else struct.pack("<II", 4, value)
        header += gguf_text(key) + field
    return header + b"\0" * (65536 - len(header))


METADATA_CONTENT = gguf_fixture()


@contextmanager
def download_origin(trust, tokens=(), before_metadata=None, payloads=None):
    requests = []
    started = Event()
    release = Event()
    bodies = {"Facts": METADATA_CONTENT} | (payloads or {})
    replies = {"Paused": "wait", "Dropped": "drop", "BadRange": "drop", "IgnoredRange": "drop",
               "WrongDigest": "corrupt", "Foreign": "foreign", "WrongRevision": "wrong-revision",
               "Gated": "gated", "Browser": "complete", "UnavailableRange": "drop", "Facts": "complete"}

    class Origin(BaseHTTPRequestHandler):
        protocol_version = "HTTP/1.1"

        def log_message(self, *_args):
            pass

        def head(self, status, size, **headers):
            self.send_response(status)
            self.send_header("Content-Length", str(size))
            for name, value in headers.items():
                self.send_header(name.replace("_", "-"), str(value))
            self.end_headers()

        def document(self, document, status=200):
            raw = json.dumps(document).encode()
            self.head(status, len(raw), Content_Type="application/json")
            self.wfile.write(raw)

        def do_GET(self):
            target = urlsplit(self.path)
            path = target.path
            requests.append((path, target.query, dict(self.headers)))
            try:
                authorized = self.headers.get("Authorization", "").removeprefix("Bearer ") in tokens
                if path == "/api/whoami-v2":
                    if authorized:
                        self.document({"name": "fixture-account", "fullname": "Fixture Account", "auth": {"accessToken": {
                            "displayName": "Fixture read token", "role": "read", "secret": tokens[0]}}, "email": "fixture@example.invalid"})
                    else:
                        self.document({"error": "invalid token"}, 401)
                    return
                if path == "/api/models":
                    self.document([{"id": "fixture/Browser", "downloads": 40}])
                    return
                if path.startswith("/api/models/fixture/"):
                    name = path.split("/")[4]
                    mode = replies[name]
                    content = bodies.get(name, CONTENT)
                    assert parse_qs(target.query)["blobs"] == ["true"]
                    if before_metadata:
                        before_metadata(name)
                    self.document({"id": "fixture/" + name, "sha": "b" * 40 if mode == "wrong-revision" else REVISION,
                                   "gated": mode == "gated", "siblings": [
                                       {"rfilename": FILENAME, "lfs": {"size": len(content), "sha256": sha256(content).hexdigest()}}
                                   ]})
                    return
                if path.startswith("/fixture/"):
                    name = path.split("/")[2]
                    assert path == f"/fixture/{name}/resolve/{REVISION}/{FILENAME}"
                    if replies[name] == "gated" and not authorized:
                        self.head(403, 0)
                        return
                    location = "/objects/" + name + "?Signed=raw%2Bvalue"
                    if replies[name] == "foreign":
                        location = f"https://127.0.0.1:{self.server.server_port}/unexpected"
                    self.head(302, 0, Location=location)
                    return
                if path.startswith("/objects/"):
                    name = path.removeprefix("/objects/")
                    assert target.query == "Signed=raw%2Bvalue"
                    mode = replies[name]
                    content = bodies.get(name, CONTENT)
                    expected_range = self.headers.get("Range")
                    begin = int(expected_range.removeprefix("bytes=").removesuffix("-")) if expected_range else 0
                    if mode == "ignore":
                        begin = 0
                    if mode == "range-unavailable" and begin:
                        self.head(416, 0, Content_Range=f"bytes */{len(content)}")
                        return
                    if begin:
                        physical = begin if mode != "wrong-range" else begin + 1
                        self.head(206, len(content) - physical,
                                  Content_Range=f"bytes {physical}-{len(content) - 1}/{len(content)}")
                        self.wfile.write(content[physical:])
                        return
                    self.head(200, len(content), Content_Type="application/octet-stream")
                    if mode in ("wait", "drop"):
                        self.wfile.write(content[:PREFIX])
                        self.wfile.flush()
                        if mode == "wait":
                            started.set()
                            assert release.wait(15)
                        self.close_connection = True
                        self.connection.shutdown(socket.SHUT_WR)
                    else:
                        self.wfile.write(content if mode != "corrupt" else b"x" + content[1:])
                    return
                self.document({"error": "unexpected request"}, 404)
            except (BrokenPipeError, ConnectionResetError, OSError):
                pass

    with tls_server(trust, Origin) as (port, names):
        try:
            yield port, names, requests, replies, started, release
        finally:
            release.set()


def choose(port, name):
    items = bridge(port, "hub:download", {"repoId": "fixture/" + name, "revision": REVISION, "variantKey": FILENAME,
                                           "files": [{"path": "../../untrusted.gguf", "sha256": PRIVATE}]})
    return next(item["id"] for item in items if item["repoId"] == "fixture/" + name)


def find(port, identity, condition, timeout=12):
    deadline = time.monotonic() + timeout
    result = None
    while time.monotonic() < deadline:
        result = next((item for item in bridge(port, "hub:downloads") if item["id"] == identity), None)
        if result and condition(result):
            return result
        time.sleep(0.04)
    raise AssertionError((identity, result))


def state(port, identity, wanted):
    return find(port, identity, lambda item: item["state"] == wanted)


def paths(profile, identity):
    root = profile / "model-downloads"
    final = root / identity / FILENAME
    return final, final.with_name(final.name + ".incomplete"), root / f"{identity}.json"


def assert_installed(profile, identity, record, expected=CONTENT):
    target, partial, marker = paths(profile, identity)
    assert record["path"] == str(target) and record["bytesDone"] == len(expected)
    assert record["files"][0]["done"] and target.read_bytes() == expected and not partial.exists()
    assert target.stat().st_mode & 0o777 == marker.stat().st_mode & 0o777 == 0o600
    assert target.parent.stat().st_mode & 0o777 == 0o700


def run(package, workspace, chrome):
    profile = workspace / "profile"
    trust = workspace / "trust"
    trust.mkdir(mode=0o700)
    with download_origin(trust) as (fixture_port, names, requests, replies, started, release):
        env = private_env(workspace / "runtime") | {"ANTIMATTER_TEST_CATALOG_PORT": str(fixture_port),
            "ANTIMATTER_CA_FILE": str(trust / "root.pem"), "ANTIMATTER_STATE_DIR": str(profile), "HF_TOKEN": PRIVATE}
        with packaged_server(package, workspace, env) as port:
            bridge_error(port, "hub:download", "requires Hugging Face account", {"repoId": "fixture/Gated", "revision": REVISION, "variantKey": FILENAME})
            bridge_error(port, "hub:download", "requested model commit", {"repoId": "fixture/WrongRevision", "revision": REVISION, "variantKey": FILENAME})
            paused = choose(port, "Paused")
            assert started.wait(5)
            find(port, paused, lambda item: item["bytesDone"] == PREFIX)
            bridge(port, "hub:pause", paused)
            assert state(port, paused, "paused")["bytesDone"] == PREFIX
            target, partial, marker = paths(profile, paused)
            assert partial.read_bytes() == CONTENT[:PREFIX] and not target.exists()
            release.set()
        with packaged_server(package, workspace, env) as port:
            assert state(port, paused, "paused")["bytesDone"] == PREFIX
            replies["Paused"] = "complete"
            bridge(port, "hub:resume", paused)
            assert_installed(profile, paused, state(port, paused, "ready"))
            assert [entry[2].get("Range") for entry in requests if entry[0] == "/objects/Paused"] == [None, f"bytes={PREFIX}-"]

            dropped = choose(port, "Dropped")
            failed = state(port, dropped, "failed")
            prefix = failed["bytesDone"]
            assert 0 < prefix <= PREFIX and paths(profile, dropped)[1].stat().st_size == prefix
            replies["Dropped"] = "complete"
            bridge(port, "hub:resume", dropped)
            assert_installed(profile, dropped, state(port, dropped, "ready"))

            for name, replacement in (("BadRange", "wrong-range"), ("IgnoredRange", "ignore"),
                                      ("UnavailableRange", "range-unavailable")):
                identity = choose(port, name)
                state(port, identity, "failed")
                target2, partial2, _ = paths(profile, identity)
                retained = partial2.read_bytes()
                replies[name] = replacement
                bridge(port, "hub:resume", identity)
                if replacement == "wrong-range":
                    assert "byte range" in state(port, identity, "failed")["error"]
                    assert not target2.exists() and partial2.read_bytes() == retained
                    bridge(port, "hub:cancel", identity)
                    assert not partial2.exists()
                else:
                    assert_installed(profile, identity, state(port, identity, "ready"))
                    if replacement == "ignore":
                        removed_target, _, removed_marker = paths(profile, identity)
                    else:
                        reported = [item[2].get("Range") for item in requests if item[0] == "/objects/UnavailableRange"]
                        assert len(reported) == 3 and reported[0] is None and reported[1].startswith("bytes=") and reported[2] is None

            corrupt = choose(port, "WrongDigest")
            assert "checksum" in state(port, corrupt, "failed")["error"]
            assert not any(path.exists() for path in paths(profile, corrupt)[:2])
            foreign = choose(port, "Foreign")
            assert "redirect" in state(port, foreign, "failed")["error"]
            assert not any(entry[0] == "/unexpected" for entry in requests)
            facts_id = choose(port, "Facts")
            verified = find(port, facts_id, lambda item: item["architecture"] == "qwen3")
            assert verified["state"] == "ready" and verified["modelName"] == "Verified local fixture"
            assert verified["contextLength"] == 32768 and verified["fileType"] == 15
            assert_installed(profile, facts_id, verified, METADATA_CONTENT)
            assert state(port, dropped, "ready")["architecture"] is None
            if chrome:
                bridge(port, "setup:complete")
                create_threads(port, "model-download-browser-fixture")
                verify_browser(port, chrome, workspace / "chrome", ("download",))
        count = len(requests)
        # Simulate interruption after final publication but before the job checkpoint.
        details = json.loads(marker.read_bytes())
        details.update(state="downloading", doneFiles=0, currentBytes=0)
        marker.write_text(json.dumps(details))
        facts_path, _, _ = paths(profile, facts_id)
        facts_path.write_bytes(METADATA_CONTENT[:-1] + b"x")
        removing = json.loads(removed_marker.read_bytes())
        removing.update(state="failed", removal="delete")
        removed_marker.write_text(json.dumps(removing))
        with packaged_server(package, workspace, env) as port:
            assert_installed(profile, paused, state(port, paused, "ready"))
            assert not removed_target.exists() and not removed_marker.exists()
            cleared = find(port, facts_id, lambda item: item["modelName"] is None)
            assert cleared["architecture"] is None and cleared["state"] == "ready"
        assert len(requests) == count
        target.write_bytes(b"x" + CONTENT[1:])
        marker.write_text(json.dumps(details))
        with packaged_server(package, workspace, env) as port:
            assert "checksum" in state(port, paused, "failed")["error"]
            assert len(requests) == count and target.read_bytes() != CONTENT
            bridge(port, "hub:cancel", paused)
            assert not target.exists() and not marker.exists()
            bridge(port, "hub:remove", dropped, False)
            assert paths(profile, dropped)[0].read_bytes() == CONTENT and not paths(profile, dropped)[2].exists()
        assert names and all(name == "localhost" for name in names)
        assert all("Authorization" not in fields and "Cookie" not in fields and fields["Accept-Encoding"] == "identity" for _, _, fields in requests)


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--package", type=Path, required=True)
    parser.add_argument("--browser", type=Path)
    args = parser.parse_args()
    with tempfile.TemporaryDirectory(prefix="antimatter-hub-download-") as directory:
        run(args.package.resolve(strict=True), Path(directory), args.browser)
    print("Pinned TLS transfer, pause/restart, valid and invalid byte ranges, checksum, and interrupted publication passed.")
