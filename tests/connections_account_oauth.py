#!/usr/bin/env python3
"""Verify the packaged OAuth/account lifecycle using a disposable Linux keyring."""

import argparse
from base64 import urlsafe_b64decode
from contextlib import contextmanager
from email import policy
from email.parser import BytesParser
from hashlib import sha256
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
import json
import os
from pathlib import Path
import shutil
import subprocess
import sys
from tempfile import TemporaryDirectory
from threading import Thread
from urllib.parse import parse_qs, urlencode, urlsplit

from connection_oauth import callback, prepare_backend
from connections_account_bridge import OWNER, REPLACEMENT
from desktop_window_actions import reject, until
from elf_package import bridge, packaged_server, private_env, unused_port
from keyring import keyring_daemon, keyring_secret
from movie_media import private_dir, put_private
from yahoo_mail import ADDRESS, PASSWORD, route_fixture, servers


ROOT = Path(__file__).resolve().parents[1]
CLIENT_SECRET = "private+sandbox&client"
SEND_ID = "1c203713-d9d1-4143-afdb-96f7bad2835c"
UNKNOWN_ID = "2c203713-d9d1-4143-afdb-96f7bad2835c"


@contextmanager
def mock_provider():
    calls = []

    class Provider(BaseHTTPRequestHandler):
        def log_message(self, *_):
            pass

        def send_json(self, value):
            payload = json.dumps(value).encode()
            self.send_response(200)
            self.send_header("Content-Type", "application/json")
            self.send_header("Content-Length", str(len(payload)))
            self.end_headers()
            self.wfile.write(payload)

        def do_POST(self):
            body = self.rfile.read(int(self.headers["Content-Length"])).decode()
            if self.path == "/gmail/v1/users/me/messages/send":
                packet = json.loads(body)
                encoded = packet["raw"]
                message = BytesParser(policy=policy.default).parsebytes(urlsafe_b64decode(encoded + "=" * (-len(encoded) % 4)))
                calls.append((self.headers["X-Fixture-Provider"], self.path, packet.get("threadId"), message))
                assert self.headers["Authorization"] == "Bearer local-oauth-rotated"
                if message["Message-ID"] == f"<{UNKNOWN_ID}@antimatter.local>":
                    self.send_error(503)
                else:
                    self.send_json({"id": "synthetic-sent"})
                return
            fields = {key: values[0] for key, values in parse_qs(body, strict_parsing=True).items()}
            calls.append((self.headers["X-Fixture-Provider"], self.path, fields))
            if fields.get("grant_type") == "refresh_token":
                assert fields["refresh_token"] == "local-oauth-renewal"
                self.send_json({"access_token": "local-oauth-rotated", "refresh_token": "local-oauth-next", "expires_in": 3600})
            else:
                assert fields["code"] in ("gmail-fixture", "slack-fixture")
                if fields["code"] == "gmail-fixture":
                    self.send_json({"access_token": "local-google-auth", "refresh_token": "local-oauth-renewal", "expires_in": 1})
                else:
                    assert fields["client_secret"] == CLIENT_SECRET
                    self.send_json({"ok": True, "access_token": "local-slack-auth"})

        def do_GET(self):
            calls.append((self.headers["X-Fixture-Provider"], self.path, self.headers.get("Authorization")))
            if self.path == "/gmail/v1/users/me/messages/original?format=metadata&metadataHeaders=Message-ID&metadataHeaders=References":
                self.send_json({"id": "original", "threadId": "private-thread", "payload": {"headers": [
                    {"name": "MEsSaGe-ID", "value": "<original@example.test>"},
                    {"name": "references", "value": "<earlier@example.test>"},
                ]}})
                return
            self.send_json({"labels": [{"id": "INBOX", "name": "Inbox"}]})

    with ThreadingHTTPServer(("127.0.0.1", 0), Provider) as server:
        worker = Thread(target=server.serve_forever, daemon=True)
        worker.start()
        try:
            yield server.server_port, calls
        finally:
            server.shutdown()
            worker.join()


def application(bundle, root, extras):
    profile = private_dir(root / "profile")
    exchange = private_dir(root / "exchange")
    put_private(exchange / "window-authority", OWNER.encode())
    env = dict(os.environ) | {
        "ANTIMATTER_KEYRING": "auto",
        "ANTIMATTER_STATE_DIR": str(profile),
        "ANTIMATTER_FOLDER_EXCHANGE": str(exchange),
    } | extras
    return packaged_server(bundle, root, env, use_fixture_exchange=True), profile, exchange


def request_registration(port, provider, redirect, **extra):
    return bridge(port, "connections:registration", OWNER, {
        "provider": provider, "clientId": "synthetic+app&id", "redirectUri": redirect, "tenant": "",
    } | extra)


