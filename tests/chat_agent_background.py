"""Exercise concurrent private Chat Agents, Wait, and Stop in the ELF package."""

from argparse import ArgumentParser
from contextlib import contextmanager, suppress
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
import json
from pathlib import Path
import re
from tempfile import TemporaryDirectory
from threading import Event, Thread

from agent_tasks import application, create_agent
from chat_agent_reply import Turn, switch, task_rows
from desktop_window_actions import until
from elf_package import bridge
from image_preview import choose
from local_chat import MODEL, add_source
from memory_tools import call, names, tool_results
from movie_media import private_dir
from movie_workbench import OWNER
from workspace_bridge import create_threads


AGENT = "fixture-reviewer"
PARALLEL = "Parallel parent"
FOREIGN = "Foreign control"
STOPPED = "Parent Stop"
BRIEFS = ("parallel alpha", "parallel beta", "stopped one", "stopped two")
ANSWERS = ("PRIVATE-ALPHA", "PRIVATE-BETA", "PRIVATE-STOPPED-ONE", "PRIVATE-STOPPED-TWO")
HANDLE = re.compile(r"\bas task ([0-9a-f-]{36})\b")


@contextmanager
def synthetic_inference():
    entered = {brief: Event() for brief in BRIEFS}
    release = {brief: Event() for brief in BRIEFS}
    seen = {}
    handles = {}
    foreign_ready = Event()
    explicit_wait = Event()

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
            assert request["model"] == MODEL and request["stream"] is True
            user_messages = [row["content"] for row in request["messages"] if row["role"] == "user"]
            prompt = user_messages[0]
            rounds = seen.setdefault(prompt, [])
            rounds.append(request)
            turn = len(rounds)
            self.send_response(200)
            self.send_header("Content-Type", "text/event-stream")
            self.end_headers()

            def finish(delta, ending):
                body = json.dumps({"choices": [{"delta": delta, "finish_reason": ending}]})
                self.wfile.write(f"data: {body}\n\ndata: [DONE]\n\n".encode())
                self.wfile.flush()

            def tools(*calls):
                finish({"tool_calls": [entry | {"index": index} for index, entry in enumerate(calls)]}, "tool_calls")

            with suppress(BrokenPipeError, ConnectionResetError):
                if prompt in entered:
                    assert turn == 1 and not names(request) and len(user_messages) == 1
                    assert len(request["messages"]) == 2
                    entered[prompt].set()
                    assert release[prompt].wait(20)
                    finish({"content": ANSWERS[BRIEFS.index(prompt)]}, "stop")
                elif prompt in (PARALLEL, STOPPED) and turn == 1:
                    assert "start_agent" in names(request)
                    brief_a, brief_b = BRIEFS[0:2] if prompt == PARALLEL else BRIEFS[2:4]
                    tools(call("start-a", "start_agent", agent=AGENT, task=brief_a),
                          call("start-b", "start_agent", agent=AGENT, task=brief_b))
                elif prompt == PARALLEL and turn == 2:
                    assert {"start_agent", "stop_agent", "wait_for_agents"} <= names(request)
                    results = {row["tool_call_id"]: row["content"] for row in tool_results(request)}
                    handles.update({key: HANDLE.search(value).group(1) for key, value in results.items()})
                    assert len(set(handles.values())) == 2
                    tools(call("wait-timeout", "wait_for_agents", agents=[handles["start-a"]], timeout_seconds=0.5))
                elif prompt == PARALLEL and turn == 3:
                    results = {row["tool_call_id"]: row["content"] for row in tool_results(request)}
                    assert "time limit" in results["wait-timeout"] and "Still running" in results["wait-timeout"]
                    assert foreign_ready.wait(8)
                    tools(call("stop-ambiguous", "stop_agent", agent=AGENT),
                          call("stop-exact", "stop_agent", agent=handles["start-b"][:8]),
                          call("wait-exact", "wait_for_agents", agents=[handles["start-a"]]))
                    explicit_wait.set()
                elif prompt == PARALLEL and turn == 4:
                    results = {row["tool_call_id"]: row["content"] for row in tool_results(request)}
                    assert "More than one Agent" in results["stop-ambiguous"]
                    assert results["stop-exact"] == f'Stopping task {handles["start-b"]}.'
                    assert ANSWERS[0] in results["wait-exact"]
                    [app_report] = [message for message in user_messages if message.startswith("Antimatter:")]
                    assert handles["start-b"] in app_report and "Stopped task" in app_report
                    assert ANSWERS[0] not in app_report and ANSWERS[1] not in json.dumps(request)
                    finish({"content": "Parallel final answer."}, "stop")
                elif prompt == FOREIGN and turn == 1:
                    assert "stop_agent" not in names(request)
                    tools(call("foreign-stop", "stop_agent", agent=handles["start-a"]))
                elif prompt == FOREIGN and turn == 2:
                    assert all(answer not in json.dumps(request) for answer in ANSWERS)
                    [result] = tool_results(request)
                    assert "No running Agent in this turn" in result["content"]
                    finish({"content": "Foreign Chat completed."}, "stop")
                    foreign_ready.set()
                elif prompt == STOPPED and turn == 2:
                    finish({}, "stop")
                else:
                    raise AssertionError((prompt, turn))

    with ThreadingHTTPServer(("127.0.0.1", 0), Provider) as server:
        worker = Thread(target=server.serve_forever, daemon=True)
        worker.start()
        try:
            yield f"http://127.0.0.1:{server.server_port}/v1", entered, release, seen, handles, explicit_wait
        finally:
            foreign_ready.set()
            for event in release.values():
                event.set()
            server.shutdown()
            worker.join(timeout=5)


