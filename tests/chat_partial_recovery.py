#!/usr/bin/env python3
"""Verify interrupted native desktop Chat with a disposable streaming provider."""

from argparse import ArgumentParser
from contextlib import contextmanager, suppress
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from tempfile import TemporaryDirectory
from threading import Event, Thread
import json

from agent_tasks import application
from desktop_window_actions import until
from elf_package import bridge
from local_chat import MODEL, add_source, start_payload
from movie_workbench import OWNER
from workspace_bridge import create_threads


PREFIX = "Retained, retained 😀\n"
REASONING = "private reasoning never retained"


@contextmanager
def provider():
    plans = {}
    requests = []

    class Fixture(BaseHTTPRequestHandler):
        protocol_version = "HTTP/1.1"

        def log_message(self, *_):
            pass

        def do_GET(self):
            assert self.path == "/v1/models"
            body = json.dumps({"data": [{"id": MODEL}]}).encode()
            self.send_response(200)
            self.send_header("Content-Type", "application/json")
            self.send_header("Content-Length", str(len(body)))
            self.end_headers()
            self.wfile.write(body)

        def do_POST(self):
            assert self.path == "/v1/chat/completions"
            body = json.loads(self.rfile.read(int(self.headers["Content-Length"])))
            prompt = next(row["content"] for row in reversed(body["messages"]) if row["role"] == "user")
            release, outcome = plans[prompt]
            requests.append((prompt, body))
            self.send_response(200)
            self.send_header("Content-Type", "text/event-stream")
            self.send_header("Connection", "close")
            self.end_headers()
            self.close_connection = True

            def packet(delta, finish=None):
                data = json.dumps({"choices": [{"delta": delta, "finish_reason": finish}]})
                self.wfile.write(f"data: {data}\n\n".encode())
                self.wfile.flush()

            with suppress(BrokenPipeError, ConnectionResetError):
                packet({"reasoning_content": REASONING})
                packet({"content": PREFIX})
                assert release.wait(15), prompt
                if outcome == "complete":
                    packet({"content": "finished"})
                    packet({}, "stop")
                    self.wfile.write(b"data: [DONE]\n\n")
                    self.wfile.flush()

    with ThreadingHTTPServer(("127.0.0.1", 0), Fixture) as server:
        worker = Thread(target=server.serve_forever, daemon=True)
        worker.start()
        try:
            yield f"http://127.0.0.1:{server.server_port}/v1", plans, requests
        finally:
            for release, _ in plans.values():
                release.set()
            server.shutdown()
            worker.join(timeout=4)


def stored_thread(port, thread="primary"):
    saved = bridge(port, "conversations:load")
    return next(item for item in saved["threads"] if item["id"] == thread)


def prepare(port, source, prompt, run_id, thread="primary"):
    saved = bridge(port, "conversations:load")
    messages = next(item for item in saved["threads"] if item["id"] == thread)["messages"]
    user = {"id": run_id + "-user", "role": "user", "content": prompt, "meta": {"createdAt": 123}}
    answer = {"id": run_id, "role": "assistant", "content": "", "meta": {"createdAt": 123, "chunks": 0}}
    messages.extend((user, answer))
    bridge(port, "conversations:save", saved)
    return {**start_payload(source, run_id, prompt), "threadId": thread, "responseMessageId": run_id, "messages": [user]}


class Run:
    def __init__(self, port, source, page, prompt, run_id, thread="primary", *, provider_prompt=None):
        self.port = port
        self.request = prepare(port, source, prompt, run_id, thread)
        if provider_prompt is not None:
            self.request["messages"][-1]["content"] = provider_prompt
        self.token = bridge(port, "chat:stream", self.request, OWNER, page)
        self.cursor = 0
        self.content = ""

    def invoke(self, channel, *args):
        return bridge(self.port, channel, self.token["id"], self.token["receipt"], *args)

    def poll(self):
        update = self.invoke("chat:drain", self.cursor)
        self.cursor = update["cursor"]
        self.content += "".join(event["content"] for event in update["events"] if event["kind"] == "content")
        return update["phase"]

    def partial(self):
        until(lambda: self.poll() == "running" and self.content == PREFIX, "provider prefix", timeout=5)

    def done(self, expected):
        until(lambda: self.poll() == expected, f"{expected} turn", timeout=5)


