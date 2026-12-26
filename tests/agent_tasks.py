#!/usr/bin/env python3
"""Exercise manual Agent tasks with isolated, synthetic model providers."""

from argparse import ArgumentParser
from contextlib import contextmanager, suppress
from http.client import HTTPException
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
import json
from pathlib import Path
import signal
from ssl import SSLEOFError
import stat
from tempfile import TemporaryDirectory
from threading import Event, Thread
import time

from desktop_window_actions import reject, until
from elf_package import bridge, launch, private_env, request, require_port_closed, unused_port
from movie_media import private_dir, put_private
from movie_workbench import OWNER
from hosted_chat import tls_server


@contextmanager
def provider(model, *, optional_progress=False, extra_models=(), certificates=None, authorization=None):
    submitted = []
    releases = {prompt: Event() for prompt in ("Hold first", "Hold through crash", "Hold through shutdown")}

    class Synthetic(BaseHTTPRequestHandler):
        protocol_version = "HTTP/1.1"

        def log_message(self, *_):
            pass

        def do_POST(self):
            assert self.path == "/v1/chat/completions" and self.headers.get("Authorization") == authorization
            payload = json.loads(self.rfile.read(int(self.headers["Content-Length"])))
            submitted.append(payload)
            requested_model = payload["model"]
            assert requested_model in (model, *extra_models) and payload["stream"]
            allowed = {"model", "stream", "messages", "max_tokens"}
            if optional_progress and "tools" in payload:
                assert [tool["function"]["name"] for tool in payload["tools"]] == ["report_progress"]
                allowed.add("tools")
            assert set(payload) <= allowed
            prompt = next(message["content"] for message in reversed(payload["messages"]) if message["role"] == "user")
            if prompt == "Unsolicited tool":
                output = {"choices": [{"message": {"tool_calls": [{"id": "fixture", "type": "function",
                          "function": {"name": "synthetic_fixture", "arguments": "{}"}}]}, "finish_reason": "tool_calls"}]}
                body = json.dumps(output).encode()
                self.send_response(200)
                self.send_header("Content-Type", "application/json")
                self.send_header("Content-Length", len(body))
                self.end_headers()
                self.wfile.write(body)
                return

            self.send_response(200)
            self.send_header("Content-Type", "text/event-stream")
            self.send_header("Connection", "close")
            self.end_headers()
            self.close_connection = True

            def packet(content, reason=None):
                value = {"choices": [{"delta": {"content": content}, "finish_reason": reason}]}
                self.wfile.write(("data: " + json.dumps(value) + "\n\n").encode())
                self.wfile.flush()

            with suppress(BrokenPipeError, ConnectionResetError, SSLEOFError):
                packet(f"{requested_model} started. ")
                if prompt in releases and not releases[prompt].wait(20):
                    return
                packet("Synthetic report.", "stop")
                self.wfile.write(b"data: [DONE]\n\n")

    if certificates is not None:
        with tls_server(certificates, Synthetic) as (port, _):
            try:
                yield f"https://localhost:{port}/v1", submitted, releases
            finally:
                for release in releases.values():
                    release.set()
        return

    with ThreadingHTTPServer(("127.0.0.1", 0), Synthetic) as server:
        thread = Thread(target=server.serve_forever, daemon=True)
        thread.start()
        try:
            yield f"http://127.0.0.1:{server.server_port}/v1", submitted, releases
        finally:
            for release in releases.values():
                release.set()
            server.shutdown()
            thread.join(timeout=5)