def begin_gmail(port, callback_port):
    assert request_registration(port, "gmail", f"http://127.0.0.1:{callback_port}/callback")["registrations"][-1]["provider"] == "gmail"
    result = bridge(port, "connections:authorize", OWNER, {"provider": "gmail", "label": "Local Gmail", "address": "qa@example.test"})
    assert not result["manual"]
    target = urlsplit(result["url"])
    assert target.netloc == "accounts.google.com"
    return result, parse_qs(target.query)["state"][0]


def exact_controls(bundle, root):
    running, profile, exchange = application(bundle, root, {})
    with running as port:
        assert bridge(port, "connections:get", OWNER)["secureStorage"]
        bridge(port, "connections:enable", OWNER, "email", True)
        idle_port = unused_port()
        attempt, _ = begin_gmail(port, idle_port)
        assert callback(idle_port, "/wrong?code=fixture")[0] == 400
        reject(port, "connections:cancel-authorization", 403, REPLACEMENT, attempt["id"])
        put_private(exchange / "window-authority", REPLACEMENT.encode())
        until(lambda: closed(idle_port), "Replaced window revoked its private OAuth callback")
        assert not bridge(port, "connections:get", REPLACEMENT)["accounts"]
        assert not json.loads((profile / "connection-accounts.json").read_text())["accounts"]


def closed(port):
    try:
        callback(port, "/")
    except ConnectionRefusedError:
        return True
    return False


def credential_key(profile, reference):
    return "connections:" + sha256(str(profile).encode()).hexdigest() + ":" + reference


def verify_sign_in(bundle, root):
    with mock_provider() as (provider_port, calls):
        running, profile, exchange = application(bundle, root, {"OAUTH_FIXTURE_PROVIDER_PORT": str(provider_port)})
        stored_path = profile / "connection-accounts.json"
        with running as port:
            assert bridge(port, "connections:get", OWNER)["secureStorage"]
            bridge(port, "connections:enable", OWNER, "comms", True)
            bridge(port, "connections:enable", OWNER, "email", True)
            redirect = "https://signin.example.test/callback"
            registered = request_registration(port, "slack", redirect, clientSecret=CLIENT_SECRET)
            assert registered["registrations"][0]["hasSecret"] and CLIENT_SECRET not in json.dumps(registered)
            row = json.loads(stored_path.read_text())["registrations"][0]
            assert keyring_secret(credential_key(profile, row["secretRef"])) == CLIENT_SECRET

            attempt = bridge(port, "connections:authorize", OWNER, {"provider": "slack", "label": "Fixture Slack"})
            assert attempt["manual"] and urlsplit(attempt["url"]).netloc == "slack.com"
            state = parse_qs(urlsplit(attempt["url"]).query)["state"][0]
            manual = "?" + urlencode({"code": "slack-fixture", "state": state})
            reject(port, "connections:complete", 422, OWNER, attempt["id"], "https://other.example.test/callback" + manual)
            assert not calls
            completed = bridge(port, "connections:complete", OWNER, attempt["id"], redirect + manual)
            assert completed["accounts"][0]["provider"] == "slack"
            reject(port, "connections:complete", 422, OWNER, attempt["id"], redirect + manual)
            reject(port, "connections:registration", 422, OWNER, {
                "provider": "slack", "clientId": "change", "redirectUri": redirect, "tenant": "common",
            })

            callback_port = unused_port()
            _, state = begin_gmail(port, callback_port)
            target = "/callback?" + urlencode({"code": "gmail-fixture", "state": state})
            code, _, page = callback(callback_port, target)
            assert (code, page) == (200, "Signed in. Return to Antimatter.")
            stored = json.loads(stored_path.read_text())
            gmail = next(account for account in stored["accounts"] if account["provider"] == "gmail")
            old_key = credential_key(profile, gmail["secretRef"])
            assert json.loads(keyring_secret(old_key))["accessToken"] == "local-google-auth"
            assert bridge(port, "connections:folders", OWNER, gmail["id"]) == {"items": [{"id": "INBOX", "name": "Inbox"}]}
            assert calls[-1] == ("gmail.googleapis.com", "/gmail/v1/users/me/labels", "Bearer local-oauth-rotated")
            refreshed = next(account for account in json.loads(stored_path.read_text())["accounts"] if account["id"] == gmail["id"])
            new_key = credential_key(profile, refreshed["secretRef"])
            assert old_key != new_key and json.loads(keyring_secret(new_key))["refreshToken"] == "local-oauth-next"
            until(lambda: not keyring_secret(old_key), "The old OAuth credential was retired after commit")
            assert all(mark not in stored_path.read_text() for mark in (CLIENT_SECRET, "local-google-auth", "local-oauth-rotated", "local-slack-auth"))
            length = len(calls)
            draft = {"account": gmail["id"], "destination": "reader@example.test", "subject": "Résumé ☀",
                     "text": "A private 🧪 message.", "replyTo": "original", "requestId": SEND_ID}
            sent = {"requestId": SEND_ID, "state": "sent", "messageId": "synthetic-sent"}
            assert bridge(port, "connections:send", OWNER, draft) == sent
            assert bridge(port, "connections:receipt", OWNER, SEND_ID) == sent
            assert bridge(port, "connections:send", OWNER, draft) == sent
            reject(port, "connections:send", 422, OWNER, draft | {"text": "Conflicting draft."})
            assert len(calls) == length + 2
            host, path, thread, message = calls[-1]
            assert (host, path, thread) == ("gmail.googleapis.com", "/gmail/v1/users/me/messages/send", "private-thread")
            assert message["Subject"] == "Résumé ☀" and message["From"] == "qa@example.test" and message["To"] == "reader@example.test"
            assert message["In-Reply-To"] == "<original@example.test>"
            assert str(message["References"]).split() == ["<earlier@example.test>", "<original@example.test>"], message["References"]
            assert message["Message-ID"] == f"<{SEND_ID}@antimatter.local>"
            assert message.get_content() == "A private 🧪 message."
            uncertain = {"requestId": UNKNOWN_ID, "state": "uncertain"}
            draft = draft | {"requestId": UNKNOWN_ID, "replyTo": ""}
            assert bridge(port, "connections:send", OWNER, draft) == uncertain
            assert bridge(port, "connections:send", OWNER, draft) == uncertain
            assert bridge(port, "connections:receipt", OWNER, UNKNOWN_ID) == uncertain
            assert len(calls) == length + 3 and calls[-1][2] is None
            assert bridge(port, "connections:disconnect", OWNER, gmail["id"])["accounts"][0]["provider"] == "slack"
            until(lambda: not keyring_secret(new_key), "Disconnect removed the rotated keyring entry")
        assert len(calls) == 7