def verify(bundle, room):
    profile = private_dir(room / "profile")
    workspace = private_dir(room / "workspace")
    with synthetic_inference() as fixture, application(bundle, room / "server", profile) as (port, _):
        url, entered, release, seen, handles, explicit_wait = fixture
        source = add_source(port, url, MODEL)
        create_agent(port, AGENT, name="Fixture reviewer", brief="Review synthetic text.")
        create_threads(port, "parallel", "foreign", "stop-parent")
        for thread in ("parallel", "foreign", "stop-parent"):
            choose(port, room / "server/exchange", thread, workspace)
        assert bridge(port, "chat:renderer-ready", OWNER, "page-agent")

        parent = Turn(port, source, PARALLEL, "parallel", "parallel-reply")
        try:
            until(lambda: parent.poll() == "running" and len(handles) == 2 and all(entered[brief].is_set() for brief in BRIEFS[:2]),
                  "two concurrent children and an independent parent inference", timeout=10)
        except AssertionError as error:
            detail = {key: len(rounds) for key, rounds in seen.items()}
            last_events = [(row["kind"], row["content"][:300]) for row in parent.events[-6:]]
            raise AssertionError((detail, last_events)) from error
        assert parent.poll() == "running" and not any(event.is_set() for event in release.values())
        switch(port, "foreign")
        foreign = Turn(port, source, FOREIGN, "foreign", "foreign-reply")
        attempted = foreign.finish()
        assert [row["status"] for row in attempted if row["toolName"] == "stop_agent"] == ["failed"]
        assert explicit_wait.wait(7)

        until(lambda: any(row["id"] == handles["start-b"] and row["state"] == "cancelled" for row in task_rows(profile)),
              "the parent stopping its exact second child", timeout=5)
        until(lambda: parent.poll() == "running" and sum(event["kind"] == "agents-waiting" and event["content"] == "true"
              for event in parent.events) == 2, "the second explicit Agent wait", timeout=5)
        release[BRIEFS[1]].set()
        release[BRIEFS[0]].set()
        events = parent.finish()
        assert len(seen[PARALLEL]) == 4
        waiting = [event["content"] for event in parent.events if event["kind"] == "agents-waiting"]
        assert waiting == ["true", "false", "true", "false"], waiting
        for start, status in (("start-a", "done"), ("start-b", "failed")):
            first, final = [row for row in events if row["toolName"] == "start_agent" and row["callId"] == start]
            assert first["activityId"] == final["activityId"] and final["status"] == status
            assert not first["subagent"]["finished"] and final["subagent"]["finished"]
            assert final["subagent"]["taskId"] == handles[start]
        [delivery] = [row for row in events if row["toolName"] == "agent_report"]
        assert delivery["subagent"]["taskId"] == handles["start-b"] and delivery["status"] == "failed"
        assert ANSWERS[1] not in json.dumps(events) and ANSWERS[0] not in json.dumps(foreign.events)
        assert bridge(port, "agents:tasks", OWNER) == []

        stopped = Turn(port, source, STOPPED, "stop-parent", "stopped-reply")
        until(lambda: all(entered[brief].is_set() for brief in BRIEFS[2:]), "two live children before parent Stop", timeout=8)
        assert bridge(port, "chat:cancel", stopped.token["id"], stopped.token["receipt"])
        stopped.finish("cancelled")
        until(lambda: sum(row["state"] == "cancelled" and row["parent"]["messageId"] == "stopped-reply"
                          for row in task_rows(profile)) == 2, "parent Stop revoking both children", timeout=5)
        for brief in BRIEFS[2:]:
            release[brief].set()
        assert len(seen[STOPPED]) <= 2 and all(answer not in json.dumps(stopped.events) for answer in ANSWERS)


if __name__ == "__main__":
    parser = ArgumentParser(description=__doc__)
    parser.add_argument("--package", type=Path, required=True)
    arguments = parser.parse_args()
    with TemporaryDirectory(prefix="antimatter-agent-background-") as directory:
        verify(arguments.package.resolve(strict=True), Path(directory))
    print("Private Chat Agents ran concurrently and exercised owned wait, timeout, exact stop, and parent Stop.")
