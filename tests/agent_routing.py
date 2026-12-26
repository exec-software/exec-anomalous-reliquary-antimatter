"""Exercise owned one-off Agent routing with private model fixtures and app state."""

from argparse import ArgumentParser
from concurrent.futures import ThreadPoolExecutor
from contextlib import contextmanager, suppress
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
import json
from pathlib import Path
from tempfile import TemporaryDirectory
from threading import Event, Thread

from agent_roster import catalog
from agent_tasks import add_provider, application, create_agent, wait_for
from elf_package import bridge
from movie_media import private_dir, put_private
from movie_workbench import OWNER
from workspace_bridge import create_threads


@contextmanager
def inference():
    routed, work = [], []
    entered, release = Event(), Event()

    class Fixture(BaseHTTPRequestHandler):
        def log_message(self, *_):
            pass

        def do_POST(self):
            assert self.path == "/v1/chat/completions" and self.headers.get("Authorization") is None
            data = json.loads(self.rfile.read(int(self.headers["Content-Length"])))
            messages = data["messages"]
            prompt = messages[-1]["content"]
            assert "tools" not in data and messages[-1]["role"] == "user"
            if not data["stream"]:
                routed.append(data)
                assert data["max_tokens"] == 256 and len(messages) == 2 and messages[0]["role"] == "system"
                content = messages[0]["content"]
                assert "STANDING-FIXTURE" not in content and "CURRENT-CHAT-CONTENT" not in json.dumps(data)
                assert "Choose the single best fit." in content
                assert content.index("- z-first:") < content.index("- a-second:")
                assert "tools: read_file; 4 rounds; read-only" in content
                if prompt == "Held decision":
                    entered.set()
                    assert release.wait(12)
                if prompt == "Documentation outage":
                    self.send_error(503)
                    return
                response = {
                    "Translate the fixture": 'Text before ```json\n{"agent":"a-second","title":"Translate Fixture","why":"Fits translation."}\n```',
                    "Test missing brace": '{"agent":"a-second","title":"Repair the JSON"',
                    "Documentation fallback": '{"agent":"not-installed","title":"Model invention"}',
                    "Please do some.": "A narrative answer with no JSON.",
                    "Held decision": '{"agent":"a-second"}',
                }[prompt]
            else:
                work.append(data)
                assert "STANDING-FIXTURE" in json.dumps(messages)
                response = "Synthetic task answer."
            body = json.dumps({"choices": [{"message": {"content": response}, "finish_reason": "stop"}]}).encode()
            with suppress(BrokenPipeError, ConnectionResetError):
                self.send_response(200)
                self.send_header("Content-Type", "application/json")
                self.send_header("Content-Length", len(body))
                self.end_headers()
                self.wfile.write(body)

    with ThreadingHTTPServer(("127.0.0.1", 0), Fixture) as server:
        worker = Thread(target=server.serve_forever, daemon=True)
        worker.start()
        try:
            yield f"http://127.0.0.1:{server.server_port}/v1", routed, work, entered, release
        finally:
            release.set()
            server.shutdown()
            worker.join(timeout=5)


