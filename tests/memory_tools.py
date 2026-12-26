#!/usr/bin/env python3
"""Verify the model Memory loop with a disposable profile and OpenAI Chat fixture."""

import argparse
from contextlib import contextmanager
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
import json
from pathlib import Path
import tempfile
from threading import Thread
import time

from elf_package import packaged_server, private_env
from local_chat import MODEL, add_source, start_payload
from smoke import bridge, serve
from workspace_bridge import create_threads, pick

TOOLS = {"recall", "remember", "forget", "about_user"}


def call(identifier, tool, **arguments):
    return {"id": identifier, "type": "function", "function": {"name": tool, "arguments": json.dumps(arguments)}}


@contextmanager
def provider(scenarios, *, before_response=None, first_user=False):
    requests = {}

    class Source(BaseHTTPRequestHandler):
        def log_message(self, *_args):
            pass

        def send_body(self, body, kind="application/json"):
            payload = body.encode()
            self.send_response(200)
            self.send_header("Content-Type", kind)
            self.send_header("Content-Length", str(len(payload)))
            self.end_headers()
            self.wfile.write(payload)

        def document(self, value):
            self.send_body(json.dumps(value))

        def do_GET(self):
            assert self.path == "/v1/models"
            self.document({"data": [{"id": MODEL, "name": "Memory test model"}]})

        def do_POST(self):
            assert self.path == "/v1/chat/completions"
            body = json.loads(self.rfile.read(int(self.headers["Content-Length"])))
            messages = body["messages"]
            prompts = messages if first_user else reversed(messages)
            name = next(message["content"] for message in prompts if message["role"] == "user")
            seen = requests.setdefault(name, [])
            seen.append(body)
            plan = scenarios[name]
            turn = len(seen) - 1
            if before_response:
                before_response(name, turn)
            if turn >= len(plan):
                self.document({"choices": [{"message": {"content": "Fixture finished."}, "finish_reason": "stop"}]})
                return
            packet = plan[turn]
            if isinstance(packet, str):
                self.send_body(packet, "text/event-stream")
                return
            if isinstance(packet, dict):
                self.document(packet)
                return
            calls = packet
            if turn % 2:
                self.document({"choices": [{"message": {"tool_calls": calls}, "finish_reason": "tool_calls"}]})
                return
            # A valid tool round can split every call's argument string across SSE packets.
            def event(delta, reason=None):
                return "data: " + json.dumps({"choices": [{"delta": delta, "finish_reason": reason}]}) + "\n\n"
            start = []
            end = []
            for index, entry in enumerate(calls):
                function = entry["function"]
                prefix = len(function["arguments"]) // 2
                start.append({"index": index, **entry, "function": {**function, "arguments": function["arguments"][:prefix]}})
                end.append({"index": index, "function": {"arguments": function["arguments"][prefix:]}})
            self.send_body(event({"tool_calls": start}) + event({"tool_calls": end}) + event({}, "tool_calls") + "data: [DONE]\n\n", "text/event-stream")

    with ThreadingHTTPServer(("127.0.0.1", 0), Source) as server:
        worker = Thread(target=server.serve_forever, daemon=True)
        worker.start()
        try:
            yield f"http://127.0.0.1:{server.server_port}/v1", requests
        finally:
            server.shutdown()
            worker.join(timeout=3)


class Turn:
    def __init__(self, port, model, name, thread="primary", mode="ask", tools=True, *, owner=None, invoke_bridge=bridge, wait_seconds=9):
        self.port = port
        self.invoke_bridge = invoke_bridge
        self.wait_seconds = wait_seconds
        self.cursor = 0
        self.events = []
        self.inference_metrics = []
        self.phase = "running"
        payload = start_payload(model, "memory-" + name, name)
        request = {**payload, "threadId": thread, "accessMode": mode, "useTools": tools}
        self.token = self.invoke_bridge(port, "chat:stream", request, *([owner] if owner else []))

    def invoke(self, channel, *extra):
        return self.invoke_bridge(self.port, channel, self.token["id"], self.token["receipt"], *extra)

    def poll_until(self, predicate):
        until = time.monotonic() + self.wait_seconds
        while time.monotonic() < until:
            state = self.invoke("chat:drain", self.cursor)
            self.cursor = state["cursor"]
            self.events.extend(state["events"])
            self.inference_metrics.extend(state.get("inferenceMetrics", []))
            self.phase = state["phase"]
            if predicate(state):
                return state
            if self.phase != "running":
                raise AssertionError(state)
            time.sleep(0.03)
        raise AssertionError(f"Timed out waiting on a Memory turn. Events: {self.events}")

    def activities(self):
        return [json.loads(event["content"]) for event in self.events if event["kind"] == "tool"]

    def approval(self, tool_name):
        def find(_state):
            return any(row["toolName"] == tool_name and row.get("awaitingApproval") for row in self.activities())
        self.poll_until(find)
        return next(row for row in self.activities() if row["toolName"] == tool_name and row.get("awaitingApproval"))

    def finish(self, phase="complete"):
        state = self.poll_until(lambda update: update["phase"] != "running")
        assert self.phase == phase, state
        return state