@contextmanager
def application(package, directory, profile, *, extra_env=None):
    private_dir(directory)
    exchange = private_dir(directory / "exchange")
    session = private_dir(directory / "session")
    put_private(exchange / "window-authority", OWNER.encode())
    port = unused_port()
    marker = "synthetic-agent-task-server"
    program = package / "share/antimatter"
    env = private_env(directory / "runtime") | {
        "ANTIMATTER_STATE_DIR": str(profile), "ANTIMATTER_FOLDER_EXCHANGE": str(exchange),
        "ANTIMATTER_SESSION_DIR": str(session), "ANTIMATTER_PORT": str(port),
        "ANTIMATTER_READY_TOKEN": marker, "ANTIMATTER_RENDERER_DIR": str(program / "renderer"),
    } | (extra_env or {})
    with launch([package / "bin/nilinterpreter", "--no-ai", "--memory-mode=safe", program / "server.nil"], directory, env) as (process, _):
        def ready():
            assert process.poll() is None
            with suppress(OSError, HTTPException):
                return request(port, "GET", "/healthz", timeout=0.25) == (200, marker.encode())
            return False

        until(ready, "Agent task server readiness", timeout=60)
        try:
            yield port, process
        finally:
            if process.poll() is None:
                (session / "server-stop").touch()
                assert process.wait(timeout=6) == 0
            require_port_closed(port)


def add_provider(port, name, model, url):
    saved = bridge(port, "providers:add", {
        "id": name, "name": name, "baseUrl": url, "apiKey": "", "kind": "openai-compatible",
        "protocol": "openai-chat", "models": [{"id": model, "name": model}], "supportsStreaming": True,
    })
    assert saved["id"] == name
    return saved["id"]


def create_agent(port, agent_id, *, brief="Return a short fixture report.", **extra):
    return bridge(port, "agents:save", OWNER, {
        "id": agent_id, "name": agent_id, "prompt": brief, "access": "full",
        "tools": ["synthetic_fixture"], **extra,
    })


def dispatch(port, agent, prompt, source=None, model=None):
    choice = {"providerId": source, "modelId": model} if source and model else None
    result = bridge(port, "agents:dispatch", OWNER, {"agentId": agent, "prompt": prompt, "title": prompt, "source": "manual"}, choice)
    assert result["state"] == "queued" and result["workspace"] is None and result["schedule"] is None
    assert "answer" not in result and "receipt" not in result
    return result["id"]


def find_task(port, identity):
    return next(row for row in bridge(port, "agents:tasks", OWNER) if row["id"] == identity)


def wait_for(port, identity, state):
    return until(lambda: (row if (row := find_task(port, identity))["state"] == state else None), f"{identity} to reach {state}", timeout=12)


def transcript(port, identity):
    return bridge(port, "agents:session", OWNER, identity)["transcript"]["content"]


