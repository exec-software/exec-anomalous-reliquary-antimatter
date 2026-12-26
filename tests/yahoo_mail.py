#!/usr/bin/env python3
"""Run Yahoo Mail protocol and MIME fixtures entirely on verified private TLS."""

from argparse import ArgumentParser
from base64 import b64decode
from contextlib import contextmanager
from email import message_from_bytes, policy
from pathlib import Path
from socketserver import StreamRequestHandler, ThreadingTCPServer
from tempfile import TemporaryDirectory
from threading import Thread
from time import sleep
import json
import shutil
import ssl
import subprocess

ROOT = Path(__file__).resolve().parents[1]
ADDRESS = b"sender@example.com"
PASSWORD = b"\x00" + ADDRESS + b"\x00app fixture password"
TOKEN = b"user=" + ADDRESS + b"\x01auth=Bearer private-fixture-token\x01\x01"
CRLF = b"\r\n"


def headers(uid):
    return CRLF.join([b"From: Fixture <from@example.com>", f"Subject: Message {uid}".encode(),
                     b"Date: Fri, 22 Mar 2024 18:38:31 +0200",
                     f"Message-ID: <fixture-{uid}@example.com>".encode(), b"", b""])


MESSAGE = headers(42)[:-2] + CRLF.join([
    b"Content-Type: multipart/mixed; boundary=outer", b"", b"--outer", b"Content-Type: text/plain; charset=UTF-8",
    b"Content-Transfer-Encoding: quoted-printable", b"", b"Private caf=C3=A9", b"A9 OK text inside the literal",
    b"--outer", b"Content-Type: text/plain; name=hidden.txt", b"Content-Disposition: attachment", b"", b"hidden",
    b"--outer--", b"",
])

FORWARDED = headers(44)[:-2] + CRLF.join([
    b"Content-Type: multipart/mixed; boundary=forward", b"",
    b"--forward", b"Content-Type: text/plain", b"", b"From the outer message.",
    b"--forward", b"Content-Type: message/rfc822", b"Content-Disposition: inline",
    b"Content-Transfer-Encoding: 8bit", b"",
    b"From: Fixture <from@example.com>", b"Subject: Inline forward",
    b"Date: Fri, 22 Mar 2024 18:38:31 +0200", b"Content-Type: text/plain; charset=UTF-8",
    b"", "Quoted café".encode(), b"--forward--", b"",
])

ATTACHED = FORWARDED.replace(b"Content-Disposition: inline", b"Content-Disposition: attachment; filename=original.eml")


class PrivateTLSServer(ThreadingTCPServer):
    daemon_threads = True

    def __init__(self, handler, context):
        self.context = context
        self.commands = []
        self.messages = []
        self.errors = []
        self.smtp_utf8_offer = b""
        self.smtp_first_recipient = b"RCPT TO:<one@example.com>"
        self.smtp_first_utf8_recipient = "RCPT TO:<équipe@xn--jgeva-dua.ee>".encode()
        super().__init__(("127.0.0.1", 0), handler)

    def get_request(self):
        connection, peer = super().get_request()
        connection.settimeout(5)
        try:
            return self.context.wrap_socket(connection, server_side=True), peer
        except OSError:
            connection.close()
            raise

    def handle_error(self, request, client_address):
        import sys
        self.errors.append(repr(sys.exception()))


