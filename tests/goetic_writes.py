#!/usr/bin/env python3
"""Exercise the desktop-authorized Goetic card lifecycle through private TLS."""

from argparse import ArgumentParser
from concurrent.futures import ThreadPoolExecutor
from contextlib import contextmanager, suppress
from copy import deepcopy
from hashlib import sha256
from http.server import BaseHTTPRequestHandler
import json
from pathlib import Path
from tempfile import TemporaryDirectory
from threading import Event
from urllib.parse import parse_qs, urlsplit

from agent_tasks import application
from goetic_readonly import BASE, BOARD, PHASES, REFERENCE, ROTATED, TOKEN, UNIVERSE, security_reply
from hosted_chat import tls_server
from movie_media import private_dir

OTHER = "sample-other"
PHASES = [*PHASES, {"name": "Done", "entry": "Accepted", "exit": "", "evidence": "", "handoff": ""}]


class BoardFixture:
    def __init__(self):
        self.token = TOKEN
        self.trouble = None
        self.calls = []
        self.writes = []
        self.cards = {BOARD: {}, OTHER: {}}
        self.history = {}
        self.idempotency = {}
        self.arrived = Event()
        self.release = Event()
        self.put(BOARD, "card-existing", {"title": "Existing work", "evidence": "Recorded before the test", "stage": 0}, "create")
        self.put(BOARD, "card-blocked", {"title": "Blocked work", "blocked": True, "stage": 0}, "create")
        self.put(OTHER, "card-other", {"title": "Other board", "stage": 0}, "create")

    def put(self, board, card, fields, action):
        record = self.cards[board].get(card, {"revision": 0, "current": {"archived": False, "blocked": False, "stage": 0}})
        item = record["current"] | {"actor_id": self.token[4:36]} | fields
        revision = record["revision"] + 1
        record = {"id": card, "revision": revision, "stage_name": PHASES[item["stage"]]["name"], "current": item}
        self.cards[board][card] = record
        self.history.setdefault(card, []).append(deepcopy(item) | {"action": action, "number": revision})
        return record


@contextmanager
def fake_writable_goetic(trust):
    fixture = BoardFixture()

    class Goetic(BaseHTTPRequestHandler):
        protocol_version = "HTTP/1.1"

        def log_message(self, *_):
            pass

        def reply(self, status, payload, **headers):
            body = json.dumps(payload).encode()
            self.send_response(status)
            self.send_header("Content-Type", "application/json")
            self.send_header("Content-Length", str(len(body)))
            for key, content in headers.items():
                self.send_header(key, content)
            self.end_headers()
            with suppress(OSError):
                self.wfile.write(body)

        def scope(self):
            fixture.calls.append(self.path)
            assert self.headers.get("Authorization") == f"Bearer {fixture.token}"
            assert self.headers.get("Accept") == "application/json"
            parts = urlsplit(self.path)
            return parts.path.split("/")[6:], parse_qs(parts.query)

        def do_GET(self):
            tokens, query = self.scope()
            if self.path == "/api/v1/meta":
                return self.reply(200, {"workspace_name": "Synthetic Workspace",
                                       "caller": {"name": "Fixture agent", "entity_id": fixture.token[4:36],
                                                  "scopes": [{"action": "board:" + action} for action in
                                                             ("read", "history", "create", "update", "move", "archive")]}})
            refs = [REFERENCE | {"stage_count": len(PHASES)}, REFERENCE | {"id": OTHER, "name": "Other Board"}]
            if self.path == "/api/v1/universes":
                return self.reply(200, {"universes": [{"id": UNIVERSE, "name": "Synthetic Universe", "boards": refs}]})
            assert tokens and tokens[0] in (BOARD, OTHER)
            board, *tail = tokens
            if not tail:
                ref = next(item for item in refs if item["id"] == board)
                return self.reply(200, {"board": ref | {"lifecycle": {"name": "Fixture lifecycle", "stages": PHASES}},
                                       "universe": {"id": UNIVERSE, "name": "Synthetic Universe"}})
            if len(tail) == 3 and tail[0] == "work" and tail[2] == "history":
                return self.reply(200, {"revisions": fixture.history[tail[1]]})
            assert tail == ["work"]
            archived = query["archived"][0]
            rows = [record for record in fixture.cards[board].values()
                    if archived == "include" or record["current"]["archived"] == (archived == "only")]
            return self.reply(200, {"items": rows, "total": len(rows)})

        def mutate(self):
            tokens, query = self.scope()
            assert not query and tokens[0] in (BOARD, OTHER) and tokens[1] == "work"
            assert self.headers.get("Content-Type") == "application/json"
            assert self.headers.get("Transfer-Encoding") is None
            draft = json.loads(self.rfile.read(int(self.headers["Content-Length"])))
            key = self.headers.get("Idempotency-Key")
            fixture.writes.append((self.command, self.path, draft, key))
            if fixture.trouble == "redirect":
                return self.reply(307, {}, Location="/must-not-follow")
            if fixture.trouble == "denied":
                return self.reply(403, {"error": {"message": f"Forbidden for {fixture.token}"}})
            if fixture.trouble == "hold":
                fixture.arrived.set()
                assert fixture.release.wait(10)
            board = tokens[0]
            if len(tokens) == 2:
                assert self.command == "POST" and key and "title" in draft
                if key in fixture.idempotency:
                    return self.reply(200, fixture.idempotency[key])
                card = "created-" + str(len(fixture.idempotency) + 1)
                result = fixture.put(board, card, draft, "create")
                fixture.idempotency[key] = result
                return self.reply(201, result)
            card = tokens[2]
            record = fixture.cards[board][card]
            if draft["revision"] != record["revision"]:
                return self.reply(409, {"error": {"message": "The synthetic card changed on Goetic."}})
            changes = {key: content for key, content in draft.items() if key != "revision"}
            assert key is None
            if len(tokens) == 3:
                assert self.command == "PATCH"
                action = "update"
            else:
                assert self.command == "POST"
                action = tokens[3]
                if action in ("archive", "restore"):
                    assert not changes
                    changes = {"archived": action == "archive"}
                else:
                    assert action == "move" and {"stage", "handoff"} <= changes.keys() <= {"stage", "handoff", "evidence"}
            result = fixture.put(board, card, changes, action)
            if fixture.trouble == "wrong-card":
                result = result | {"id": "not-the-reviewed-card"}
            return self.reply(200, result)

        do_POST = mutate
        do_PATCH = mutate

    with tls_server(trust, Goetic) as (port, _):
        try:
            yield f"https://localhost:{port}", fixture
        finally:
            fixture.release.set()


