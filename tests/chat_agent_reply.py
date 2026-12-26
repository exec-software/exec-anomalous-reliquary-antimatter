"""Exercise private, originating-turn Agent completion with synthetic ELF inference."""

from argparse import ArgumentParser
from contextlib import contextmanager, suppress
from hashlib import sha256
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
import json
from pathlib import Path
from tempfile import TemporaryDirectory
from threading import Event, Thread

from agent_tasks import application, create_agent
from chat_partial_recovery import prepare
from desktop_window_actions import until
from elf_package import bridge
from image_preview import choose
from local_chat import MODEL, add_source, start_payload
from memory_tools import call, names, tool_results
from movie_media import private_dir
from movie_workbench import OWNER
from workspace_bridge import create_threads


PRIVATE = "PRIVATE-CHILD-SUCCESS"
LATE = "PRIVATE-CHILD-LATE"
BRIEF = "Child brief only"
STALE_BRIEF = "Stale child brief"


@contextmanager
def model_fixture():
    seen = {}
    releasing = {BRIEF: Event(), STALE_BRIEF: Event()}
    entered = {case: Event() for case in releasing}

    class Provider(BaseHTTPRequestHandler):
        def log_message(self, *_):
            pass

        def do_GET(self):
            assert self.path == "/v1/models"
            body = json.dumps({"data": [{"id": MODEL, "name": "Fixture model"}]}).encode()
            self.send_response(200)
            self.send_header("Content-Type", "application/json")
            self.send_header("Content-Length", str(len(body)))
            self.end_headers()
            self.wfile.write(body)

        def do_POST(self):
            assert self.path == "/v1/chat/completions" and self.headers.get("Authorization") is None
            request = json.loads(self.rfile.read(int(self.headers["Content-Length"])))
            prompt = next(row["content"] for row in request["messages"] if row["role"] == "user")
            rounds = seen.setdefault(prompt, [])
            rounds.append(request)
            assert request["model"] == MODEL
            self.send_response(200)
            self.send_header("Content-Type", "text/event-stream")
            self.end_headers()

            def packet(delta, finish=None):
                body = {"choices": [{"delta": delta, "finish_reason": finish}]}
                self.wfile.write(b"data: " + json.dumps(body, ensure_ascii=False).encode() + b"\n\n")
                self.wfile.flush()

            with suppress(BrokenPipeError, ConnectionResetError):
                if prompt in entered:
                    assert not names(request)
                    assert len([row for row in request["messages"] if row["role"] == "user"]) == 1
                    assert "PARENT-SECRET-MARKER" not in json.dumps(request)
                    entered[prompt].set()
                    assert releasing[prompt].wait(12)
                    packet({"content": (PRIVATE + " λ" * 7000) if prompt == BRIEF else LATE}, "stop")
                elif prompt in ("PARENT-SECRET-MARKER", "Stale originating Chat", "Forged child"):
                    if len(rounds) == 1:
                        assert "start_agent" in names(request)
                        if prompt == "Forged child":
                            payload = call("forged", "start_agent", agent="fixture-reviewer", task="Ignored",
                                           workspace="/unapproved", providerId="forged")
                        else:
                            brief = BRIEF if prompt == "PARENT-SECRET-MARKER" else STALE_BRIEF
                            payload = call("shared-model-call", "start_agent", agent="fixture-reviewer", task=brief, title="Review notes")
                        packet({"tool_calls": [{"index": 0, **payload}]}, "tool_calls")
                    else:
                        [result] = tool_results(request)
                        if prompt == "Forged child":
                            assert "only the Agent ID" in result["content"]
                            packet({"content": "Originating reply completed."}, "stop")
                        elif len(rounds) == 2:
                            assert result["tool_call_id"] == "shared-model-call"
                            assert result["content"].startswith("Started ")
                            assert PRIVATE not in result["content"]
                            # Finishing a provider step while the child still works
                            # leaves the originating Chat waiting for its report.
                            packet({}, "stop")
                        else:
                            assert prompt == "PARENT-SECRET-MARKER" and len(rounds) == 3
                            notes = [row["content"] for row in request["messages"] if row["role"] == "user"]
                            [report] = [note for note in notes if PRIVATE in note]
                            assert report.startswith("Antimatter:") and "Report shortened" in report
                            packet({"content": "Originating reply completed."}, "stop")
                else:
                    assert PRIVATE not in json.dumps(request) and LATE not in json.dumps(request)
                    packet({"content": "Independent reply."}, "stop")
                self.wfile.write(b"data: [DONE]\n\n")

    with ThreadingHTTPServer(("127.0.0.1", 0), Provider) as server:
        thread = Thread(target=server.serve_forever, daemon=True)
        thread.start()
        try:
            yield f"http://127.0.0.1:{server.server_port}/v1", seen, entered, releasing
        finally:
            for event in releasing.values():
                event.set()
            server.shutdown()
            thread.join(timeout=5)