def verify_yahoo(bundle, root):
    certificate, key = root / "fixture.crt", root / "fixture.key"
    subprocess.run(["openssl", "req", "-x509", "-newkey", "rsa:2048", "-nodes", "-days", "1",
                    "-subj", "/CN=Private Yahoo fixture", "-addext", "subjectAltName=IP:127.0.0.1",
                    "-out", certificate, "-keyout", key], check=True, capture_output=True, timeout=15)
    with servers(certificate, key) as (imap, smtp):
        running, profile, _ = application(bundle, root, {"MAIL_FIXTURE_IMAP": str(imap.server_address[1]),
            "MAIL_FIXTURE_SMTP": str(smtp.server_address[1]), "MAIL_FIXTURE_CA": str(certificate)})
        with running as port:
            assert bridge(port, "connections:get", OWNER)["secureStorage"]
            bridge(port, "connections:enable", OWNER, "email", True)
            password = PASSWORD.split(b"\x00")[-1].decode()
            state = bridge(port, "connections:connect", OWNER, {"provider": "yahoo", "label": "Private Yahoo",
                           "address": ADDRESS.decode(), "credential": password})
            account = state["accounts"][0]["id"]
            assert state["accounts"][0]["provider"] == "yahoo" and password not in json.dumps(state)
            folders = bridge(port, "connections:folders", OWNER, account)
            assert [folder["name"] for folder in folders["items"]] == ["INBOX", "Sub", "客戶&📮"]
            page = bridge(port, "connections:messages", OWNER, account, "客戶&📮", "2025")
            assert [item["id"] for item in page["items"]] == ["2025", "1999"] and page["cursor"] == "1025"
            message = bridge(port, "connections:message", OWNER, account, "INBOX", "42")
            assert message["text"] == "Private café\nA9 OK text inside the literal" and message["replyTo"] == "<fixture-42@example.com>"
            forwarded = bridge(port, "connections:message", OWNER, account, "INBOX", "44")
            assert forwarded["text"] == ('From the outer message.\n\nFrom: "Fixture" <from@example.com>\n'
                                         'Subject: Inline forward\nDate: Fri, 22 Mar 2024 16:38:31 GMT\n\nQuoted café')
            attached = bridge(port, "connections:message", OWNER, account, "INBOX", "45")
            assert attached["text"] == "From the outer message."
            draft = {"account": account, "destination": "one@example.com, two@example.com", "subject": "Private reply",
                     "text": "Yahoo fixture text.", "replyTo": message["replyTo"], "requestId": SEND_ID}
            sent = {"requestId": SEND_ID, "state": "sent", "messageId": f"<{SEND_ID}@antimatter.local>"}
            assert bridge(port, "connections:send", OWNER, draft) == sent
            assert bridge(port, "connections:send", OWNER, draft) == sent
            declined = {"requestId": UNKNOWN_ID, "state": "uncertain"}
            draft = draft | {"destination": "one@example.com, reject@example.com", "requestId": UNKNOWN_ID}
            assert bridge(port, "connections:send", OWNER, draft) == declined
            assert bridge(port, "connections:receipt", OWNER, UNKNOWN_ID) == declined
            assert smtp.commands.count(b"DATA") == 1 and len(smtp.messages) == 1
            unicode_id = "4c203713-d9d1-4143-afdb-96f7bad2835c"
            unicode_draft = draft | {"destination": "équipe@xn--jgeva-dua.ee, two@example.com", "requestId": unicode_id}
            smtp.smtp_utf8_offer = b"SMTPUTF8"
            sent = {"requestId": unicode_id, "state": "sent", "messageId": f"<{unicode_id}@antimatter.local>"}
            assert bridge(port, "connections:send", OWNER, unicode_draft) == sent
            assert b"MAIL FROM:<sender@example.com> SMTPUTF8" in smtp.commands
            assert "équipe@xn--jgeva-dua.ee".encode() in smtp.messages[-1]
            smtp.smtp_utf8_offer = b"X-SMTPUTF8"
            first = len(smtp.commands)
            unsupported_id = "5c203713-d9d1-4143-afdb-96f7bad2835c"
            blocked = bridge(port, "connections:send", OWNER, unicode_draft | {"requestId": unsupported_id})
            assert blocked == {"requestId": unsupported_id, "state": "uncertain"}
            assert smtp.commands[first:] == [b"EHLO antimatter.local"] and len(smtp.messages) == 2
            ascii_id = "6c203713-d9d1-4143-afdb-96f7bad2835c"
            smtp.smtp_utf8_offer = b""
            smtp.smtp_first_recipient = b"RCPT TO:<reader@xn--jgeva-dua.ee>"
            first = len(smtp.commands)
            assert bridge(port, "connections:send", OWNER, draft | {
                "destination": "reader@jõgeva.ee, two@example.com", "requestId": ascii_id,
            })["state"] == "sent"
            assert b"MAIL FROM:<sender@example.com>" in smtp.commands[first:]
            assert b"MAIL FROM:<sender@example.com> SMTPUTF8" not in smtp.commands[first:]
            assert smtp.smtp_first_recipient in smtp.commands[first:] and b"reader@xn--jgeva-dua.ee" in smtp.messages[-1]
            smtp.smtp_utf8_offer = b"SMTPUTF8"
            smtp.smtp_first_utf8_recipient = "RCPT TO:<équipe@jõgeva.ee>".encode()
            first = len(smtp.commands)
            assert bridge(port, "connections:send", OWNER, unicode_draft | {
                "destination": "équipe@jõgeva.ee, two@example.com", "requestId": "7c203713-d9d1-4143-afdb-96f7bad2835c",
            })["state"] == "sent"
            assert b"MAIL FROM:<sender@example.com> SMTPUTF8" in smtp.commands[first:]
            assert smtp.smtp_first_utf8_recipient in smtp.commands[first:] and "équipe@jõgeva.ee".encode() in smtp.messages[-1]
            assert not imap.errors and not smtp.errors
            assert password not in (profile / "connection-accounts.json").read_text()


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    for option in ("package", "compiler", "stdlib", "web"):
        parser.add_argument(f"--{option}", required=True, type=lambda value: Path(value).resolve(strict=True))
    parser.add_argument("--isolated", type=Path)
    options = parser.parse_args()
    if options.isolated is None:
        with TemporaryDirectory(prefix="antimatter-connections-oauth-") as work:
            room = Path(work)
            environment = private_env(room)
            subprocess.run(["dbus-run-session", "--", sys.executable, __file__, *sys.argv[1:], "--isolated", work],
                           check=True, env=environment, timeout=100)
        return
    room = options.isolated
    assert Path(os.environ["HOME"]) == room / "home"
    backend = prepare_backend(room)
    route_fixture(backend)
    fixture = room / "fixture-package"
    shutil.copytree(options.package, fixture)
    program = fixture / "share/antimatter/server.nil"
    program.unlink()
    subprocess.run([options.compiler, "--quiet", "--no-bundle", "--emit-binary-nil", "-I", options.stdlib, "-I", options.web / "src",
                    "-I", backend, "-o", program, backend / "main.matrix"], check=True, timeout=60)
    with keyring_daemon():
        exact_controls(options.package, private_dir(room / "exact-controls"))
        verify_sign_in(fixture, private_dir(room / "mock-sign-in"))
        verify_yahoo(fixture, private_dir(room / "mock-yahoo"))
    print("Verified packaged OAuth, credential rotation, Gmail MIME replies, Yahoo TLS accounts, durable delivery receipts, and disconnect.")


if __name__ == "__main__":
    main()