class Imap(StreamRequestHandler):
    def line(self, content):
        self.wfile.write(content + CRLF)

    def fetch(self, uid, label, data):
        self.line(b"* 1 FETCH (" + label + b" {" + str(len(data)).encode() + b"}")
        midpoint = len(data) // 2
        self.wfile.write(data[:midpoint])
        sleep(0.002)
        self.wfile.write(data[midpoint:])
        self.line(f" UID {uid})".encode())

    def handle(self):
        authenticated = False
        self.line(b"* OK private Yahoo fixture")
        while command := self.rfile.readline().rstrip(CRLF):
            self.server.commands.append(command)
            tag, operation = command.split(b" ", 1)
            if operation == b"CAPABILITY":
                self.line(b"* CAPABILITY IMAP4rev1 AUTH=PLAIN AUTH=XOAUTH2")
            elif operation.startswith(b"AUTHENTICATE "):
                self.line(b"+ ")
                offered = b64decode(self.rfile.readline().strip(), validate=True)
                expected = {b"AUTHENTICATE PLAIN": PASSWORD, b"AUTHENTICATE XOAUTH2": TOKEN}
                assert offered == expected[operation]
                authenticated = True
            else:
                assert authenticated
                if operation == b'LIST "" "*"':
                    self.line(b'* LIST (\\HasNoChildren) "/" "INBOX"')
                    self.line(b'* LIST (\\Noselect) "/" "Invisible"')
                    self.line(b'* LIST () "/" {11}')
                    self.line(b"Archive/Sub")
                    self.line(b'* LIST () "/" "&W6JiNg-&-&2D3c7g-"')
                elif operation in (b'EXAMINE "INBOX"', b'EXAMINE "&W6JiNg-&-&2D3c7g-"'):
                    self.line(b"* 26 EXISTS")
                    self.line(b"* OK [UIDNEXT 2051] private fixture")
                elif operation == b"UID SEARCH UID 1051:2050":
                    ids = b" ".join(str(uid).encode() for uid in range(2025, 2051))
                    self.line(b"* SEARCH 5 " + ids)
                elif operation == b"UID SEARCH UID 1026:2025":
                    self.line(b"* SEARCH 1999 2025")
                elif operation.endswith(b"(UID BODY.PEEK[HEADER.FIELDS (FROM SUBJECT DATE MESSAGE-ID)])"):
                    identifiers = [int(uid) for uid in operation.split()[2].split(b",")]
                    for uid in reversed(identifiers):
                        self.fetch(uid, b"BODY[HEADER.FIELDS (FROM SUBJECT DATE MESSAGE-ID)]", headers(uid))
                elif operation == b"UID FETCH 42 (UID RFC822.SIZE)":
                    self.line(f"* 1 FETCH (RFC822.SIZE {len(MESSAGE)} UID 42)".encode())
                elif operation == b"UID FETCH 43 (UID RFC822.SIZE)":
                    self.line(b"* 1 FETCH (UID 43 RFC822.SIZE 1048577)")
                elif operation == b"UID FETCH 42 (UID BODY.PEEK[])":
                    self.fetch(42, b"BODY[]", MESSAGE)
                elif operation in (b"UID FETCH 44 (UID RFC822.SIZE)", b"UID FETCH 45 (UID RFC822.SIZE)"):
                    uid = int(operation.split()[2])
                    fixture = FORWARDED if uid == 44 else ATTACHED
                    self.line(f"* 1 FETCH (RFC822.SIZE {len(fixture)} UID {uid})".encode())
                elif operation in (b"UID FETCH 44 (UID BODY.PEEK[])", b"UID FETCH 45 (UID BODY.PEEK[])"):
                    uid = int(operation.split()[2])
                    self.fetch(uid, b"BODY[]", FORWARDED if uid == 44 else ATTACHED)
                else:
                    raise AssertionError(operation)
            self.line(tag + b" OK fixture")


