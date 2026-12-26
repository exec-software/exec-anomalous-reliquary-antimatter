#!/usr/bin/env python3
"""Exercise native Goetic settings and read routes with private TLS and Secret Service."""

from argparse import ArgumentParser
from concurrent.futures import ThreadPoolExecutor
from contextlib import contextmanager
from hashlib import sha256
from http.server import BaseHTTPRequestHandler
import json
import os
from pathlib import Path
import subprocess
import sys
from tempfile import TemporaryDirectory
from threading import Event
from urllib.parse import parse_qs, urlsplit

from agent_tasks import application
from elf_package import private_env, request
from hosted_chat import tls_server
from keyring import keyring_daemon, keyring_secret
from movie_media import private_dir
from movie_workbench import OWNER

TOKEN = "gta_" + "a" * 32 + "." + "b" * 64
ROTATED = "gta_" + "c" * 32 + "." + "d" * 64
UNIVERSE = "sample-universe"
BOARD = "sample-board"
BASE = f"/api/v1/universes/{UNIVERSE}/boards/{BOARD}"
REFERENCE = {"id": BOARD, "universe_id": UNIVERSE, "name": "Synthetic Work Board",
             "kind": "workflow", "wip_limit": 5, "stage_count": 2}
PHASES = [
    {"name": "Ready", "entry": "Brief attached", "exit": "Reviewer identified", "evidence": "", "handoff": ""},
    {"name": "Reviewing", "entry": "Reviewer accepted", "exit": "Review recorded", "evidence": "Report", "handoff": "Reviewer"},
]


def security_reply(port, operation, *values, owner=OWNER, expected=200):
    args = [*values, owner] if owner is not None else list(values)
    status, body = request(port, "POST", "/api/bridge", timeout=18, headers={
        "Origin": f"http://127.0.0.1:{port}", "Content-Type": "application/json",
    }, body=json.dumps({"channel": f"goetic:{operation}", "args": args}))
    assert all(token.encode() not in body and token.rsplit(".", 1)[1].encode() not in body for token in (TOKEN, ROTATED))
    reply = json.loads(body)
    assert status == expected and reply["ok"] is (expected == 200), (operation, status, reply)
    return reply["result"] if reply["ok"] else reply["error"]


@contextmanager
def fake_goetic(trust):
    calls = []
    plans = {"token": TOKEN, "mode": "normal"}
    waiting = Event()
    release = Event()

    def card(number):
        return {
            "id": f"card-{number}", "revision": 2, "stage_name": "Ready",
            "current": {"title": "First synthetic card" if number == 0 else f"Fixture card {number}",
                        "description": "A verified source block", "stage": 0, "author_token": TOKEN,
                        "actor_id": "a" * 32, "blocked": number == 1, "archived": number == 127, "at": 1770000000000},
        }

    class Goetic(BaseHTTPRequestHandler):
        protocol_version = "HTTP/1.1"

        def log_message(self, *_):
            pass

        def reply(self, status, value, **headers):
            blob = json.dumps(value).encode()
            self.send_response(status)
            self.send_header("Content-Type", "application/json")
            self.send_header("Content-Length", str(len(blob)))
            for key, val in headers.items():
                self.send_header(key, val)
            self.end_headers()
            try:
                self.wfile.write(blob)
            except OSError:
                pass

        def do_GET(self):
            parts = urlsplit(self.path)
            authorization = self.headers.get("Authorization")
            calls.append((self.path, authorization))
            if authorization != f"Bearer {plans['token']}":
                self.reply(401, {"error": {"message": "This fixture rejected the agent."}})
                return
            if parts.path == "/api/v1/meta":
                if plans["mode"] == "redirect":
                    self.reply(302, {}, Location=f"https://localhost:{self.server.server_port}/must-not-follow")
                    return
                if plans["mode"] == "echo-error":
                    self.reply(403, {"error": {"message": "Denied " + plans["token"].rsplit(".", 1)[1]}})
                    return
                caller = {"name": "Synthetic Agent", "entity_id": plans["token"][4:36],
                          "scopes": [{"action": "board:read"}, {"action": "board:history"}, {"action": "board:read"}]}
                if plans["mode"] == "echo-identity":
                    caller["name"] = "Leaked " + plans["token"]
                self.reply(200, {"workspace_name": "Synthetic Workspace", "caller": caller, "secret": TOKEN})
            elif parts.path == "/api/v1/universes":
                if plans["mode"] == "empty":
                    self.reply(200, {"universes": [{"id": UNIVERSE, "name": "Empty Universe"}]})
                    return
                self.reply(200, {"universes": [{"id": UNIVERSE, "name": "Synthetic Universe",
                                               "description": "A fixture universe", "boards": [REFERENCE]}]})
            elif parts.path == BASE:
                if plans["mode"] == "hold-board":
                    waiting.set()
                    if not release.wait(15):
                        return
                self.reply(200, {"board": {**REFERENCE, "lifecycle": {"name": "Fixture Lifecycle", "cadence": "weekly", "stages": PHASES}},
                                 "universe": {"id": UNIVERSE, "name": "Synthetic Universe"}})
            elif parts.path == BASE + "/work":
                query = parse_qs(parts.query)
                assert query["take"] == ["100"]
                start = int(query.get("skip", ["0"])[0])
                archived = query["archived"]
                if archived == ["only"]:
                    self.reply(200, {"items": [card(127)], "total": 1})
                    return
                assert archived in (["include"], ["exclude"])
                count = 128 if archived == ["include"] else 127
                offset = start - 1 if plans["mode"] == "duplicate-page" and start else start
                self.reply(200, {"items": [card(index) for index in range(offset, min(start + 100, count))], "total": count})
            elif parts.path == BASE + "/work/card-0/history":
                self.reply(200, {"revisions": [{"number": 1, "action": "create", "title": "Original fixture title",
                                                 "stage": 0, "actor_id": "a" * 32}]})
            else:
                self.reply(404, {"error": {"message": "Unknown fixture route."}})

        def do_POST(self):
            calls.append(("Unexpected POST " + self.path, self.headers.get("Authorization")))
            self.reply(405, {})

    with tls_server(trust, Goetic) as (endpoint, names):
        try:
            yield endpoint, names, calls, plans, waiting, release
        finally:
            release.set()