def names(body):
    return {item["function"]["name"] for item in body.get("tools", [])}


def tool_results(request):
    return [message for message in request["messages"] if message["role"] == "tool"]


def run(root, package=None):
    work = root / "work"
    work.mkdir()
    other = root / "other"
    other.mkdir()
    scenarios = {
        "remember": [[call("save", "remember", name="Plan", content="Model keeps this scoped fact.")],
                     [call("recall", "recall", name="plan")]],
        "read": [[call("read-one", "recall", name="Plan"), call("read-denied", "forget", name="Plan")]],
        "decline": [[call("delete", "forget", name="Plan")]],
        "replace": [[call("replace", "remember", name="PLAN.md", content="Updated scoped fact.")]],
        "profile": [[call("person", "about_user", name="Fixture Ada", pronouns="they/them")]],
        "profile-invalid": [[call("person-invalid", "about_user", about="overwrite manual text")]],
        "cancel": [[call("cancel", "forget", name="Plan")]],
        "move": [[call("move", "forget", name="Plan")]],
        "invalid-thread": [],
        "inert": [],
        "downgrade": [[call("downgrade", "forget", name="Plan")]],
        "disable-pending": [[call("disable-pending", "forget", name="Plan")]],
        "user": [[call("user", "remember", scope="user", name="Preference", content="User note across projects.")]],
        "bad-project": [[call("bad", "remember", name="Wrong tree", content="Not written.")]],
        "credential": [[call("scope-secret", "remember", name="A secret", content="sk-fictional1234567890abcdefghijkl")]],
        "wrong-tool": [[call("other-tool", "unknown", name="Plan")]],
        "truncated": [{"choices": [{"message": {"tool_calls": [call("partial", "forget", name="Plan")]}, "finish_reason": "length"}]}],
        "duplicate": [[call("repeat", "forget", name="Plan"), call("repeat", "forget", name="Plan")]],
        "limit": [[call(f"retry-{index}", "recall", name="Plan")] for index in range(5)],
        "disabled": [],
    }
    profile = root / "profile"
    env = private_env(root / "runtime") | {"ANTIMATTER_STATE_DIR": str(profile)}
    service = packaged_server(package, root, env) if package else serve(profile, env)
    with provider(scenarios) as (url, requests), service as port:
        create_threads(port, "primary", "other", "unconfirmed", "full")
        assert pick(port, str(work), "primary") == str(work)
        assert pick(port, str(work), "full") == str(work)
        assert pick(port, str(other), "other") == str(other)
        stored = bridge(port, "conversations:load")
        next(item for item in stored["threads"] if item["id"] == "full")["accessMode"] = "full"
        bridge(port, "conversations:save", stored)
        bridge(port, "user:set", {"about": "Manual profile text."})
        model = add_source(port, url, MODEL)

        def notes(thread="primary"):
            return bridge(port, "memory:state", {"threadId": thread})["project"]["notes"]

        turn = Turn(port, model, "remember")
        approval = turn.approval("remember")
        assert names(requests["remember"][0]) == TOOLS
        assert notes() == [] and len(requests["remember"]) == 1
        assert bridge(port, "tools:approve", turn.token["id"], "wrong", approval["approvalId"], True) is False
        assert turn.invoke("tools:approve", "wrong-call", True) is False
        assert turn.invoke("tools:approve", approval["approvalId"], True)
        assert turn.invoke("tools:approve", approval["approvalId"], True) is False
        turn.finish()
        assert [item["id"] for item in notes()] == ["plan"]
        assert any(event["kind"] == "memory-changed" for event in turn.events)
        replay = requests["remember"]
        assert len(replay) == 3
        assert [(item["round"], item["metrics"]["phase"]) for item in turn.inference_metrics] == [
            (1, "started"), (1, "streaming"), (1, "complete"),
            (2, "started"), (2, "complete"), (3, "started"), (3, "complete"),
        ], turn.inference_metrics
        assert turn.inference_metrics[1]["metrics"]["firstTokenKind"] == "tool"
        assert all("firstTokenMs" not in item["metrics"] for item in turn.inference_metrics[3:])
        assert replay[1]["messages"][-2]["tool_calls"] == scenarios["remember"][0]
        assert tool_results(replay[1]) == [{"role": "tool", "tool_call_id": "save", "content": "Saved the note in project notes."}]
        assert "Model keeps this scoped fact." in tool_results(replay[2])[-1]["content"]
        assert notes("other") == []

        turn = Turn(port, model, "read", mode="read")
        turn.finish()
        assert names(requests["read"][0]) == {"recall"}
        assert [item["status"] for item in turn.activities()] == ["running", "done", "denied"]
        assert len(notes()) == 1

        turn = Turn(port, model, "decline", mode="full")  # Requested Full cannot override saved Ask.
        approval = turn.approval("forget")
        assert turn.invoke("tools:approve", approval["approvalId"], False)
        turn.finish()
        assert len(notes()) == 1

        turn = Turn(port, model, "replace", thread="full", mode="full")
        turn.finish()
        assert not any(item.get("awaitingApproval") for item in turn.activities())
        assert [(item["id"], item["content"]) for item in notes()] == [("plan", "Updated scoped fact.")]

        turn = Turn(port, model, "profile", thread="full", mode="full")
        turn.finish()
        person = bridge(port, "user:get")
        assert person["name"] == "Fixture Ada" and person["pronouns"] == "they/them" and person["about"] == "Manual profile text."
        Turn(port, model, "profile-invalid", thread="full", mode="full").finish()
        assert bridge(port, "user:get") == person

        turn = Turn(port, model, "cancel")
        approval = turn.approval("forget")
        assert turn.invoke("chat:cancel")
        assert turn.invoke("tools:approve", approval["approvalId"], True) is False
        turn.finish("cancelled")
        assert turn.activities()[-1]["status"] == "failed" and not turn.activities()[-1]["awaitingApproval"]

        turn = Turn(port, model, "downgrade")
        approval = turn.approval("forget")
        assert turn.invoke("chat:access", "read")
        assert turn.invoke("tools:approve", approval["approvalId"], True) is False
        turn.finish()
        assert names(requests["downgrade"][1]) == {"recall"}

        turn = Turn(port, model, "disable-pending")
        approval = turn.approval("forget")
        bridge(port, "memory:settings", {"enabled": False})
        assert turn.invoke("tools:approve", approval["approvalId"], True)
        turn.finish()
        assert turn.activities()[-1]["status"] == "denied" and len(notes()) == 1
        assert not names(requests["disable-pending"][1])
        bridge(port, "memory:settings", {"enabled": True})

        turn = Turn(port, model, "move")
        approval = turn.approval("forget")
        work.rename(root / "moved")
        work.mkdir()
        assert turn.invoke("tools:approve", approval["approvalId"], True)
        turn.finish()
        assert "changed" in tool_results(requests["move"][1])[-1]["content"]
        work.rmdir()
        (root / "moved").rename(work)
        assert len(notes()) == 1

        turn = Turn(port, model, "user", thread="unconfirmed")
        assert turn.invoke("tools:approve", turn.approval("remember")["approvalId"], True)
        turn.finish()
        assert bridge(port, "memory:state", {})["user"]["notes"][0]["name"] == "Preference"

        turn = Turn(port, model, "bad-project", thread="unconfirmed")
        assert turn.invoke("tools:approve", turn.approval("remember")["approvalId"], True)
        turn.finish()
        assert "Confirm" in tool_results(requests["bad-project"][1])[-1]["content"]
        assert len(notes()) == 1

        for rejected in ("credential", "wrong-tool"):
            turn = Turn(port, model, rejected, thread="full", mode="full")
            turn.finish()
            assert all("sk-fictional" not in json.dumps(item) for item in turn.activities())
            assert [item["status"] for item in turn.activities()] == ["failed"]

        for failed in ("truncated", "duplicate", "limit"):
            Turn(port, model, failed, thread="full", mode="full").finish("failed")
        assert len(requests["limit"]) == 5
        assert len(notes()) == 1
        Turn(port, model, "inert", tools=False).finish()
        Turn(port, model, "invalid-thread", thread="missing").finish()
        bridge(port, "memory:settings", {"enabled": False})
        Turn(port, model, "disabled", thread="full", mode="full").finish()
        assert all(not names(requests[item][0]) for item in ("inert", "invalid-thread", "disabled"))


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--package", type=Path, help="Test a relocated standalone ELF bundle.")
    options = parser.parse_args()
    package = options.package.resolve() if options.package else None
    with tempfile.TemporaryDirectory(prefix="antimatter-memory-tools-") as temporary:
        run(Path(temporary), package)
    print("Model Memory approvals, live access, scoped writes and OpenAI Chat tool rounds passed")
