#!/usr/bin/env python3
"""Verify packaged Vulkan compatibility Chat with synthetic owned and foreign listeners."""

from argparse import ArgumentParser
from contextlib import contextmanager
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
import json
import os
from pathlib import Path
import signal
import sys
from tempfile import TemporaryDirectory
from threading import Thread

from agent_tasks import application
from chat_partial_recovery import prepare, stored_thread
from elf_package import HOST, bridge, request, require_port_closed, unused_port
from inference_servers import SERVER as BEHOLDD, add, control as control_beholdd, fixture_installation
from llama_vulkan import FIXTURE, ID, MODEL, control
from local_chat import start_payload, wait_for_update
from movie_media import private_dir
from movie_workbench import OWNER
from orchestrator_execution import wait
from workspace_bridge import create_threads


CHAT_HANDLER = r"""
    def do_POST(self):
        from contextlib import suppress
        from select import select

        authorized = self.headers.get('Authorization') == 'Bearer ' + key
        encoded = self.rfile.read(int(self.headers['Content-Length']))
        body = json.loads(encoded)
        assert key.encode() not in encoded and body['model'] == 'qwen3-coder-30b'
        assert body['stream'] is True
        prompt = next(row['content'] for row in reversed(body['messages']) if row['role'] == 'user')
        fields = ('reasoning_budget_tokens', 'reasoning_budget', 'reasoning_effort', 'chat_template_kwargs', 'thinking')
        thinking = {name: body[name] for name in fields if name in body}
        with Path(f'chat-{pid}').open('a') as output:
            output.write(json.dumps({'prompt': prompt, 'authorized': authorized, 'path': self.path, 'thinking': thinking}) + '\n')
        if not authorized or self.path != '/v1/chat/completions':
            self.send_error(401)
            return
        self.send_response(200)
        self.send_header('Content-Type', 'text/event-stream')
        self.send_header('Connection', 'close')
        self.end_headers()

        def emit(delta, reason=None):
            packet = {'choices': [{'delta': delta, 'finish_reason': reason}]}
            self.wfile.write(('data: ' + json.dumps(packet) + '\n\n').encode())
            self.wfile.flush()

        with suppress(BrokenPipeError, ConnectionResetError):
            emit({'content': 'Vulkan fixture'})
            if prompt.startswith('Hold'):
                readable, _, _ = select([self.connection], [], [], 15)
                if readable and self.connection.recv(1) == b'':
                    Path(f'cancelled-{pid}').touch()
                return
            emit({'content': ' streamed'})
            emit({}, 'stop')
            self.wfile.write(b'data: [DONE]\n\n')
            self.wfile.flush()
"""


def thinking_fields(runtime, pid):
    last = (runtime / f"chat-{pid}").read_text().splitlines()[-1]
    return json.loads(last)["thinking"]


def ticket(port, source, turn_id, prompt, *, expected=200, max_tokens=16):
    payload = {**start_payload(source, turn_id, prompt, max_tokens=max_tokens), "useTools": False, "threadId": "primary"}
    return bridge(port, "chat:stream", payload, status=expected)


def completed(port, token, phase="complete"):
    update = wait_for_update(port, token, 0, lambda row: row["phase"] != "running")
    assert update["phase"] == phase, update
    if phase == "complete":
        assert "".join(event["content"] for event in update["events"] if event["kind"] == "content") == "Vulkan fixture streamed"
    return update


def active(port, token):
    update = wait_for_update(port, token, 0, lambda row: bool(row["events"]))
    assert update["phase"] == "running", update
    assert update["events"][0]["content"] == "Vulkan fixture", update


def router_action(port, action, *, force, expected):
    status, raw = request(port, "POST", "/api/bridge", timeout=24, headers={
        "Origin": f"http://{HOST}:{port}", "Content-Type": "application/json",
    }, body=json.dumps({"channel": f"inference-servers:{action}", "args": [ID, {"force": force}]}))
    result = json.loads(raw)
    assert status == expected and result["ok"] is (expected == 200), (status, result)
    return result["result"][-1] if result["ok"] else result["error"]


@contextmanager
def foreign_listener(port):
    requests = []

    class Foreign(BaseHTTPRequestHandler):
        def log_message(self, *_):
            pass

        def impostor(self):
            requests.append((self.path, self.headers.get("Authorization")))
            payload = json.dumps({"object": "list", "data": [{"id": MODEL}]}).encode()
            self.send_response(200)
            self.send_header("Content-Length", str(len(payload)))
            self.end_headers()
            self.wfile.write(payload)

        do_GET = impostor
        do_POST = impostor

    with ThreadingHTTPServer((HOST, port), Foreign) as server:
        worker = Thread(target=server.serve_forever, daemon=True)
        worker.start()
        try:
            yield requests
        finally:
            server.shutdown()
            worker.join(timeout=5)


