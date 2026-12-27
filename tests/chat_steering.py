#!/usr/bin/env python3
"""Exercise native typed steering with private streaming model fixtures."""

from argparse import ArgumentParser
from contextlib import contextmanager, suppress
from dataclasses import dataclass, field
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from tempfile import TemporaryDirectory
from threading import Event, Thread
import json
from ssl import SSLEOFError
import time

from agent_tasks import application
from assistant_setup import DEFAULT_IDENTITY
from chat_partial_recovery import prepare, stored_thread
from desktop_window_actions import until
from elf_package import bridge
from hosted_chat import tls_server
from image_preview import choose
from local_chat import MODEL, add_source
from memory_tools import call
from movie_workbench import OWNER
from workspace_bridge import create_threads


@dataclass
class Reply:
    text: str
    tool: str = ""
    release: Event = field(default_factory=Event)
    before_text: Event | None = None
    reasoning: str = ""
    reported_model: str = ""
    follow_on_tool: str = ""

    @classmethod
    def ready(cls, text, tool=""):
        plan = cls(text, tool)
        plan.release.set()
        return plan


def contents(message):
    content = message["content"]
    return content if isinstance(content, str) else "\n".join(row["text"] for row in content if row["type"] == "text")


@contextmanager
def fixture(plans, certificate=None, *, hold_timeout=20):
    seen = {}

    class Source(BaseHTTPRequestHandler):
        protocol_version = "HTTP/1.1"

        def log_message(self, *_):
            pass

        def do_GET(self):
            body = json.dumps({"data": [{"id": MODEL}]}).encode()
            self.send_response(200)
            self.send_header("Content-Type", "application/json")
            self.send_header("Content-Length", str(len(body)))
            self.end_headers()
            self.wfile.write(body)

        def do_POST(self):
            request = json.loads(self.rfile.read(int(self.headers["Content-Length"])))
            messages = request.get("messages", request.get("input"))
            first = next(row for row in messages if row.get("role") == "user")
            case = contents(first).split("\n", 1)[0]
            rounds = seen.setdefault(case, [])
            reply = plans[case][len(rounds)]
            rounds.append(request)
            self.send_response(200)
            self.send_header("Content-Type", "text/event-stream")
            self.send_header("Connection", "close")
            self.end_headers()
            self.close_connection = True

            def events(*rows):
                self.wfile.write(b"".join(b"data: " + json.dumps(row).encode() + b"\n\n" for row in rows))
                self.wfile.flush()

            with suppress(BrokenPipeError, ConnectionResetError, SSLEOFError):
                if reply.before_text is not None:
                    assert reply.before_text.wait(hold_timeout)
                if self.path == "/v1/responses":
                    assert self.headers.get("Authorization") == "Bearer private-steer-fixture"
                    events({"type": "response.output_text.delta", "delta": reply.text})
                    assert reply.release.wait(hold_timeout)
                    events({"type": "response.completed", "response": {"status": "completed", "output": [
                        {"type": "message", "role": "assistant", "content": [{"type": "output_text", "text": reply.text}]},
                    ]}})
                elif self.path == "/v1/messages":
                    assert self.headers.get("x-api-key") == "private-steer-fixture"
                    events({"type": "message_start", "message": {"type": "message", "role": "assistant"}},
                           {"type": "content_block_start", "index": 0, "content_block": {"type": "text", "text": ""}},
                           {"type": "content_block_delta", "index": 0, "delta": {"type": "text_delta", "text": reply.text}})
                    assert reply.release.wait(hold_timeout)
                    events({"type": "content_block_stop", "index": 0}, {"type": "message_delta", "delta": {"stop_reason": "end_turn"}},
                           {"type": "message_stop"})
                else:
                    assert self.path == "/v1/chat/completions"
                    if reply.reasoning:
                        events({"choices": [{"delta": {"reasoning_content": reply.reasoning}, "finish_reason": None}]})
                    packet = {"choices": [{"delta": {"content": reply.text}, "finish_reason": None}]}
                    if reply.reported_model:
                        packet["model"] = reply.reported_model
                    events(packet)
                    if reply.tool:
                        requested = [{"index": index, **call(tool, "remember", name=tool, content="fixture only")}
                                     for index, tool in enumerate(filter(None, (reply.tool, reply.follow_on_tool)))]
                        events({"choices": [{"delta": {"tool_calls": requested}, "finish_reason": None}]})
                    assert reply.release.wait(hold_timeout)
                    reason = "tool_calls" if reply.tool else "stop"
                    events({"choices": [{"delta": {}, "finish_reason": reason}]})
                    self.wfile.write(b"data: [DONE]\n\n")
                    self.wfile.flush()

    if certificate is not None:
        server_context = tls_server(certificate, Source)
    else:
        @contextmanager
        def server_context_factory():
            with ThreadingHTTPServer(("127.0.0.1", 0), Source) as server:
                worker = Thread(target=server.serve_forever, daemon=True)
                worker.start()
                try:
                    yield server.server_port, []
                finally:
                    server.shutdown()
                    worker.join(timeout=4)
        server_context = server_context_factory()

    with server_context as (port, _):
        try:
            yield (f"https://localhost:{port}/v1" if certificate is not None else f"http://127.0.0.1:{port}/v1"), seen
        finally:
            for rounds in plans.values():
                for reply in rounds:
                    reply.release.set()
                    if reply.before_text is not None:
                        reply.before_text.set()


