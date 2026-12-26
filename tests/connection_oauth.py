#!/usr/bin/env python3
"""Exercise the NIL OAuth adapter with a private callback and a synthetic loopback provider."""

from argparse import ArgumentParser
from base64 import urlsafe_b64encode
from concurrent.futures import ThreadPoolExecutor
from contextlib import contextmanager
from hashlib import sha256
from http.client import HTTPConnection
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from tempfile import TemporaryDirectory
from threading import Thread
from time import monotonic, sleep
from urllib.parse import parse_qs, urlencode, urlsplit
import json
import shutil
import socket
import subprocess

ROOT = Path(__file__).resolve().parents[1]


def until(check, description, process):
    deadline = monotonic() + 8
    while monotonic() < deadline:
        assert process.poll() is None, (description, process.returncode)
        if found := check():
            return found
        sleep(0.025)
    raise AssertionError(description)


def private_port():
    with socket.socket() as listener:
        listener.bind(("127.0.0.1", 0))
        return listener.getsockname()[1]


@contextmanager
def provider():
    requests = []
    authorizations = {
        "local+auth&code": {"access_token": "access-gmail", "refresh_token": "old-gmail", "expires_in": "120"},
        "slack-fixture": {"ok": True, "access_token": "access-slack"},
        "yahoo-fixture": {"access_token": "access-yahoo"},
    }
    refreshes = {
        "reuse-slot": {"access_token": "access-refresh"},
        "rotate-slot": {"access_token": "access-refresh", "refresh_token": "next-slot", "expires_in": 3600},
        "invalid-slot": {"access_token": "access-refresh", "refresh_token": "invalid token"},
        "bad-expiry": {"access_token": "access-refresh", "expires_in": 315360001},
    }

    class Provider(BaseHTTPRequestHandler):
        def log_message(self, *_):
            pass

        def do_POST(self):
            assert self.headers["Content-Type"] == "application/x-www-form-urlencoded"
            raw = self.rfile.read(int(self.headers["Content-Length"])).decode()
            fields = {key: values[0] for key, values in parse_qs(raw, strict_parsing=True).items()}
            requests.append((self.headers["X-Fixture-Provider"], self.path, fields, raw))
            body = json.dumps(authorizations[fields["code"]] if fields["grant_type"] == "authorization_code"
                              else refreshes[fields["refresh_token"]]).encode()
            self.send_response(200)
            self.send_header("Content-Type", "application/json")
            self.send_header("Content-Length", str(len(body)))
            self.end_headers()
            self.wfile.write(body)

    with ThreadingHTTPServer(("127.0.0.1", 0), Provider) as server:
        worker = Thread(target=server.serve_forever, daemon=True)
        worker.start()
        try:
            yield server.server_port, requests
        finally:
            server.shutdown()
            worker.join()


def prepare_backend(work):
    backend = work / "backend"
    shutil.copytree(ROOT / "backend", backend)
    transport = backend / "antimatter/connection_transport.matrix"
    source = transport.read_text()
    imports = "read nil.std.text\n"
    destination = 'value endpoint is build Provider-target with scheme being "https", secure being yes, host being host, port being 443,'
    dispatch = 'value headers is add-field with fields, "Accept", "application/json"'
    assert source.count(imports) == source.count(destination) == source.count(dispatch) == 1
    source = source.replace(imports, imports + "read nil.std.system\n")
    source = source.replace(destination, '''value fixture-port is (Convert.try-to-i64 with ((nil.std.system::get-environment-variable
        with "OAUTH_FIXTURE_PROVIDER_PORT").unwrap with nothing)).unwrap with nothing
    value endpoint is build Provider-target with scheme being "http", secure being no, host being "127.0.0.1", port being fixture-port,''')
    transport.write_text(source.replace(dispatch,
        'value headers is add-field with (add-field with fields, "X-Fixture-Provider", host), "Accept", "application/json"'))
    return backend


def callback(port, target, *, host=None, duplicate=False, method="GET"):
    connection = HTTPConnection("127.0.0.1", port, timeout=8)
    try:
        connection.putrequest(method, target, skip_host=True)
        connection.putheader("Host", host or f"127.0.0.1:{port}")
        if duplicate:
            connection.putheader("Host", f"127.0.0.1:{port}")
        connection.endheaders()
        response = connection.getresponse()
        return response.status, dict(response.getheaders()), response.read().decode()
    finally:
        connection.close()


