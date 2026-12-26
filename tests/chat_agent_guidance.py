"""Exercise private, same-turn Agent guidance using synthetic inference."""

from argparse import ArgumentParser
from contextlib import contextmanager, suppress
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
import json
from pathlib import Path
from tempfile import TemporaryDirectory
from threading import Event, Thread

from agent_tasks import application, create_agent
from chat_agent_background import HANDLE
from chat_agent_reply import Turn, task_rows
from desktop_window_actions import until
from elf_package import bridge
from image_preview import choose
from local_chat import MODEL, add_source
from memory_tools import call, names, tool_results
from movie_media import private_dir
from movie_workbench import OWNER
from workspace_bridge import create_threads


AGENT = "fixture-reviewer"
PARENT = "Parent asks for a private review"
FOREIGN = "A different Chat tries to guide an Agent"
BRIEFS = ("Hold alpha", "Hold beta", "Queued child")
NOTES = ("Alpha note café 🧪.", "Apply the beta note now.", "Guidance before launch.")
REPORTS = ("ALPHA-FINAL", "BETA-FINAL", "QUEUED-FINAL")


@contextmanager
def inference():
    entered = {key: Event() for key in BRIEFS}
    release = {key: Event() for key in BRIEFS}
    guided = {key: Event() for key in BRIEFS}
    handles = {}
    seen = {}
    foreign_checked = Event()
    beta_terminal = Event()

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
            assert request["stream"] is True and request["model"] == MODEL
            user = [row["content"] for row in request["messages"] if row["role"] == "user"]
            prompt = user[0]
            rounds = seen.setdefault(prompt, [])
            rounds.append(request)
            phase = len(rounds)
            self.send_response(200)
            self.send_header("Content-Type", "text/event-stream")
            self.end_headers()

            def packet(delta, ending=None):
                body = json.dumps({"choices": [{"delta": delta, "finish_reason": ending}]}, ensure_ascii=False)
                self.wfile.write(f"data: {body}\n\n".encode())
                self.wfile.flush()

            def finish(delta, ending="stop"):
                packet(delta, ending)
                self.wfile.write(b"data: [DONE]\n\n")
                self.wfile.flush()

            def tools(*calls):
                finish({"tool_calls": [entry | {"index": index} for index, entry in enumerate(calls)]}, "tool_calls")

            with suppress(BrokenPipeError, ConnectionResetError):
                if prompt in entered:
                    assert not names(request) and PARENT not in json.dumps(request)
                    index = BRIEFS.index(prompt)
                    prefix = f"discarded-draft-{index}"
                    if phase == 1:
                        assert user == [prompt]
                        packet({"content": prefix})
                        entered[prompt].set()
                        if index < 2:
                            assert release[prompt].wait(18)
                        finish({}, "stop")
                    else:
                        assert phase == 2 and user == [prompt, NOTES[index]]
                        assert prefix in json.dumps(request)
                        guided[prompt].set()
                        finish({"content": REPORTS[index]})
                elif prompt == PARENT and phase == 1:
                    tools(*(call(f"start-{index}", "start_agent", agent=AGENT, task=brief) for index, brief in enumerate(BRIEFS)))
                elif prompt == PARENT and phase == 2:
                    assert "send_agent_message" in names(request)
                    handles.update({row["tool_call_id"]: HANDLE.search(row["content"]).group(1) for row in tool_results(request)})
                    assert entered[BRIEFS[0]].wait(7) and entered[BRIEFS[1]].wait(7)
                    assert not entered[BRIEFS[2]].is_set() and foreign_checked.wait(10)
                    tools(call("ambiguous-guide", "send_agent_message", agent=AGENT, message="Rejected by name"),
                          call("bad-flag", "send_agent_message", agent=handles["start-0"], message="Bad flag", interrupt="yes"),
                          call("empty", "send_agent_message", agent=handles["start-0"], message="   "))
                elif prompt == PARENT and phase == 3:
                    results = {row["tool_call_id"]: row["content"] for row in tool_results(request)}
                    assert "More than one Agent" in results["ambiguous-guide"]
                    assert "interrupt must be true or false" in results["bad-flag"]
                    assert "1–12,000 characters" in results["empty"]
                    tools(call("guide-alpha", "send_agent_message", agent=handles["start-0"][:8], message=f" {NOTES[0]} "),
                          call("guide-before-launch", "send_agent_message", agent=handles["start-2"], message=NOTES[2]),
                          call("interrupt-beta", "send_agent_message", agent=handles["start-1"], message=NOTES[1], interrupt=True))
                elif prompt == PARENT and phase == 4:
                    results = {row["tool_call_id"]: row["content"] for row in tool_results(request)}
                    assert all(results[key].startswith("Guidance queued") for key in ("guide-alpha", "guide-before-launch", "interrupt-beta"))
                    assert beta_terminal.wait(9)
                    tools(call("late-guide", "send_agent_message", agent=handles["start-1"], message="Already finished"),
                          call("wait-for-reviews", "wait_for_agents", agents=[handles["start-0"], handles["start-2"]]))
                elif prompt == PARENT and phase == 5:
                    transcript = json.dumps(request)
                    assert "No running Agent in this turn" in transcript
                    assert all(report in transcript for report in REPORTS)
                    assert "discarded-draft-" not in transcript
                    finish({"content": "Private guidance complete."})
                elif prompt == FOREIGN and phase == 1:
                    assert "send_agent_message" not in names(request)
                    tools(call("foreign-guide", "send_agent_message", agent=handles["start-0"], message="Cross-turn rejection.", interrupt=True))
                elif prompt == FOREIGN and phase == 2:
                    [result] = tool_results(request)
                    assert "No running Agent in this turn" in result["content"]
                    assert all(note not in json.dumps(request) for note in NOTES)
                    finish({"content": "Unrelated Chat complete."})
                    foreign_checked.set()
                else:
                    raise AssertionError((prompt, phase))

    with ThreadingHTTPServer(("127.0.0.1", 0), Provider) as server:
        worker = Thread(target=server.serve_forever, daemon=True)
        worker.start()
        try:
            yield f"http://127.0.0.1:{server.server_port}/v1", entered, release, guided, seen, handles, beta_terminal
        finally:
            foreign_checked.set()
            beta_terminal.set()
            for event in release.values():
                event.set()
            server.shutdown()
            worker.join(timeout=5)