def verify(bundle, room):
    profile = room / "profile"
    profile.mkdir(mode=0o700)
    with provider() as (url, plans, requests):
        for prompt, kind in (("View reloaded", "complete"), ("User retries", "complete"), ("Stop", "complete"),
                             ("Provider dropped", "lose"), ("Deleted response", "complete"), ("Orderly exit", "complete"),
                             ("Other active", "complete")):
            plans[prompt] = (Event(), kind)
        with application(bundle, room / "server", profile) as (port, _):
            source = add_source(port, url, MODEL)
            create_threads(port, "primary", "other")
            assert bridge(port, "chat:renderer-ready", OWNER, "first-page") is True
            bridge(port, "chat:renderer-ready", "bad-owner", "forged-page", status=403)
            bridge(port, "chat:renderer-close", "bad-owner", "first-page", status=403)
            malformed = {**start_payload(source, "wrong-ids", "View reloaded"), "threadId": "primary", "responseMessageId": "different"}
            bridge(port, "chat:stream", malformed, OWNER, "first-page", status=422)
            assert requests == []

            lost = Run(port, source, "first-page", "View reloaded", "lost")
            lost.partial()
            before = bridge(port, "conversations:load")
            assert stored_thread(port)["messages"][-1]["content"] == ""
            assert bridge(port, "chat:renderer-ready", OWNER, "second-page") is True
            lost.done("cancelled")
            plans["View reloaded"][0].set()
            assert bridge(port, "chat:renderer-close", OWNER, "first-page") is False
            assert bridge(port, "chat:renderer-ready", OWNER, "first-page") is False
            bridge(port, "chat:stream", lost.request, OWNER, "first-page", status=422)
            assert lost.invoke("chat:cancel") is False
            # A last checkpoint from the old page cannot shorten the recovered row.
            bridge(port, "conversations:save", before)
            rows = stored_thread(port)["messages"]
            assert [row["id"] for row in rows] == ["lost-user", "lost"]
            assert rows[-1]["content"] == PREFIX and rows[-1]["meta"]["failed"] is False
            assert rows[-1]["meta"]["finishedAt"] > 123 and "operationalError" not in rows[-1]["meta"]

            retry = Run(port, source, "second-page", "User retries", "retry")
            retry.partial()
            assert bridge(port, "chat:renderer-close", OWNER, "first-page") is False
            plans["User retries"][0].set()
            retry.done("complete")
            # Recovery replaces each exact placeholder once, including a final
            # packet which the old page could not checkpoint.
            assert bridge(port, "chat:renderer-ready", OWNER, "third-page") is True
            rows = stored_thread(port)["messages"]
            assert [row["id"] for row in rows] == ["lost-user", "lost", "retry-user", "retry"]
            assert [row["content"] for row in rows if row["role"] == "assistant"] == [PREFIX, PREFIX + "finished"]
            bridge(port, "chat:stream", retry.request, OWNER, "third-page", status=422)
            assert [name for name, _ in requests].count("User retries") == 1

            stopped = Run(port, source, "third-page", "Stop", "stop")
            stopped.partial()
            assert stopped.invoke("chat:cancel") is True and stopped.invoke("chat:cancel") is False
            stopped.done("cancelled")
            plans["Stop"][0].set()
            assert bridge(port, "chat:renderer-close", OWNER, "third-page") is True
            assert stored_thread(port)["messages"][-1]["content"] == PREFIX
            assert stored_thread(port)["messages"][-1]["meta"]["failed"] is False

            bridge(port, "chat:renderer-ready", OWNER, "fourth-page")
            failed = Run(port, source, "fourth-page", "Provider dropped", "failed")
            failed.partial()
            plans["Provider dropped"][0].set()
            failed.done("failed")
            assert bridge(port, "chat:renderer-ready", OWNER, "fifth-page") is True
            response = stored_thread(port)["messages"][-1]
            assert response["content"] == PREFIX and response["meta"]["failed"] is True
            assert response["meta"]["operationalError"]["kind"] == "operational-error"

            deleted = Run(port, source, "fifth-page", "Deleted response", "deleted")
            deleted.partial()
            snapshot = bridge(port, "conversations:load")
            selected = next(item for item in snapshot["threads"] if item["id"] == "primary")
            selected["messages"].pop()
            bridge(port, "conversations:save", snapshot)
            bridge(port, "chat:renderer-ready", OWNER, "sixth-page")
            deleted.done("cancelled")
            assert not any(row["id"] == "deleted" for row in stored_thread(port)["messages"])

            # Legacy/headless requests use a separate flow and a new desktop
            # document does not take their receipt or cancel their response.
            request = {**start_payload(source, "background", "Other active"), "threadId": "other"}
            background = bridge(port, "chat:stream", request)
            bridge(port, "chat:renderer-ready", OWNER, "last-page")
            active = lambda: bridge(port, "chat:drain", background["id"], background["receipt"], 0)["phase"]
            assert active() == "running"
            plans["Other active"][0].set()
            until(lambda: active() == "complete", "untouched headless turn")

            restart = Run(port, source, "last-page", "Orderly exit", "restart")
            restart.partial()
            assert stored_thread(port)["messages"][-1]["content"] == ""

        with application(bundle, room / "restarted", profile) as (port, _):
            rows = stored_thread(port)["messages"]
            assert rows[-1]["id"] == "restart" and rows[-1]["content"] == PREFIX
            assert rows[-1]["meta"]["failed"] is False
            assert len({row["id"] for row in rows}) == len(rows)
            assert REASONING not in json.dumps(rows)


if __name__ == "__main__":
    parser = ArgumentParser(description=__doc__)
    parser.add_argument("--package", type=Path, required=True)
    args = parser.parse_args()
    with TemporaryDirectory(prefix="antimatter-chat-partial-") as folder:
        verify(args.package.resolve(strict=True), Path(folder))
    print("ELF native Chat retained exact partial text on reload, failure, Stop, and orderly restart with distinct response rows.")