def exercise(interpreter, artifact, room, *, persisted):
    callback_port = private_port()
    with provider() as (provider_port, received):
        env = {"PATH": "/usr/bin:/bin", "OAUTH_FIXTURE_ROOM": str(room), "OAUTH_FIXTURE_CALLBACK": str(callback_port),
               "OAUTH_FIXTURE_PROVIDER_PORT": str(provider_port), "OAUTH_FIXTURE_PERSISTED": "yes" if persisted else "no"}
        with subprocess.Popen([interpreter, "--no-ai", "--memory-mode=safe", artifact],
                              env=env, cwd=room, stdout=subprocess.PIPE, stderr=subprocess.STDOUT, text=True) as process:
            try:
                auth_file = room / "authorize-url"
                until(auth_file.is_file, "Gmail did not provide an authorization URL", process)
                url = urlsplit(auth_file.read_text())
                query = {key: values[0] for key, values in parse_qs(url.query).items()}
                scopes = "https://www.googleapis.com/auth/gmail.readonly https://www.googleapis.com/auth/gmail.send"
                assert url.scheme == "https" and url.netloc == "accounts.google.com" and url.path == "/o/oauth2/v2/auth"
                assert query == {
                    "response_type": "code", "client_id": "fixture+id & sending~*", "scope": scopes,
                    "redirect_uri": f"http://127.0.0.1:{callback_port}/callback",
                    "access_type": "offline", "prompt": "consent", "state": query["state"],
                    "code_challenge": query["code_challenge"], "code_challenge_method": "S256",
                }
                state = query["state"]
                assert len(state) == len(query["code_challenge"]) == 43
                target = "/callback?" + urlencode({"code": "local+auth&code", "state": state})
                assert callback(callback_port, target, host=f"localhost:{callback_port}")[0] == 400
                assert callback(callback_port, target, duplicate=True)[0] == 400
                assert callback(callback_port, target, method="POST")[0] == 400
                assert callback(callback_port, target.replace("/callback", "/%63allback"))[0] == 400
                assert callback(callback_port, target + "&code=unwanted")[0] == 400
                assert callback(callback_port, target + f"&st%61te={state}")[0] == 400
                assert callback(callback_port, target.replace(state, "x" * 43))[0] == 400
                assert not received
                with ThreadPoolExecutor() as executor:
                    browser = executor.submit(callback, callback_port, target)
                    until((room / "result-ready").is_file, "Token result did not reach the service", process)
                    assert not browser.done()
                    assert callback(callback_port, target)[0] == 400
                    (room / "commit-finished").touch()
                    status, headers, message = browser.result()
                    expected = (200, "Signed in. Return to Antimatter.") if persisted else (
                        400, "Sign-in failed. Return to Antimatter and try again.")
                    assert (status, message) == expected
                    assert headers["Cache-Control"] == "no-store" and headers["Content-Security-Policy"] == "default-src 'none'"
                output, _ = process.communicate(timeout=20)
                assert process.returncode == 0, output
            except Exception as error:
                if process.poll() is None:
                    process.kill()
                output, _ = process.communicate(timeout=4)
                if output:
                    error.add_note(output)
                raise
            finally:
                if process.poll() is None:
                    process.kill()
                process.wait(timeout=4)
            host, path, gmail, raw = received[0]
            assert (host, path) == ("oauth2.googleapis.com", "/token")
            expected = urlsafe_b64encode(sha256(gmail["code_verifier"].encode()).digest()).decode().rstrip("=")
            assert expected == query["code_challenge"] and len(gmail["code_verifier"]) == 64
            assert gmail["code"] == "local+auth&code" and gmail["redirect_uri"] == query["redirect_uri"]
            assert "client_secret" not in gmail and "client_id=fixture%2Bid+%26+sending%7E*" in raw
            for received_call, (host, path) in zip(received[1:3], (
                ("slack.com", "/api/oauth.v2.access"), ("api.login.yahoo.com", "/oauth2/get_token"),
            ), strict=True):
                actual_host, actual_path, fields, _ = received_call
                assert (actual_host, actual_path) == (host, path)
                assert fields["client_secret"] == "fixture+secret&value" and "code_verifier" not in fields
                assert fields["redirect_uri"] == "https://oauth.example/path"
            assert [call[2]["refresh_token"] for call in received[3:]] == ["reuse-slot", "rotate-slot", "invalid-slot", "bad-expiry"]


if __name__ == "__main__":
    parser = ArgumentParser(description=__doc__)
    for name in ("compiler", "interpreter", "stdlib", "web"):
        parser.add_argument(f"--{name}", required=True, type=lambda value: Path(value).resolve(strict=True))
    options = parser.parse_args()
    with TemporaryDirectory(prefix="antimatter-connection-oauth-") as folder:
        work = Path(folder)
        backend = prepare_backend(work)
        for name in ("text", "binary"):
            room = work / name
            room.mkdir(mode=0o700)
            artifact = room / "connection-oauth.nil"
            flags = ["--emit-binary-nil"] if name == "binary" else []
            subprocess.run([options.compiler, "--quiet", "--no-bundle", *flags, "-I", options.stdlib,
                            "-I", options.web / "src", "-I", backend, "-o", artifact, ROOT / "tests/connection_oauth.matrix"],
                           check=True, cwd=room, timeout=60)
            for persisted, case in ((True, "persisted"), (False, "declined")):
                case_room = room / case
                case_room.mkdir(mode=0o700)
                exercise(options.interpreter, artifact, case_room, persisted=persisted)
    print("Verified OAuth PKCE, callback ownership, durable browser acknowledgement, and token refresh in both NIL formats.")