def verify(package, root):
    trust = private_dir(root / "trust")
    profile = private_dir(root / "profile")
    with fake_writable_goetic(trust) as (url, fixture):
        env = {"ANTIMATTER_KEYRING": "off", "ANTIMATTER_CA_FILE": str(trust / "root.pem")}
        with application(package, root / "app", profile, extra_env=env) as (port, _):
            def call(operation, *args, **options):
                return security_reply(port, operation, UNIVERSE, BOARD, *args, **options)

            def refresh(filter_name="exclude"):
                return call("board", filter_name)

            request = {"title": "A new review", "description": "Review this line", "collaboration": "agent",
                       "handoff": "Filed from the Goetic panel in Antimatter."}
            configured = security_reply(port, "connect", {"url": url, "token": TOKEN})
            assert configured["configured"] and not configured["readOnly"]
            call("createCard", request, owner=None, expected=403)
            call("createCard", request, owner="x" * 64, expected=403)
            assert "Refresh" in call("createCard", request, expected=422)
            assert not fixture.calls

            refresh()
            security_reply(port, "createCard", UNIVERSE, OTHER, request, expected=422)
            call("createCard", request | {"revision": 2}, expected=422)
            call("createCard", {"title": None}, expected=422)
            call("createCard", {"title": "A" * 161}, expected=422)
            call("createCard", {"title": TOKEN}, expected=422)
            call("updateCard", "card-other", 1, {"title": "Cross board"}, expected=422)
            call("updateCard", "card-existing", 5, {"title": "Unknown revision"}, expected=422)
            call("updateCard", "card-existing", 1, {"title": None}, expected=422)
            call("moveCard", "card-blocked", 1, 1, "Has a reason", None, expected=422)
            call("moveCard", "card-existing", 1, 2, "Skipping Review", None, expected=422)
            call("moveCard", "card-existing", 1, 1, "  ", None, expected=422)
            call("setArchived", "card-existing", 1, "true", expected=422)
            assert not fixture.writes

            created = call("createCard", request)
            assert created["id"] == "created-1" and created["stageName"] == "Ready"
            parts = json.dumps({"universeId": UNIVERSE, "boardId": BOARD, "draft": request}, ensure_ascii=False, separators=(",", ":"))
            key = "antimatter-panel-create-" + sha256(("panel-create\0" + parts).encode()).hexdigest()[:32]
            assert fixture.writes == [("POST", BASE + "/work", request, key)], (fixture.writes, key)
            call("createCard", request, expected=422)
            refresh()
            assert call("createCard", request)["id"] == created["id"]
            assert fixture.writes[-1][-1] == key and len(fixture.cards[BOARD]) == 3

            refresh()
            edited = call("updateCard", "card-existing", 1, {"description": "Revised scope", "assignee": "Reviewer"})
            assert edited["revision"] == 2 and edited["title"] == "Existing work" and edited["description"] == "Revised scope"
            assert fixture.writes[-1] == ("PATCH", BASE + "/work/card-existing",
                                          {"description": "Revised scope", "assignee": "Reviewer", "revision": 1}, None)

            refresh()
            fixture.put(BOARD, "card-existing", {"acceptance": "External revision"}, "update")
            count = len(fixture.writes)
            assert call("updateCard", "card-existing", 2, {"title": "Attempt stale write"}, expected=409) == "The synthetic card changed on Goetic."
            assert len(fixture.writes) == count + 1
            call("updateCard", "card-existing", 2, {"title": "No automatic retry"}, expected=422)
            assert len(fixture.writes) == count + 1

            refresh()
            moved = call("moveCard", "card-existing", 3, 1, "Reviewer owns the next phase", None)
            assert moved["evidence"] == "Recorded before the test" and moved["stageName"] == "Reviewing" and moved["revision"] == 4
            assert fixture.writes[-1] == ("POST", BASE + "/work/card-existing/move",
                                          {"revision": 3, "stage": 1, "handoff": "Reviewer owns the next phase"}, None)
            refresh()
            archived = call("setArchived", "card-existing", 4, True)
            assert archived["archived"] and archived["revision"] == 5
            assert fixture.writes[-1] == ("POST", BASE + "/work/card-existing/archive", {"revision": 4}, None)
            refresh()
            call("setArchived", "card-existing", 5, False, expected=422)
            refresh("only")
            call("updateCard", "card-existing", 5, {"title": "Bad archived edit"}, expected=422)
            restored = call("setArchived", "card-existing", 5, False)
            assert not restored["archived"] and restored["revision"] == 6 and restored["stageName"] == "Reviewing"
            assert fixture.writes[-1] == ("POST", BASE + "/work/card-existing/restore", {"revision": 5}, None)
            assert [entry["action"] for entry in call("history", "card-existing")] == [
                "create", "update", "update", "move", "archive", "restore"]

            refresh()
            security_reply(port, "board", UNIVERSE, OTHER, "exclude")
            call("createCard", request, expected=422)
            refresh()
            for trouble, expected, message in (
                ("redirect", 422, "redirected"),
                ("denied", 403, "Goetic answered HTTP 403."),
                ("wrong-card", 422, "could not be confirmed"),
            ):
                fixture.trouble = trouble
                assert message in call("updateCard", "card-existing", 6, {"title": "Verify refusal"}, expected=expected)
                fixture.trouble = None
                refresh()
            assert "/must-not-follow" not in fixture.calls and fixture.cards[BOARD]["card-existing"]["revision"] == 7

            fixture.trouble = "hold"
            with ThreadPoolExecutor(max_workers=1) as pool:
                pending = pool.submit(call, "updateCard", "card-existing", 7, {"title": "Apply once"})
                try:
                    assert fixture.arrived.wait(5)
                    call("createCard", request, expected=409)
                    security_reply(port, "connect", {"url": url, "token": ROTATED}, expected=409)
                finally:
                    fixture.release.set()
                assert pending.result(timeout=8)["title"] == "Apply once"
            fixture.trouble = None
            refresh()
            security_reply(port, "connect", {"url": url, "token": ROTATED})
            fixture.token = ROTATED
            call("updateCard", "card-existing", 8, {"title": "Under old credential"}, expected=422)
            refresh()
            assert call("updateCard", "card-existing", 8, {"title": "Under renewed credential"})["revision"] == 9


if __name__ == "__main__":
    parser = ArgumentParser(description=__doc__)
    parser.add_argument("--package", type=Path, required=True)
    args = parser.parse_args()
    with TemporaryDirectory(prefix="antimatter-goetic-writes-") as directory:
        verify(args.package.resolve(strict=True), Path(directory))
    print("Goetic card creation, patch, move, archive, restore, conflict, origin, and scoped revision checks verified.")