def verify(bundle, root):
    profile = private_dir(root / "profile")
    with inference() as (url, routed, work, entered, release), application(bundle, root / "launch", profile) as (port, _):
        bridge(port, "agents:route", "Wrong owner", status=403)
        bridge(port, "agents:route", OWNER, "No active conversation", status=422)
        create_threads(port, "current", "other")
        initial = bridge(port, "conversations:load")
        initial["threads"][0]["messages"] = [{"id": "private", "role": "user", "content": "CURRENT-CHAT-CONTENT"}]
        bridge(port, "conversations:save", initial)
        for row in catalog(port).values():
            bridge(port, "agents:remove", OWNER, row["id"], row["revision"])
        assert bridge(port, "agents:route", OWNER, "Empty roster") == {"routed": None, "task": None}
        first = create_agent(port, "z-first", name="Aster", description="A friendly writing fixture.",
                             tags=["documentation"], tools=["read_file"], maxRounds=4, access="read",
                             brief="STANDING-FIXTURE Aster")
        second = create_agent(port, "a-second", name="Birch", description="Translation and reports.",
                              tags=["documentation", "translation"], provider="pinned", model="pinned-model",
                              brief="STANDING-FIXTURE Birch")
        offline = bridge(port, "agents:route", OWNER, "Please do some.", None)
        assert offline == {"routed": {"agentId": "z-first", "agentName": "Aster", "title": "Please do some",
                                      "why": "no clear match; picked Aster", "guessed": True}, "task": None}
        default = add_provider(port, "current-provider", "current-model", url)
        pinned = add_provider(port, "pinned", "pinned-model", url)
        bridge(port, "model:set", default, "current-model")
        bridge(port, "agents:route", OWNER, "Outside", str(root / "outside"), status=422)
        bridge(port, "agents:route", OWNER, "", status=422)
        bridge(port, "agents:route", OWNER, "x" * 12001, status=422)
        bridge(port, "agents:dispatch", OWNER, {"agentId": first["id"], "source": "router",
                                               "prompt": "Forged route"}, None, status=422)
        bridge(port, "routing:set", False, OWNER)
        assert bridge(port, "agents:activity", OWNER)["routedTextAvailable"]
        assert not routed and not work

        for prompt, expected_agent, expected_title, expected_reason, guessed in (
            ("Translate the fixture", "a-second", "Translate Fixture", "Fits translation.", False),
            ("Test missing brace", "a-second", "Repair the JSON", "routed to Birch", False),
            ("Documentation fallback", "z-first", "Documentation fallback", "closest match on wording", True),
            ("Documentation outage", "z-first", "Documentation outage", "closest match on wording", True),
            ("Please do some.", "z-first", "Please do some", "no clear match; picked Aster", True),
        ):
            result = bridge(port, "agents:route", OWNER, prompt, None, timeout=12)
            assert result["routed"] == {"agentId": expected_agent, "agentName": "Aster" if expected_agent == "z-first" else "Birch",
                                       "title": expected_title, "why": expected_reason, "guessed": guessed}
            assert result["task"]["source"] == "router" and result["task"]["workspace"] is None
            assert result["task"]["agentId"] == expected_agent and result["task"]["prompt"] == prompt
            done = wait_for(port, result["task"]["id"], "done")
            assert done["providerId"] == (default if expected_agent == "z-first" else pinned)
        assert [call["model"] for call in routed] == ["current-model"] * 5
        assert [call["model"] for call in work] == ["pinned-model", "pinned-model"] + ["current-model"] * 3

        def switch_chat():
            changed = bridge(port, "conversations:load")
            changed["activeThreadId"] = "other"
            bridge(port, "conversations:save", changed)

        def switch_model():
            bridge(port, "model:set", pinned, "pinned-model")

        def edit_agent():
            nonlocal second
            second = bridge(port, "agents:save", OWNER, second | {"prompt": "STANDING-FIXTURE changed"})

        for change, status in ((switch_chat, 409), (switch_model, 409), (edit_agent, 422)):
            previous = bridge(port, "agents:tasks", OWNER)
            entered.clear()
            release.clear()
            with ThreadPoolExecutor(max_workers=1) as worker:
                pending = worker.submit(bridge, port, "agents:route", OWNER, "Held decision", None, status=status, timeout=12)
                assert entered.wait(5)
                change()
                release.set()
                pending.result(timeout=12)
            assert bridge(port, "agents:tasks", OWNER) == previous
        bridge(port, "agents:remove", OWNER, second["id"], second["revision"])
        requests_before = len(routed)
        last = bridge(port, "agents:route", OWNER, "Only one remains")
        after = wait_for(port, last["task"]["id"], "done")
        assert after["source"] == "router" and len(routed) == requests_before
        assert last["routed"]["why"] == "Aster is the only agent installed" and last["routed"]["guessed"] is False


def verify_larger_roster(bundle, root):
    profile = private_dir(root / "larger-profile")
    with application(bundle, root / "larger-launch", profile) as (port, _):
        create_threads(port, "larger-roster")
        for row in catalog(port).values():
            bridge(port, "agents:remove", OWNER, row["id"], row["revision"])
        roster = profile / "agents"
        for index in range(68):
            put_private(roster / f"generic-{index:02d}.yaml", f"name: Generic {index}\ndescription: Standard text.\n".encode())
        put_private(roster / "z-unusual.yaml", b"name: Zed\ndescription: Special engraving fixture.\n")
        outcome = bridge(port, "agents:route", OWNER, "Engraving exercise")
        assert outcome["task"] is None and outcome["routed"]["agentId"] == "z-unusual"


if __name__ == "__main__":
    parser = ArgumentParser(description=__doc__)
    parser.add_argument("--package", type=Path, required=True)
    package = parser.parse_args().package.resolve(strict=True)
    with TemporaryDirectory(prefix="antimatter-agent-route-") as directory:
        verify(package, Path(directory))
        verify_larger_roster(package, Path(directory))
    print("Owned Agent routing verified model selection, source pins, fallback, and stale conversation, model and roster rejection.")