def verify(package, room):
    profile = private_dir(room / "profile")
    workspace = private_dir(room / "workspace")
    with inference() as fixture, application(package, room / "server", profile) as (port, _):
        url, entered, release, guided, seen, handles, beta_terminal = fixture
        source = add_source(port, url, MODEL)
        create_agent(port, AGENT, name="Fixture reviewer", brief="Review only the task you are given.")
        create_threads(port, "parent", "foreign")
        for thread in ("parent", "foreign"):
            choose(port, room / "server/exchange", thread, workspace)
        assert bridge(port, "chat:renderer-ready", OWNER, "page-agent")
        parent = Turn(port, source, PARENT, "parent", "parent-reply")
        until(lambda: parent.poll() == "running" and len(handles) == 3 and all(entered[key].is_set() for key in BRIEFS[:2]),
              "two live children and one pending child", timeout=12)

        def row(index):
            return next(item for item in task_rows(profile) if item["id"] == handles[f"start-{index}"])

        assert row(2)["state"] == "queued"
        bridge(port, "agents:sendMessage", OWNER, handles["start-0"], "Outside its Chat.", False, status=422)
        foreign = Turn(port, source, FOREIGN, "foreign", "foreign-reply")
        [attempt] = [item for item in foreign.finish() if item["toolName"] == "send_agent_message"]
        assert attempt["status"] == "failed"
        try:
            until(lambda: parent.poll() == "running" and guided[BRIEFS[1]].is_set(), "the replacement beta generation", timeout=10)
        except AssertionError as error:
            detail = {key: len(rounds) for key, rounds in seen.items()}
            recent = [(event["kind"], event["content"][:300]) for event in parent.events[-10:]]
            raise AssertionError((detail, recent)) from error
        assert not guided[BRIEFS[0]].is_set() and "deliveredGuidance" not in row(0)
        until(lambda: row(1)["state"] == "done", "the interrupted Agent's replacement response", timeout=6)
        beta_terminal.set()
        release[BRIEFS[0]].set()
        release[BRIEFS[1]].set()

        activities = parent.finish()
        assert len(seen[PARENT]) == 5 and all(len(seen[brief]) == 2 for brief in BRIEFS)
        assert not any(report in json.dumps(foreign.events) for report in REPORTS)
        outcomes = {item["callId"]: item["status"] for item in activities if item["toolName"] == "send_agent_message"}
        assert outcomes == {"ambiguous-guide": "failed", "bad-flag": "failed", "empty": "failed", "guide-alpha": "done",
                            "guide-before-launch": "done", "interrupt-beta": "done", "late-guide": "failed"}
        for index, note in enumerate(NOTES):
            stored = row(index)
            assert stored["state"] == "done" and stored["deliveredGuidance"] == note
            assert stored["answer"].strip() == REPORTS[index]
        assert bridge(port, "agents:tasks", OWNER) == []


if __name__ == "__main__":
    parser = ArgumentParser(description=__doc__)
    parser.add_argument("--package", type=Path, required=True)
    options = parser.parse_args()
    with TemporaryDirectory(prefix="antimatter-chat-agent-guidance-") as directory:
        verify(options.package.resolve(strict=True), Path(directory))
    print("Chat Agent guidance preserved exact ownership, queued notes, and interrupt behavior.")