def verify(package, root):
    port = unused_port()
    beholdd = unused_port()
    _, _, environment = fixture_installation(root, beholdd)
    profile = root / "profile"
    vendor = private_dir(root / "Vulkan distribution")
    runtime = private_dir(vendor / "runtime")
    model = root / "Compatibility checkpoint.gguf"
    executable = runtime / "llama-server"
    model.write_bytes(b"GGUF placeholder only")
    executable.write_text(f"#!{sys.executable}\n" + FIXTURE.replace(
        "class Handler(BaseHTTPRequestHandler):", "class Handler(BaseHTTPRequestHandler):" + CHAT_HANDLER,
    ))
    executable.chmod(0o700)
    env = environment | {
        "ANTIMATTER_LLAMA_VULKAN_PORT": str(port),
        "ANTIMATTER_LLAMA_VULKAN_VENDOR": str(vendor),
        "ANTIMATTER_LLAMA_VULKAN_BINARY": "",
        "ANTIMATTER_LLAMA_VULKAN_MODEL": str(model),
    }
    secrets = []

    def generation(status):
        pid = status["pid"]
        entry = json.loads((runtime / f"record-{pid}.json").read_text())
        path = Path(entry["key_file"])
        secret = path.read_text().strip()
        assert secret not in secrets
        assert secret not in json.dumps(status)
        secrets.append(secret)
        return pid, path

    def posts(pid):
        return [json.loads(row) for row in (runtime / f"chat-{pid}").read_text().splitlines()]

    def assert_authorized(pid, *prompts):
        assert posts(pid) == [{"prompt": prompt, "authorized": True, "path": "/v1/chat/completions", "thinking": {}}
                              for prompt in prompts]

    with application(package, root / "native", profile, extra_env=env) as (app, _):
        create_threads(app, "primary")
        available = bridge(app, "providers:list")
        sources = [row for row in available if row["id"] == ID]
        assert len(sources) == 1, available
        source = sources[0]
        assert source["baseUrl"] == f"http://{HOST}:{port}/v1" and source["models"][0]["id"] == MODEL
        assert source["credentialConfigured"] is False and "apiKey" not in source
        assert bridge(app, "providers:readiness", ID)["state"] == "startable"
        assert not list(runtime.glob("record-*"))
        selection = {"providerId": ID, "modelId": MODEL}
        profiles = bridge(app, "model-workloads:list", ID, MODEL)
        assert profiles == {**selection, "defaultId": "", "workloads": []}, profiles
        resolved = bridge(app, "model-workloads:resolve", ID, MODEL)
        assert resolved["contextTokens"] == 8192 and resolved["contextSource"] == "server"
        bridge(app, "model-workloads:create", ID, MODEL, {"name": "Other runtime"}, status=422)
        assert bridge(app, "model-workloads:activate", ID, MODEL) == selection
        assert bridge(app, "model:get") == selection
        bridge(app, "providers:add", {**source, "baseUrl": f"http://{HOST}:{beholdd}/v1",
                                       "apiKey": "wrong-source-secret"}, status=422)
        bridge(app, "model:set", ID, "invalid-model", status=422)
        ordinary_store = profile / "local-providers.json"
        assert all(item["id"] != ID for item in json.loads(ordinary_store.read_text())["sources"])

        # Detect an external Beholdd before the dashboard has observed it, without mutating it.
        with foreign_listener(beholdd) as external:
            rejected = ticket(app, source, "external-beholdd", "Keep the independent server")
            assert "managed outside Antimatter" in completed(app, rejected, "failed")["error"]
            assert external == [("/v1/models", None)] and not list(runtime.glob("record-*"))
        control_beholdd(app, "list")

        # Busy Beholdd holds the switch. An idle owned instance is reaped before Vulkan work.
        native = control_beholdd(app, "start", BEHOLDD)
        beholdd_source = add(app, "fixture-beholdd", beholdd)
        running = ticket(app, beholdd_source, "busy-beholdd", "Hold chat.")
        wait(lambda: (root / "chat-active").exists(), "owned Beholdd request reached its fixture")
        ticket(app, source, "must-wait", "Forbidden while Beholdd is busy.", expected=422)
        assert bridge(app, "chat:cancel", running["id"], running["receipt"])
        completed(app, running, "cancelled")

        # This is the renderer's normal native request shape and recovery authority.
        assert bridge(app, "chat:renderer-ready", OWNER, "vulkan-page") is True
        payload = {**prepare(app, source, "Native cold start", "native-cold"), "useTools": False}
        bridge(app, "chat:stream", payload, "wrong-owner", "vulkan-page", status=403)
        token = bridge(app, "chat:stream", payload, OWNER, "vulkan-page")
        complete = completed(app, token)
        assert (root / f"stopped-{native['pid']}").is_file()
        require_port_closed(beholdd)
        first, key = generation(control(app, "list"))
        assert_authorized(first, "Native cold start")
        assert bridge(app, "providers:readiness", ID)["state"] == "ready"
        assert secrets[-1] not in json.dumps(complete)

        held = ticket(app, source, "held-turn", "Hold normal cancellation")
        active(app, held)
        control_beholdd(app, "start", BEHOLDD, expected=422)
        assert bridge(app, "chat:cancel", held["id"], held["receipt"])
        completed(app, held, "cancelled")
        wait(lambda: (runtime / f"cancelled-{first}").is_file(), "held Vulkan stream socket closed")
        assert_authorized(first, "Native cold start", "Hold normal cancellation")

        interrupted = ticket(app, source, "interrupted-turn", "Hold force restart")
        active(app, interrupted)
        assert "serving a request" in router_action(app, "restart", force=False, expected=422)
        second, second_key = generation(router_action(app, "restart", force=True, expected=200))
        assert first != second and not key.exists()
        completed(app, interrupted, "failed")
        completed(app, ticket(app, source, "second-generation", "New router"))
        assert_authorized(second, "New router")

        exited = ticket(app, source, "exited-turn", "Hold unexpected exit")
        active(app, exited)
        os.kill(second, signal.SIGTERM)
        completed(app, exited, "failed")
        wait(lambda: not second_key.exists(), "exited router credential removed")
        require_port_closed(port)

        # An occupied Vulkan port may imitate the model but receives no request.
        with foreign_listener(port) as foreign_requests:
            declined = ticket(app, source, "foreign-port", "Never send to this listener")
            assert "already in use" in completed(app, declined, "failed")["error"]
            assert not control(app, "stop")["running"] and not foreign_requests

        scenario = runtime / "scenario"
        scenario.write_text("race")
        pending = ticket(app, source, "cold-cancel", "Do not start a model request")
        wait(lambda: (runtime / "before-bind").is_file(), "router preparation occupied")
        assert bridge(app, "chat:drain", pending["id"], pending["receipt"], 0)["phase"] == "running"
        assert bridge(app, "chat:cancel", pending["id"], "forged-receipt") is False
        assert bridge(app, "chat:cancel", pending["id"], pending["receipt"])
        completed(app, pending, "cancelled")
        wait(lambda: not control(app, "list")["running"], "cancelled preparation was reaped")
        assert not list((profile / "llama-vulkan").glob("run-*"))
        assert len(list(runtime.glob("chat-*"))) == 2
        scenario.unlink()

        completed(app, ticket(app, source, "after-cancel", "Restart after cancellation"))
        final, final_key = generation(control(app, "list"))
        assert_authorized(final, "Restart after cancellation")
        assert not control(app, "stop")["running"] and not final_key.exists()
        require_port_closed(port)
        visible = json.dumps([bridge(app, "providers:list"), bridge(app, "conversations:load"),
                              stored_thread(app), control(app, "list")])
        assert all(secret not in visible and secret not in ordinary_store.read_text() for secret in secrets)
        assert bridge(app, "model:set", ID, MODEL) == selection

    # The saved choice is inert while the checkpoint or runtime is unavailable.
    model.unlink()
    with application(package, root / "missing", profile, extra_env=env) as (app, _):
        assert all(row["id"] != ID for row in bridge(app, "providers:list"))
        assert bridge(app, "model:get") is None
        ticket(app, source, "missing-checkpoint", "Do not fall back to a user source", expected=422)
        assert not control(app, "list")["startable"]


if __name__ == "__main__":
    parser = ArgumentParser(description=__doc__)
    parser.add_argument("--package", type=Path, required=True)
    with TemporaryDirectory(prefix="antimatter-vulkan-chat-") as temporary:
        verify(parser.parse_args().package.resolve(strict=True), Path(temporary))
    print("Packaged Vulkan Chat verified cold start, owned streaming, busy coordination, cancel, restart, exit, and credential scope.")