class Turn:
    def __init__(self, port, source, prompt, *, tools=True):
        self.port = port
        payload = prepare(port, source, prompt, prompt.lower().replace(" ", "-"))
        self.token = bridge(port, "chat:stream", {**payload, "useTools": tools}, OWNER, "page")
        self.cursor = 0
        self.events = []
        self.metrics = []

    def invoke(self, channel, *args):
        return bridge(self.port, channel, self.token["id"], self.token["receipt"], *args)

    def poll(self):
        update = self.invoke("chat:drain", self.cursor)
        self.cursor = update["cursor"]
        self.events.extend(update["events"])
        self.metrics.extend(update.get("inferenceMetrics", []))
        assert update["phase"] != "failed", update
        return update["phase"]

    def events_of(self, kind):
        return [event["content"] for event in self.events if event["kind"] == kind]

    def partial(self, text):
        until(lambda: self.poll() == "running" and "".join(self.events_of("content")) == text, "first response text", timeout=5)

    def finish(self, text, *notes):
        until(lambda: self.poll() == "complete", "steered completion", timeout=5)
        assert "".join(self.events_of("content")) == text and self.events_of("steered") == list(notes)
        assert self.invoke("chat:steer", "Too late", False) is False


def verify(bundle, room):
    profile = room / "profile"
    profile.mkdir(mode=0o700)
    root = room / "workspace"
    root.mkdir()
    waiting = Reply.ready("Waiting for tool.", "approval")
    waiting.follow_on_tool = "skipped-second"
    plans = {
        "Queue": [Reply("First."), Reply.ready("Answered.")],
        "Cancel": [Reply("Unchanged."),],
        "Requeued": [Reply("Before."), Reply("After.")],
        "Interrupt": [Reply("Keep the start.\n", "discarded"), Reply.ready("After cut.")],
        "Before tools": [Reply("Before requesting a tool.", "unqueued"), Reply.ready("Read the new plan.")],
        "Approval": [waiting, Reply.ready("Read the correction.")],
        "After approval": [Reply.ready("Waiting for permission.", "queued-approval"), Reply.ready("Read the follow-up.")],
        "Tight window": [Reply("Before note."), Reply.ready("After note.")],
    }
    with fixture(plans) as (url, seen), application(bundle, room / "server", profile) as (port, _):
        source = add_source(port, url, MODEL)
        create_threads(port, "primary")
        choose(port, room / "server/exchange", "primary", root)
        assert bridge(port, "chat:renderer-ready", OWNER, "page")

        queued = Turn(port, source, "Queue", tools=False)
        queued.partial("First.")
        assert bridge(port, "chat:steer", queued.token["id"], "wrong-receipt", "Ignored", True) is False
        assert queued.invoke("chat:steer", "   ", False) is False
        assert queued.invoke("chat:steer", "x" * 65537, False) is False
        assert queued.invoke("chat:steer", "💫" * 16385, False) is False
        assert queued.invoke("chat:steer", "Initial note", False)
        accepted, = stored_thread(port)["messages"][-1]["meta"]["typedGuidance"]
        assert accepted["text"] == "Initial note" and accepted["status"] == "queued"
        assert accepted["contentOffset"] == len("First.") and accepted["at"] > 0
        assert queued.invoke("chat:steer", " Revised note. ", False)
        time.sleep(0.1)
        assert queued.poll() == "running" and len(seen["Queue"]) == 1 and not queued.events_of("steered")
        replaced, revised = stored_thread(port)["messages"][-1]["meta"]["typedGuidance"]
        assert replaced == {**accepted, "status": "replaced"}
        assert revised["status"] == "queued" and revised["text"] == "Revised note."
        assert revised["id"] != accepted["id"]
        # A button on a superseded bubble must not affect the new instruction.
        assert queued.invoke("chat:steer-cancel", accepted["id"]) is False
        assert queued.invoke("chat:steer", accepted["text"], True, accepted["id"]) is False
        assert queued.invoke("chat:steer", accepted["text"], True, revised["id"]) is False
        assert stored_thread(port)["messages"][-1]["meta"]["typedGuidance"] == [replaced, revised]
        assert queued.invoke("chat:steer", "Revised note.", False)
        assert stored_thread(port)["messages"][-1]["meta"]["typedGuidance"] == [replaced, revised]
        plans["Queue"][0].release.set()
        queued.finish("First.\n\nAnswered.", "Revised note.")
        delivered = {**revised, "status": "delivered"}
        assert list(map(json.loads, queued.events_of("typed-guidance"))) == [[accepted], [replaced, revised], [delivered]]
        assert stored_thread(port)["messages"][-1]["meta"]["typedGuidance"] == [replaced, delivered]
        assert [(m["role"], m["content"]) for m in seen["Queue"][1]["messages"]] == [
            ("system", DEFAULT_IDENTITY), ("user", "Queue"), ("assistant", "First."), ("user", "Revised note."),
        ]
        assert [entry["round"] for entry in queued.metrics if entry["metrics"]["phase"] == "started"] == [1, 2]

        cancelled = Turn(port, source, "Cancel", tools=False)
        cancelled.partial("Unchanged.")
        assert cancelled.invoke("chat:steer", "Don't deliver", False) and cancelled.invoke("chat:steer-cancel")
        assert not cancelled.invoke("chat:steer-cancel")
        discarded, = stored_thread(port)["messages"][-1]["meta"]["typedGuidance"]
        assert discarded["text"] == "Don't deliver" and discarded["status"] == "cancelled"
        plans["Cancel"][0].release.set()
        cancelled.finish("Unchanged.")
        assert len(seen["Cancel"]) == 1

        # A freshly queued copy of the same text has its own identity. A late
        # Send or Cancel from the first copy must not touch the second copy.
        requeued = Turn(port, source, "Requeued", tools=False)
        requeued.partial("Before.")
        note = "Use this direction again."
        assert requeued.invoke("chat:steer", note, False)
        first, = stored_thread(port)["messages"][-1]["meta"]["typedGuidance"]
        assert requeued.invoke("chat:steer-cancel", first["id"])
        assert requeued.invoke("chat:steer", note, False)
        removed, second = stored_thread(port)["messages"][-1]["meta"]["typedGuidance"]
        assert removed == {**first, "status": "cancelled"}
        assert second["id"] != first["id"] and second["text"] == note and second["status"] == "queued"
        assert requeued.invoke("chat:steer-cancel", first["id"]) is False
        assert requeued.invoke("chat:steer", note, True, first["id"]) is False
        assert stored_thread(port)["messages"][-1]["meta"]["typedGuidance"] == [removed, second]
        assert requeued.invoke("chat:steer", f"  {note}  ", True, second["id"])
        requeued.partial("Before.\n\nAfter.")
        assert not plans["Requeued"][0].release.is_set()
        assert requeued.invoke("chat:steer-cancel", second["id"]) is False
        assert requeued.invoke("chat:steer", note, True, second["id"]) is False
        plans["Requeued"][0].release.set()
        plans["Requeued"][1].release.set()
        requeued.finish("Before.\n\nAfter.", note)
        delivered = {**second, "status": "delivered"}
        assert stored_thread(port)["messages"][-1]["meta"]["typedGuidance"] == [removed, delivered]
        assert list(map(json.loads, requeued.events_of("typed-guidance"))) == [[first], [removed], [second], [delivered]]
        assert len(seen["Requeued"]) == 2 and seen["Requeued"][1]["messages"][-1] == {"role": "user", "content": note}

        abrupt = Turn(port, source, "Interrupt")
        abrupt.partial("Keep the start.\n")
        assert abrupt.invoke("chat:steer", "Cut here.", True)
        abrupt.finish("Keep the start.\n\nAfter cut.", "Cut here.")
        assert not plans["Interrupt"][0].release.is_set(), "the old response had to be interrupted"
        plans["Interrupt"][0].release.set()
        assert "discarded" not in json.dumps(seen["Interrupt"][1]) and not abrupt.events_of("tool")
        assert seen["Interrupt"][1]["messages"][-2:] == [
            {"role": "assistant", "content": "Keep the start.\n"}, {"role": "user", "content": "Cut here."},
        ]

        before_tools = Turn(port, source, "Before tools")
        before_tools.partial("Before requesting a tool.")
        assert before_tools.invoke("chat:steer", "Change the plan.", False)
        plans["Before tools"][0].release.set()
        before_tools.finish("Before requesting a tool.\n\nRead the new plan.", "Change the plan.")
        assert not before_tools.events_of("tool")
        assert seen["Before tools"][1]["messages"][-2:] == [
            {"role": "assistant", "content": "Before requesting a tool."},
            {"role": "user", "content": "Change the plan."},
        ]

        def pending(turn):
            turn.poll()
            return next((row for row in map(json.loads, turn.events_of("tool")) if row.get("awaitingApproval")), None)

        approval = Turn(port, source, "Approval")
        request = until(lambda: pending(approval), "Memory approval")
        assert approval.invoke("chat:steer", "Withdraw the approval.", True)
        assert approval.invoke("tools:approve", request["approvalId"], True) is False
        approval.finish("Waiting for tool.\n\nRead the correction.", "Withdraw the approval.")
        model = seen["Approval"][1]["messages"]
        assert model[-1] == {"role": "user", "content": "Withdraw the approval."}
        assert [(row["tool_call_id"], row["content"]) for row in model if row["role"] == "tool"] == [
            ("approval", "Steered while waiting for approval. Nothing ran."),
            ("skipped-second", "Skipped before execution to take new user guidance."),
        ]
        assert [row["status"] for row in map(json.loads, approval.events_of("tool"))] == ["pending", "failed"]

        deferred = Turn(port, source, "After approval")
        request = until(lambda: pending(deferred), "Deferred Memory approval")
        assert deferred.invoke("chat:steer", "Take this after the approval.", False)
        time.sleep(0.1)
        assert deferred.poll() == "running" and len(seen["After approval"]) == 1 and not deferred.events_of("steered")
        assert deferred.invoke("tools:approve", request["approvalId"], False)
        deferred.finish("Waiting for permission.\n\nRead the follow-up.", "Take this after the approval.")
        assert bridge(port, "memory:state", {"threadId": "primary"})["project"]["notes"] == []

        # The workspace tool catalogue exhausts this small prompt budget. The
        # interrupted answer still belongs with the correction on the next call.
        bridge(port, "model-workloads:setDefaultSettings", source["id"], MODEL, {"contextTokens": 4096, "compaction": "drop"})
        tight = Turn(port, source, "Tight window")
        tight.partial("Before note.")
        assert tight.invoke("chat:steer", "Use the corrected direction.", True)
        tight.finish("Before note.\n\nAfter note.", "Use the corrected direction.")
        assert seen["Tight window"][1]["messages"][-2:] == [
            {"role": "assistant", "content": "Before note."},
            {"role": "user", "content": "Use the corrected direction."},
        ]