def assert_private(profile):
    for file in profile.glob("goetic*"):
        payload = file.read_bytes()
        assert not any(token.encode() in payload for token in (TOKEN, ROTATED))
        assert file.stat().st_mode & 0o777 == 0o600


def verify(bundle, root):
    profile = private_dir(root / "profile")
    trust = private_dir(root / "trust")
    account = "goetic:" + sha256(str(profile).encode()).hexdigest()
    with keyring_daemon(), fake_goetic(trust) as (endpoint, names, calls, plans, waiting, release):
        url = f"https://localhost:{endpoint}"
        env = {"ANTIMATTER_KEYRING": "auto", "DBUS_SESSION_BUS_ADDRESS": os.environ["DBUS_SESSION_BUS_ADDRESS"],
               "ANTIMATTER_CA_FILE": str(trust / "root.pem")}
        with application(bundle, root / "initial", profile, extra_env=env) as (port, _):
            initial = security_reply(port, "config")
            assert initial["url"] == "http://127.0.0.1:3000" and not initial["configured"] and not initial["readOnly"]
            security_reply(port, "config", owner=None, expected=403)
            security_reply(port, "identity", owner="b" * 48, expected=403)
            security_reply(port, "connect", {"url": url, "token": TOKEN}, owner="b" * 48, expected=403)
            security_reply(port, "identity", expected=422)
            for invalid in ("http://outside.invalid:80", f"{url}/other", f"{url}?x", "https://a@localhost:443"):
                security_reply(port, "connect", {"url": invalid, "token": TOKEN}, expected=422)
            security_reply(port, "connect", {"url": url, "token": "malformed token"}, expected=422)
            assert not calls and not keyring_secret(account)
            saved = security_reply(port, "connect", {"url": url + "/", "token": TOKEN})
            assert saved["configured"] and saved["url"] == url and saved["agentId"] == "a" * 32 and saved["source"] == "keyring"
            assert json.loads(keyring_secret(account)) == {"url": url, "token": TOKEN}
            assert not calls, "The settings write itself should not touch the Goetic server"
            ambiguous = f"https://localhost:{endpoint + 1}"
            assert "origin" in security_reply(port, "connect", {"url": ambiguous}, expected=422)
            assert security_reply(port, "config") == saved
            assert_private(profile)

            own = security_reply(port, "identity")
            assert own == {"agentName": "Synthetic Agent", "entityId": "a" * 32, "workspaceName": "Synthetic Workspace",
                           "scopes": ["board:history", "board:read"]}
            assert security_reply(port, "universes")[0]["boards"] == [
                {"id": BOARD, "name": "Synthetic Work Board", "universeId": UNIVERSE, "kind": "workflow", "wipLimit": 5, "stageCount": 2}]
            seen = security_reply(port, "board", UNIVERSE, BOARD, "include")
            assert seen["total"] == len(seen["cards"]) == 128
            assert seen["cards"][0]["title"] == "First synthetic card" and seen["cards"][127]["archived"]
            assert seen["cards"][1]["blocked"] and seen["phases"] == PHASES and seen["cadence"] == "weekly"
            assert [path for path, _ in calls][-3:] == [
                BASE, BASE + "/work?take=100&archived=include", BASE + "/work?skip=100&take=100&archived=include"]
            current = security_reply(port, "board", UNIVERSE, BOARD, "exclude")
            assert current["total"] == 127 and all(not item["archived"] for item in current["cards"])
            filtered = security_reply(port, "board", UNIVERSE, BOARD, "only")
            assert filtered["total"] == 1 and filtered["cards"][0]["id"] == "card-127"
            history = security_reply(port, "history", UNIVERSE, BOARD, "card-0")
            assert history[0]["number"] == 1 and history[0]["action"] == "create" and history[0]["title"] == "Original fixture title"

            for args in (("bad/id", BOARD, "include"), (UNIVERSE, BOARD + "?x=1", "include"), (UNIVERSE, BOARD, "wrong")):
                length = len(calls)
                security_reply(port, "board", *args, expected=422)
                assert len(calls) == length
            security_reply(port, "createCard", UNIVERSE, BOARD, {"title": "No authority"}, owner=None, expected=403)
            plans["mode"] = "redirect"
            assert "redirected" in security_reply(port, "identity", expected=422)
            assert not any("/must-not-follow" in path for path, _ in calls)
            plans["mode"] = "echo-error"
            assert security_reply(port, "identity", expected=422) == "Goetic answered HTTP 403."
            plans["mode"] = "echo-identity"
            assert "invalid response" in security_reply(port, "identity", expected=422)
            plans["mode"] = "empty"
            assert security_reply(port, "universes") == [{"id": UNIVERSE, "name": "Empty Universe",
                                                          "description": "", "boards": []}]
            plans["mode"] = "duplicate-page"
            assert "invalid response" in security_reply(port, "board", UNIVERSE, BOARD, "include", expected=422)

            plans["mode"] = "hold-board"
            with ThreadPoolExecutor(max_workers=1) as executor:
                pending = executor.submit(security_reply, port, "board", UNIVERSE, BOARD, "include", expected=422)
                try:
                    assert waiting.wait(8)
                    length = len(calls)
                    replacement = security_reply(port, "connect", {"url": url, "token": ROTATED})
                    assert replacement["agentId"] == "c" * 32
                    assert json.loads(keyring_secret(account)) == {"url": url, "token": ROTATED}
                    assert "changed" in pending.result(timeout=8)
                    assert len(calls) == length
                finally:
                    release.set()
            plans.update(mode="normal", token=ROTATED)
            assert security_reply(port, "identity")["entityId"] == "c" * 32

        separate = private_dir(root / "separate-profile")
        with application(bundle, root / "separate", separate, extra_env=env) as (port, _):
            assert not security_reply(port, "config")["configured"]
            inactive = security_reply(port, "connect", {"url": "http://localhost:3000"})
            assert inactive["url"] == "http://127.0.0.1:3000" and not inactive["configured"]
            security_reply(port, "identity", expected=422)
        with application(bundle, root / "restored", profile, extra_env=env) as (port, _):
            assert security_reply(port, "config") == replacement
            assert security_reply(port, "identity")["entityId"] == "c" * 32
            cleared = security_reply(port, "connect", {"token": None, "url": url})
            assert not cleared["configured"] and cleared["agentId"] is None
            assert not keyring_secret(account)
            assert_private(profile)

        off = env | {"ANTIMATTER_KEYRING": "off"}
        with application(bundle, root / "session", profile, extra_env=off) as (port, _):
            saved = security_reply(port, "connect", {"url": url, "token": ROTATED})
            assert saved["source"] == "session" and security_reply(port, "identity")["entityId"] == "c" * 32
            assert not keyring_secret(account) and all(name == "localhost" for name in names)
        with application(bundle, root / "after-session", profile, extra_env=off) as (port, _):
            assert not security_reply(port, "config")["configured"]
            assert_private(profile)
        with application(bundle, root / "environment", profile, extra_env=off | {"GOETIC_URL": url, "GOETIC_TOKEN": ROTATED}) as (port, _):
            assert security_reply(port, "config")["source"] == "environment"
            assert security_reply(port, "identity")["entityId"] == "c" * 32
            security_reply(port, "connect", {"token": None}, expected=422)
        assert all(path.startswith("/api/v1/") and auth in {f"Bearer {TOKEN}", f"Bearer {ROTATED}"} for path, auth in calls)


def main():
    parser = ArgumentParser(description=__doc__)
    parser.add_argument("--package", type=Path, required=True)
    parser.add_argument("--isolated-session", type=Path)
    args = parser.parse_args()
    bundle = args.package.resolve(strict=True)
    if args.isolated_session:
        assert Path(os.environ["HOME"]) == args.isolated_session and os.environ.get("DBUS_SESSION_BUS_ADDRESS")
        verify(bundle, args.isolated_session)
        print("Packaged Goetic settings, private keyring, authenticated read pagination, history, origin binding, and redaction verified.")
        return
    with TemporaryDirectory(prefix="antimatter-goetic-readonly-") as temporary:
        root = Path(temporary)
        env = private_env(root / "secret-service") | {"HOME": str(root)}
        subprocess.run(["dbus-run-session", "--", sys.executable, str(Path(__file__).resolve()), "--package", str(bundle),
                        "--isolated-session", temporary], env=env, check=True, timeout=110)


if __name__ == "__main__":
    main()