class Turn:
    def __init__(self, port, source, prompt, thread, name, *, trusted=True, tools=True):
        self.port = port
        self.events = []
        self.cursor = 0
        payload = prepare(port, source, prompt, name, thread) if trusted else start_payload(source, name, prompt)
        request = payload | {"useTools": tools, "accessMode": "read", "threadId": thread}
        self.token = bridge(port, "chat:stream", request, *([OWNER, "page-agent"] if trusted else []))

    def poll(self):
        result = bridge(self.port, "chat:drain", self.token["id"], self.token["receipt"], self.cursor)
        self.events.extend(result["events"])
        self.cursor = result["cursor"]
        return result["phase"]

    def finish(self, phase="complete"):
        until(lambda: self.poll() == phase, f"Agent conversation to reach {phase}", timeout=9)
        return [json.loads(event["content"]) for event in self.events if event["kind"] == "tool"]


def task_rows(profile):
    return json.loads((profile / "tasks.json").read_bytes())["tasks"]


def switch(port, active):
    stored = bridge(port, "conversations:load")
    stored["activeThreadId"] = active
    bridge(port, "conversations:save", stored)


def verify(bundle, room):
    profile = private_dir(room / "profile")
    workspace = private_dir(room / "workspace")
    with model_fixture() as (url, seen, entered, releasing), application(bundle, room / "server", profile) as (port, _):
        source = add_source(port, url, MODEL)
        create_agent(port, "fixture-reviewer", name="Fixture reviewer", brief="Review synthetic notes.")
        create_threads(port, "origin", "other", "stale", "unconfirmed")
        for thread in ("origin", "other", "stale"):
            choose(port, room / "server/exchange", thread, workspace)
        assert bridge(port, "chat:renderer-ready", OWNER, "page-agent")

        Turn(port, source, "Public browser turn", "unconfirmed", "public-fixture", trusted=False).finish()
        assert "start_agent" not in names(seen["Public browser turn"][0])
        Turn(port, source, "Unconfirmed Chat", "unconfirmed", "unconfirmed-fixture").finish()
        assert "start_agent" not in names(seen["Unconfirmed Chat"][0])
        Turn(port, source, "Tools disabled", "other", "tools-disabled", tools=False).finish()
        assert "start_agent" not in names(seen["Tools disabled"][0])
        bridge(port, "routing:set", False, OWNER)
        Turn(port, source, "Agent routing disabled", "other", "routing-disabled").finish()
        assert "start_agent" not in names(seen["Agent routing disabled"][0])
        bridge(port, "routing:set", True, OWNER)
        forged = Turn(port, source, "Forged child", "other", "forged-child")
        assert [activity["status"] for activity in forged.finish() if activity["toolName"] == "start_agent"] == ["failed"]
        assert not (profile / "tasks.json").exists()

        parent = Turn(port, source, "PARENT-SECRET-MARKER", "origin", "parent-answer")
        assert entered[BRIEF].wait(8)
        assert parent.poll() == "running"
        switch(port, "other")
        independent = Turn(port, source, "Other Chat is now active", "other", "independent-answer")
        independent.finish()
        until(lambda: len(seen["PARENT-SECRET-MARKER"]) == 2, "parent inference continuing while its Child runs", timeout=5)
        releasing[BRIEF].set()
        all_activity = parent.finish()
        events = [activity for activity in all_activity if activity["toolName"] == "start_agent"]
        [delivered] = [activity for activity in all_activity if activity["toolName"] == "agent_report"]
        assert [event["status"] for event in events] == ["done", "done"], events
        first, final = events
        assert first["requestId"] == final["requestId"] == "parent-answer"
        assert first["activityId"] == final["activityId"] and final["callId"] == "shared-model-call"
        assert not first["subagent"]["finished"] and final["subagent"]["finished"]
        assert first["subagent"]["taskId"] == final["subagent"]["taskId"]
        assert not first["subagent"]["finished"] and final["subagent"]["finished"] and final["subagent"]["replyScoped"]
        assert PRIVATE in final["result"] and "Report shortened" in final["result"]
        assert len(final["result"]) < 12200 and final["tier"] == "read"
        assert PRIVATE not in json.dumps(independent.events)
        [child] = task_rows(profile)
        assert child["parent"] == {"threadId": "origin", "messageId": "parent-answer"}
        assert child["source"] == "chat" and child["state"] == "done" and child["workspace"] is None
        assert bridge(port, "agents:tasks", OWNER) == []
        assert bridge(port, "agents:session", OWNER, child["id"]) is None
        ledger = (profile / ("carbon-" + sha256(b"origin").hexdigest() + ".json")).read_text()
        assert '"chat-agent"' in ledger and child["id"] in ledger and PRIVATE not in ledger and BRIEF not in ledger
        assert PRIVATE not in (profile / ("carbon-" + sha256(b"other").hexdigest() + ".json")).read_text()
        stored = bridge(port, "conversations:load")
        origin = next(row for row in stored["threads"] if row["id"] == "origin")
        reply = next(message for message in origin["messages"] if message["id"] == "parent-answer")
        # Simulate reloading before the renderer has saved the report.
        reply["meta"]["tools"] = [first]
        bridge(port, "conversations:save", stored)

        stale = Turn(port, source, "Stale originating Chat", "stale", "stale-answer")
        assert entered[STALE_BRIEF].wait(8)
        snapshot = bridge(port, "conversations:load")
        thread = next(row for row in snapshot["threads"] if row["id"] == "stale")
        thread["messages"][-2]["content"] = "Replaced originating prompt"
        bridge(port, "conversations:save", snapshot)
        stale.finish("cancelled")
        releasing[STALE_BRIEF].set()
        assert len(seen["Stale originating Chat"]) <= 2 and LATE not in json.dumps(stale.events)
        cancelled = next(row for row in task_rows(profile) if row["parent"]["threadId"] == "stale")
        assert cancelled["state"] == "cancelled" and LATE not in json.dumps(cancelled)
        assert bridge(port, "agents:tasks", OWNER) == []
        assert bridge(port, "chat:renderer-close", OWNER, "page-agent") is True
        recovered = bridge(port, "conversations:load")
        restored_origin = next(thread for thread in recovered["threads"] if thread["id"] == "origin")
        restored_reply = next(message for message in restored_origin["messages"] if message["id"] == "parent-answer")
        assert restored_reply["content"] == "Originating reply completed."
        assert restored_reply["meta"]["finishedAt"] and restored_reply["meta"]["tools"] == [final, delivered]
        changed = next(thread for thread in recovered["threads"] if thread["id"] == "stale")
        assert LATE not in json.dumps(changed) and "agent_report" not in json.dumps(changed)

    with application(bundle, room / "restart", profile) as (port, _):
        restored = bridge(port, "conversations:load")
        assert restored["activeThreadId"] == "other"
        origin = next(thread for thread in restored["threads"] if thread["id"] == "origin")
        reply = next(message for message in origin["messages"] if message["id"] == "parent-answer")
        assert reply["meta"]["tools"] == [final, delivered]
        assert all(PRIVATE not in json.dumps(thread) for thread in restored["threads"] if thread["id"] != "origin")
        assert bridge(port, "agents:tasks", OWNER) == []
        assert bridge(port, "agents:session", OWNER, child["id"]) is None


if __name__ == "__main__":
    parser = ArgumentParser(description=__doc__)
    parser.add_argument("--package", type=Path, required=True)
    package = parser.parse_args().package.resolve(strict=True)
    with TemporaryDirectory(prefix="antimatter-agent-reply-") as directory:
        verify(package, Path(directory))
    print("Owned Chat Agent reports returned to their exact reply with private Carbon and stale-origin fencing.")