def verify_https(bundle, room):
    room.mkdir()
    profile = room / "profile"
    profile.mkdir(mode=0o700)
    quiet = Reply("Never visible.", before_text=Event())
    plans = {"Responses": [Reply("Responses prefix."), Reply.ready("Responses answer.")],
             "Messages": [Reply("Messages prefix."), Reply.ready("Messages answer.")],
             "Quiet": [quiet, Reply.ready("Model followed after waiting.")]}
    with fixture(plans, room) as (url, seen), application(bundle, room / "server", profile, extra_env={"ANTIMATTER_CA_FILE": str(room / "root.pem")}) as (port, _):
        create_threads(port, "primary")
        assert bridge(port, "chat:renderer-ready", OWNER, "page")
        for name, provider, protocol, key in (("Responses", "openai", "openai-responses", "input"),
                                                ("Messages", "anthropic", "anthropic-messages", "messages")):
            source = bridge(port, "providers:add", {"id": provider, "name": name, "baseUrl": url, "kind": provider, "protocol": protocol,
                           "apiKey": "private-steer-fixture", "models": [{"id": MODEL, "name": MODEL}], "supportsStreaming": True})
            turn = Turn(port, source, name, tools=False)
            turn.partial(f"{name} prefix.")
            assert turn.invoke("chat:steer", f"New {name} note.", True)
            turn.finish(f"{name} prefix.\n\n{name} answer.", f"New {name} note.")
            expected = [("user", name), ("assistant", f"{name} prefix."), ("user", f"New {name} note.")]
            if protocol == "anthropic-messages":
                assert seen[name][1]["system"] == DEFAULT_IDENTITY
            else:
                expected.insert(0, ("system", DEFAULT_IDENTITY))
            assert [(item["role"], contents(item)) for item in seen[name][1][key]] == expected
        silent = Turn(port, source, "Quiet", tools=False)
        until(lambda: len(seen.get("Quiet", [])) == 1, "Messages waiting for its first output")
        assert silent.poll() == "running" and not silent.events_of("content")
        assert silent.invoke("chat:steer", "No need to wait.", True)
        silent.finish("Model followed after waiting.", "No need to wait.")
        assert seen["Quiet"][1]["messages"] == [{"role": "user", "content": [
            {"type": "text", "text": "Quiet"}, {"type": "text", "text": "No need to wait."},
        ]}]


if __name__ == "__main__":
    parser = ArgumentParser(description=__doc__)
    parser.add_argument("--package", type=Path, required=True)
    args = parser.parse_args()
    package = args.package.resolve(strict=True)
    with TemporaryDirectory(prefix="antimatter-chat-steering-") as folder:
        verify(package, Path(folder))
        verify_https(package, Path(folder) / "tls")
    print("ELF typed Chat steering verified queue, edit, cancel, interruption, tool approval boundaries and all three provider protocols.")