class Smtp(StreamRequestHandler):
    def line(self, content):
        self.wfile.write(content + CRLF)

    def handle(self):
        authenticated = False
        rejected = False
        recipients = []
        international = False
        self.line(b"220 private Yahoo SMTP fixture")
        while command := self.rfile.readline().rstrip(CRLF):
            label = command.split(b" ", 2)
            self.server.commands.append(command if label[0] != b"AUTH" else b" ".join(label[:2]))
            if command == b"EHLO antimatter.local":
                self.line(b"250-private fixture")
                self.line(b"250-AUTH PLAIN LOGIN XOAUTH2")
                if self.server.smtp_utf8_offer:
                    self.line(b"250-" + self.server.smtp_utf8_offer)
                self.line(b"250 SIZE 1048576")
            elif label[0] == b"AUTH":
                assert b64decode(label[2], validate=True) == {b"PLAIN": PASSWORD, b"XOAUTH2": TOKEN}[label[1]]
                authenticated = True
                self.line(b"235 authenticated")
            else:
                assert authenticated
                if command in (b"MAIL FROM:<sender@example.com>", b"MAIL FROM:<sender@example.com> SMTPUTF8"):
                    international = command.endswith(b" SMTPUTF8")
                    assert not international or self.server.smtp_utf8_offer == b"SMTPUTF8"
                    self.line(b"250 sender accepted")
                elif command.startswith(b"RCPT TO:<"):
                    if command == b"RCPT TO:<reject@example.com>":
                        rejected = True
                        self.line(b"550 recipient rejected")
                    else:
                        recipients.append(command)
                        self.line(b"250 recipient accepted")
                elif command == b"DATA":
                    first = self.server.smtp_first_utf8_recipient if international else self.server.smtp_first_recipient
                    assert not rejected and recipients == [first, b"RCPT TO:<two@example.com>"]
                    self.line(b"354 send body")
                    encoded = bytearray()
                    while (line := self.rfile.readline()) != b".\r\n":
                        assert line and len(encoded) < 200000
                        encoded.extend(line)
                    self.server.messages.append(bytes(encoded))
                    self.line(b"250 accepted")
                    return
                else:
                    raise AssertionError(command)


@contextmanager
def servers(certificate, key):
    context = ssl.SSLContext(ssl.PROTOCOL_TLS_SERVER)
    context.minimum_version = ssl.TLSVersion.TLSv1_2
    context.load_cert_chain(certificate, key)
    with PrivateTLSServer(Imap, context) as imap, PrivateTLSServer(Smtp, context) as smtp:
        workers = [Thread(target=server.serve_forever, daemon=True) for server in (imap, smtp)]
        for worker in workers:
            worker.start()
        try:
            yield imap, smtp
        finally:
            imap.shutdown()
            smtp.shutdown()
            for worker in workers:
                worker.join()


def route_fixture(backend):
    module = backend / "antimatter/connection_yahoo_mail.matrix"
    code = module.read_text()
    marker = '    value opened is start-verified-stream with host, port, "", 15000'
    assert code.count(marker) == 1
    code = code.replace("read nil.std.text\n", "read nil.std.text\nread nil.std.system\n")
    code = code.replace(marker, '''    value port-name is when smtp give "MAIL_FIXTURE_SMTP" otherwise give "MAIL_FIXTURE_IMAP" end when
    value fixture-port is (Convert.try-to-i64 with ((nil.std.system::get-environment-variable with port-name).unwrap with nothing)).unwrap with nothing
    value fixture-ca is (nil.std.system::get-environment-variable with "MAIL_FIXTURE_CA").unwrap with nothing
    value opened is start-verified-stream with "127.0.0.1", fixture-port, fixture-ca, 15000''')
    module.write_text(code)


def fixture_backend(work):
    backend = work / "backend"
    shutil.copytree(ROOT / "backend", backend)
    route_fixture(backend)
    return backend


