#!/usr/bin/env python3
"""Test an explicitly requested Impulse beat with disposable profiles and a loopback model."""

from argparse import ArgumentParser
from contextlib import contextmanager, suppress
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from socket import MSG_PEEK
from tempfile import TemporaryDirectory
from threading import Event, Thread
import json
import os
import select
import shutil
import stat
import subprocess
import time

from agent_tasks import add_provider, application
from desktop_window_actions import until
from elf_package import bridge
from impulse_preferences import DEFAULTS, INACTIVE
from movie_media import private_dir, put_private
from movie_workbench import OWNER

ROOT = Path(__file__).resolve().parents[1]
MODEL = "impulse-fixture-model"
SOURCE = "impulse-fixture-source"
OTHER_OWNER = "f" * 48


@contextmanager
def gate_model():
    requests = []
    responses = []

    class Model(BaseHTTPRequestHandler):
        def log_message(self, *_):
            pass

        def do_POST(self):
            payload = json.loads(self.rfile.read(int(self.headers["Content-Length"])))
            index = len(requests)
            requests.append((self.path, self.headers.get("Authorization"), payload))
            if index >= len(responses):
                self.send_error(500)
                return
            released, body, closed = responses[index]
            if closed is not None:
                deadline = time.monotonic() + 42
                while not released.wait(0.04):
                    readable, _, _ = select.select([self.connection], [], [], 0)
                    try:
                        if readable and not self.connection.recv(1, MSG_PEEK):
                            closed.set()
                            return
                    except ConnectionResetError:
                        closed.set()
                        return
                    if time.monotonic() >= deadline:
                        return
            elif not released.wait(25):
                return
            payload = json.dumps(body).encode()
            with suppress(BrokenPipeError, ConnectionResetError):
                self.send_response(200)
                self.send_header("Content-Type", "application/json")
                self.send_header("Content-Length", str(len(payload)))
                self.end_headers()
                self.wfile.write(payload)

    with ThreadingHTTPServer(("127.0.0.1", 0), Model) as server:
        thread = Thread(target=server.serve_forever, daemon=True)
        thread.start()

        def reply(action="speak", *, finish="stop", unsolicited=False, message="Fixture only", closed=None):
            released = Event()
            value = {"action": action, "reason": "Synthetic judgment", "message": message,
                     "consumed": ["vitals.gpu.hot"], "concerns": [{"text": "Observe Synthetic GPU", "weight": 0.7}]}
            body = {"choices": [{"finish_reason": finish, "message": {"content": json.dumps(value)}}],
                    "usage": {"prompt_tokens": 8, "completion_tokens": 4}}
            if unsolicited:
                body["choices"][0]["message"]["tool_calls"] = [{"id": "fixture", "type": "function"}]
            responses.append((released, body, closed))
            return released

        try:
            yield f"http://127.0.0.1:{server.server_port}/v1", requests, reply
        finally:
            for release, _, _ in responses:
                release.set()
            server.shutdown()
            thread.join(timeout=5)


def fixture_package(package, directory, compiler, stdlib, web, *, transform=None, precommit_revocation=False):
    """Compile the packaged server with a seeded Vitals cache and optional owner rotation."""
    target = directory / "seeded"
    shutil.copytree(package, target)
    application_source = ROOT / "backend/main.matrix"
    marker = "        evaluate advance-vitals with services.vitals\n"
    source = application_source.read_text()
    assert source.count(marker) == 1
    original = source.replace(marker, marker + '''        value fixture-vitals as text is begin text
            {"at":1700000000000,"temperatures":[{"source":"gpu","label":"Synthetic GPU","celsius":94,"critical":100}],"memory":{"used":0,"total":1},"mounts":[]}
        end text
        set services.vitals.snapshot to fixture-vitals
        set services.vitals.sampled to nil.std.datetime::monotonic-milliseconds with nothing
''')
    fixture = directory / "main.matrix"
    fixture.write_text(transform(original) if transform else original)
    backend = ROOT / "backend"
    if precommit_revocation:
        backend = Path(shutil.copytree(backend, directory / "backend"))
        publisher = backend / "antimatter/impulse_manual_store.matrix"
        source = publisher.read_text()
        imports = "read window-authorized from antimatter.window_exchange\n"
        checkpoint = "    value folder is lease.folder\n"
        assert source.count(imports) == source.count(checkpoint) == 1
        source = source.replace(imports, imports + "read read-state, store-state from antimatter.state\n")
        publisher.write_text(source.replace(checkpoint, checkpoint + '''    value fixture-owner is (read-state with window-exchange, "fixture-impulse-owner", "").unwrap-or with ""
    when fixture-owner does not equal "" then
        evaluate store-state with window-exchange, "window-authority", fixture-owner
    end when
'''))
    subprocess.run([compiler, "--quiet", "--emit-binary-nil", "--no-bundle", "-I", stdlib,
                    "-I", web / "src", "-I", backend, "-o", target / "share/antimatter/server.nil", fixture],
                   check=True, timeout=60)
    return target