def verify(package, root):
    profile = private_dir(root / "profile")
    tasks = profile / "tasks.json"
    with (provider("primary-fixture") as (first_url, first_calls, first_release),
          provider("other-fixture") as (second_url, second_calls, second_release)):
        with application(package, root / "first", profile) as (port, process):
            first = add_provider(port, "first-source", "primary-fixture", first_url)
            second = add_provider(port, "other-source", "other-fixture", second_url)
            create_agent(port, "pinned-agent", provider=first, model="primary-fixture")
            inherited = create_agent(port, "choice-agent", brief="Original standing brief. Ω")
            reject(port, "agents:tasks", 403)
            reject(port, "agents:session", 403, "_" * 48, "fixture")
            untrusted = {"agentId": "pinned-agent", "prompt": "Rejected"}
            reject(port, "agents:dispatch", 403, "_" * 48, untrusted, None)
            reject(port, "agents:dispatch", 422, OWNER, untrusted | {"workspace": "/tmp"}, None)
            reject(port, "agents:dispatch", 422, OWNER, untrusted | {"spec": {"kind": "interval", "minutes": 1}}, None)
            reject(port, "agents:dispatch", 422, OWNER, untrusted | {"source": "router"}, None)
            assert not first_calls and not second_calls and not tasks.exists()

            active = dispatch(port, "pinned-agent", "Hold first", second, "other-fixture")
            wait_for(port, active, "running")
            until(lambda: transcript(port, active) == "primary-fixture started. ", "partial streamed reply")
            reject(port, "agents:removeTask", 422, OWNER, active)
            skipped = dispatch(port, "pinned-agent", "Cancel queued")
            complete = dispatch(port, "choice-agent", "Complete in the other source", second, "other-fixture")
            assert not second_calls
            bridge(port, "model:set", first, "primary-fixture")
            bridge(port, "agents:save", OWNER, inherited | {"prompt": "Edited after enqueue."})
            bridge(port, "agents:cancelTask", OWNER, skipped)
            wait_for(port, skipped, "cancelled")
            bridge(port, "agents:cancelTask", OWNER, active)
            wait_for(port, active, "cancelled")
            first_release["Hold first"].set()
            assert transcript(port, active) == "primary-fixture started. "
            row = wait_for(port, complete, "done")
            assert row["providerId"] == second and row["model"] == "other-fixture" and row["summary"] == "1 round, 0 tool calls"
            assert transcript(port, complete) == "other-fixture started. Synthetic report."
            assert [item["messages"][-1]["content"] for item in first_calls] == ["Hold first"]
            assert second_calls[0]["messages"] == [
                {"role": "system", "content": "Original standing brief. Ω"},
                {"role": "user", "content": "Complete in the other source"},
            ]
            bad = dispatch(port, "pinned-agent", "Unsolicited tool")
            declined = wait_for(port, bad, "failed")
            assert "tool call" in declined["error"].lower() and not transcript(port, bad)
            assert set(first_calls[-1]) == {"model", "stream", "messages", "max_tokens"}

            interrupted = dispatch(port, "pinned-agent", "Hold through crash")
            until(lambda: transcript(port, interrupted).startswith("primary-fixture started"), "interrupted stream requested")
            abandoned = dispatch(port, "pinned-agent", "Pending untouched after crash")
            process.kill()
            assert process.wait(timeout=6) == -signal.SIGKILL
        first_release["Hold through crash"].set()

        observed = len(first_calls), len(second_calls)
        with application(package, root / "second", profile) as (port, _):
            wait_for(port, interrupted, "failed")
            assert "stopped during" in find_task(port, interrupted)["error"]
            wait_for(port, abandoned, "cancelled")
            assert transcript(port, complete) == "other-fixture started. Synthetic report."
            assert (len(first_calls), len(second_calls)) == observed
            assert bridge(port, "agents:counts", OWNER) == {"queued": 0, "running": 0, "done": 1, "failed": 2, "cancelled": 3}
            assert bridge(port, "agents:session", OWNER, "unlisted") is None
            assert not bridge(port, "agents:activity", OWNER)["active"]
            shutdown = dispatch(port, "choice-agent", "Hold through shutdown", second, "other-fixture")
            until(lambda: transcript(port, shutdown).startswith("other-fixture started"), "shutdown stream requested")
        second_release["Hold through shutdown"].set()

        assert stat.S_IMODE(tasks.stat().st_mode) == 0o600
        saved = json.loads(tasks.read_bytes())
        assert saved["version"] == 2 and all("receipt" not in row and "credential" not in row for row in saved["tasks"])
        observed = len(first_calls), len(second_calls)
        with application(package, root / "third", profile) as (port, _):
            wait_for(port, shutdown, "cancelled")
            assert transcript(port, shutdown) == "other-fixture started. "
            bridge(port, "agents:removeTask", OWNER, complete)
            assert bridge(port, "agents:session", OWNER, complete) is None
            assert (len(first_calls), len(second_calls)) == observed


if __name__ == "__main__":
    parser = ArgumentParser(description=__doc__)
    parser.add_argument("--package", type=Path, required=True)
    options = parser.parse_args()
    with TemporaryDirectory(prefix="antimatter-agent-tasks-") as scratch:
        verify(options.package.resolve(strict=True), Path(scratch))
    print("Packaged manual Agent tasks verified source pinning, queueing, streaming, cancellation, restart without replay, and private transcripts.")