def exercise(interpreter, artifact, certificate, imap, smtp):
    before_imap = len(imap.commands)
    before_smtp = len(smtp.commands)
    before_messages = len(smtp.messages)
    env = {"PATH": "/usr/bin:/bin", "MAIL_FIXTURE_IMAP": str(imap.server_address[1]),
           "MAIL_FIXTURE_SMTP": str(smtp.server_address[1]), "MAIL_FIXTURE_CA": ""}
    program = [interpreter, "--no-ai", "--memory-mode=safe", artifact]
    untrusted = subprocess.run(program, env=env, capture_output=True, timeout=15, text=True)
    assert untrusted.returncode == 0 and not untrusted.stdout and len(imap.commands) == before_imap, untrusted.stderr
    env["MAIL_FIXTURE_CA"] = str(certificate)
    trusted = subprocess.run(program, env=env, capture_output=True, timeout=30, text=True)
    assert trusted.returncode == 0, (trusted.stdout, trusted.stderr, imap.errors, smtp.errors)
    assert not imap.errors and not smtp.errors, (imap.errors, smtp.errors)
    folders, first, following, message, sent = [json.loads(line) for line in trusted.stdout.splitlines()]
    assert folders == {"items": [{"id": "INBOX", "name": "INBOX"}, {"id": "Archive/Sub", "name": "Sub"},
                                 {"id": "客戶&📮", "name": "客戶&📮"}]}
    assert [item["id"] for item in first["items"]] == [str(uid) for uid in range(2050, 2025, -1)]
    assert first["cursor"] == "2025"
    assert [item["id"] for item in following["items"]] == ["2025", "1999"] and following["cursor"] == "1025"
    assert message == {"id": "42", "from": "from@example.com", "subject": "Message 42",
                       "text": "Private café\nA9 OK text inside the literal", "date": "2024-03-22T16:38:31.000Z",
                       "replyTo": "<fixture-42@example.com>"}
    assert sent == {"id": "<3c203713-d9d1-4143-afdb-96f7bad2835c@antimatter.local>"}
    commands = imap.commands[before_imap:]
    assert any(c.endswith(b'EXAMINE "&W6JiNg-&-&2D3c7g-"') for c in commands)
    assert any(c.endswith(b"UID FETCH 43 (UID RFC822.SIZE)") for c in commands)
    assert not any(c.startswith((b"UID STORE", b"SELECT", b"EXPUNGE")) or b"UID FETCH 43 (UID BODY" in c for c in commands)
    assert smtp.commands[before_smtp:].count(b"DATA") == 1
    mail, = smtp.messages[before_messages:]
    parsed = message_from_bytes(mail, policy=policy.default)
    assert parsed["Subject"] == "Réponse" and parsed["Message-ID"] == sent["id"]
    assert parsed["In-Reply-To"] == "<fixture-42@example.com>"
    assert parsed.get_content() == "Reply to the fixture.\r\n.A literal dot starts this line."


if __name__ == "__main__":
    parser = ArgumentParser(description=__doc__)
    for name in ("compiler", "interpreter", "stdlib", "web"):
        parser.add_argument(f"--{name}", required=True, type=lambda value: Path(value).resolve(strict=True))
    options = parser.parse_args()
    with TemporaryDirectory(prefix="antimatter-yahoo-mail-") as folder:
        room = Path(folder)
        certificate, key = room / "fixture.crt", room / "fixture.key"
        subprocess.run(["openssl", "req", "-x509", "-newkey", "rsa:2048", "-nodes", "-days", "1",
                        "-subj", "/CN=Private Yahoo fixture", "-addext", "subjectAltName=IP:127.0.0.1",
                        "-out", certificate, "-keyout", key], check=True, capture_output=True, timeout=15)
        backend = fixture_backend(room)
        with servers(certificate, key) as (imap, smtp):
            for name in ("text", "binary"):
                artifact = room / f"{name}.nil"
                flags = ["--emit-binary-nil"] if name == "binary" else []
                subprocess.run([options.compiler, "--quiet", "--no-bundle", *flags, "-I", options.stdlib,
                                "-I", options.web / "src", "-I", backend, "-o", artifact, ROOT / "tests/yahoo_mail.matrix"],
                               check=True, cwd=room, timeout=60)
                exercise(options.interpreter, artifact, certificate, imap, smtp)
    print("Verified private Yahoo IMAP paging, MIME reads, and SMTP send acknowledgement in both NIL formats.")