def chosen(port, url, *, budget=1):
    add_provider(port, SOURCE, MODEL, url)
    configured = DEFAULTS | {"enabled": True, "gateProvider": SOURCE, "gateModel": MODEL,
                             "budget": DEFAULTS["budget"] | {"deliberationsPerHour": budget}, "mayAct": True, "maySpeak": True}
    assert bridge(port, "impulse:set-settings", OWNER, configured) == configured
    return configured


def journal(profile):
    file = profile / "impulse.json"
    assert stat.S_IMODE(file.stat().st_mode) == 0o600
    document = json.loads(file.read_bytes())
    assert document["version"] == 1
    return document["journal"]


def begin(port, seen, count):
    result = bridge(port, "impulse:run-beat", OWNER)
    assert result["phase"] == "pending", result
    until(lambda: len(seen) == count, "local one-shot model request")
    return result["id"]


def finished(port, receipt):
    def final():
        result = bridge(port, "impulse:poll-beat", OWNER, receipt)
        return result if result["phase"] != "pending" else None

    return until(final, "finished one-shot beat")


def verify(stock, seeded, root):
    with gate_model() as (url, requests, reply):
        profile = private_dir(root / "profile")
        with application(stock, root / "stock", profile) as (port, _):
            bridge(port, "impulse:run-beat", status=403)
            bridge(port, "impulse:run-beat", OTHER_OWNER, status=403)
            bridge(port, "impulse:run-beat", OWNER, "spurious", status=403)
            bridge(port, "impulse:run-beat", OWNER, status=422)
            configured = chosen(port, url)
            bridge(port, "impulse:run-beat", OWNER, status=422)
            assert not requests and not (profile / "impulse.json").exists()

        once = reply()
        with application(seeded, root / "first", profile) as (port, _):
            receipt = begin(port, requests, 1)
            route, authorization, payload = requests[0]
            assert route == "/v1/chat/completions" and authorization is None
            assert payload.keys() == {"model", "messages", "temperature", "stream", "max_tokens"}
            assert payload["model"] == MODEL and payload["stream"] is False and payload["max_tokens"] == 1024
            system, user = payload["messages"]
            assert system["role"] == "system" and "Doing nothing is the normal, correct answer" in system["content"]
            assert user["role"] == "user" and "Permitted actions: sleep, note" in user["content"]
            assert "[vitals.gpu.hot] Synthetic GPU is at 94°C. (celsius=94, critical=100) — weight 0.82" in user["content"], user["content"]
            charged, = journal(profile)
            assert charged["id"] == receipt and charged["deliberated"] is True and charged["action"] == "sleep"
            assert charged["reason"] == "Deliberation interrupted before a decision was saved."
            bridge(port, "impulse:poll-beat", OTHER_OWNER, receipt, status=403)
            bridge(port, "impulse:run-beat", OWNER, status=409)
            assert bridge(port, "impulse:state") == INACTIVE
            once.set()
            result = finished(port, receipt)
            assert result["decisionId"] == receipt and result["phase"] == "recorded", result
            recorded, = journal(profile)
            assert recorded["id"] == receipt and recorded["action"] == "note" and recorded["intended"] == "speak" and recorded["tokens"] == 12
            assert "Synthetic judgment" in recorded["reason"]
            assert bridge(port, "impulse:journal", OWNER, 1)[0]["id"] == receipt
            assert bridge(port, "impulse:tick", status=501) is None

        with application(seeded, root / "restarted", profile) as (port, _):
            assert bridge(port, "impulse:settings", OWNER) == configured
            assert bridge(port, "impulse:journal", OWNER, 1)[0]["id"] == receipt
            exhausted = bridge(port, "impulse:run-beat", OWNER)
            assert exhausted["phase"] == "quiet" and "Hourly budget spent (1/1)" in exhausted["reason"]
            assert len(requests) == 1 and len(journal(profile)) == 1

        crash_profile = private_dir(root / "crash-profile")
        stopped = reply("act")
        with application(seeded, root / "crash", crash_profile) as (port, app):
            chosen(port, url)
            lost = begin(port, requests, 2)
            assert journal(crash_profile)[0]["id"] == lost
            app.kill()
            assert app.wait(timeout=5) != 0
        stopped.set()
        with application(seeded, root / "crash-restart", crash_profile) as (port, _):
            result = bridge(port, "impulse:run-beat", OWNER)
            assert result["phase"] == "quiet" and "Hourly budget spent" in result["reason"]
            assert len(requests) == 2 and journal(crash_profile)[0]["reason"] == charged["reason"]

        protected_profile = private_dir(root / "protected-profile")
        blocked = reply()
        with application(seeded, root / "replacement", protected_profile) as (port, _):
            chosen(port, url)
            replaced = begin(port, requests, 3)
            original = b'{"version":1,"journal":[{"id":"replace","at":1711111111111,"action":"note","reason":"Another editor"}]}'
            provisional = protected_profile / "external.json"
            put_private(provisional, original)
            provisional.replace(protected_profile / "impulse.json")
            blocked.set()
            result = finished(port, replaced)
            assert result["phase"] == "failed" and result["decisionId"] is None, result
            assert (protected_profile / "impulse.json").read_bytes() == original

        ownership_profile = private_dir(root / "ownership-profile")
        revoked = reply()
        with application(seeded, root / "ownership", ownership_profile) as (port, _):
            chosen(port, url)
            retired = begin(port, requests, 4)
            prepaid = (ownership_profile / "impulse.json").read_bytes()
            put_private(root / "ownership/exchange/window-authority", OTHER_OWNER.encode())
            revoked.set()
            bridge(port, "impulse:poll-beat", OWNER, retired, status=403)
            until(lambda: bridge(port, "impulse:journal", OTHER_OWNER, 1)[0]["id"] == retired, "owner can review the charged attempt")
            assert (ownership_profile / "impulse.json").read_bytes() == prepaid, journal(ownership_profile)
            assert bridge(port, "impulse:run-beat", OTHER_OWNER)["phase"] == "quiet"
            assert journal(ownership_profile)[0]["action"] == "sleep" and journal(ownership_profile)[0]["reason"] == charged["reason"]

        precommit_profile = private_dir(root / "precommit-profile")
        ready_to_commit = reply()
        with application(seeded, root / "precommit", precommit_profile) as (port, _):
            chosen(port, url)
            retired = begin(port, requests, 5)
            prepaid = (precommit_profile / "impulse.json").read_bytes()
            exchange = root / "precommit/exchange"
            put_private(exchange / "fixture-impulse-owner", OTHER_OWNER.encode())
            assert (exchange / "window-authority").read_text() == OWNER
            ready_to_commit.set()
            until(lambda: (exchange / "window-authority").read_text() == OTHER_OWNER, "owner rotation during journal publication")
            bridge(port, "impulse:poll-beat", OWNER, retired, status=403)
            inspected, = bridge(port, "impulse:journal", OTHER_OWNER, 1)
            assert inspected["id"] == retired and inspected["action"] == "sleep" and inspected["reason"] == charged["reason"], inspected
            assert (precommit_profile / "impulse.json").read_bytes() == prepaid, journal(precommit_profile)

        broken_profile = private_dir(root / "broken-profile")
        unreadable = b'{"version":9,"unknown":"must survive"}'
        put_private(broken_profile / "impulse.json", unreadable)
        with application(seeded, root / "unreadable", broken_profile) as (port, _):
            chosen(port, url)
            bridge(port, "impulse:run-beat", OWNER, status=422)
            assert len(requests) == 5
            assert (broken_profile / "impulse.json").read_bytes() == unreadable

        unsolicited_profile = private_dir(root / "unsolicited-profile")
        unaccepted = reply("act", unsolicited=True)
        with application(seeded, root / "unsolicited", unsolicited_profile) as (port, _):
            chosen(port, url)
            rejected = begin(port, requests, 6)
            unaccepted.set()
            result = finished(port, rejected)
            assert result["phase"] == "failed" and result["decisionId"] == rejected
            row, = journal(unsolicited_profile)
            assert row["action"] == "sleep" and "no text decision" in row["reason"]


if __name__ == "__main__":
    parser = ArgumentParser(description=__doc__)
    for name in ("package", "compiler", "stdlib", "web"):
        parser.add_argument(f"--{name}", required=True, type=lambda path: Path(path).resolve(strict=True))
    opts = parser.parse_args()
    with TemporaryDirectory(prefix="antimatter-impulse-manual-") as folder:
        room = Path(folder)
        seeded = fixture_package(opts.package, room, opts.compiler, opts.stdlib, opts.web, precommit_revocation=True)
        verify(opts.package, seeded, room)
    print("Explicit Impulse beat verified loopback, journal and restart accounting, and owner rotation before and during publication.")
