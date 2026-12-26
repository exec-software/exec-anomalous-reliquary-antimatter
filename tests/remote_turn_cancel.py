#!/usr/bin/env python3
"""Exercise owner-scoped Remote Stop with a held, disposable loopback response."""

from argparse import ArgumentParser
from contextlib import contextmanager, suppress
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
import json
import os
from pathlib import Path
import select
import subprocess
import sys
from tempfile import TemporaryDirectory
from threading import Event, Thread
import time

from elf_package import HOST, bridge, packaged_server, private_env, unused_port
from image_preview import choose
from keyring import keyring_daemon
from local_chat import MODEL
from movie_media import put_private
from movie_workbench import OWNER
from remote_readonly import pair
from remote_tls_host import authenticate_events, network, wait_running
from workspace_bridge import create_threads


PREFIX = "First visible reply ☀"
PRIVATE_REASONING = "synthetic hidden reasoning"
LATE_TEXT = "late text must not survive Stop"


@contextmanager
def held_provider(continued_text=None):
    started = Event()
    disconnected = Event()
    release = Event()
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
            requests.append(json.loads(self.rfile.read(int(self.headers["Content-Length"]))))
            reply = continued_text if continued_text is not None and len(requests) > 1 else PREFIX
            self.send_response(200)
            self.send_header("Content-Type", "text/event-stream")
            self.send_header("Connection", "close")
            self.end_headers()
            self.close_connection = True

            def packet(delta, finish=None):
                raw = json.dumps({"choices": [{"delta": delta, "finish_reason": finish}]})
                self.wfile.write(f"data: {raw}\n\n".encode())
                self.wfile.flush()

            with suppress(BrokenPipeError, ConnectionResetError):
                packet({"reasoning_content": PRIVATE_REASONING})
                packet({"content": reply})
                started.set()
                deadline = time.monotonic() + 20
                while not release.is_set() and time.monotonic() < deadline:
                    readable, _, _ = select.select([self.connection], [], [], .08)
                    if readable:
                        try:
                            pending = self.connection.recv(1)
                        except ConnectionResetError:
                            pending = b""
                        if not pending:
                            disconnected.set()
                        return
                packet({"content": LATE_TEXT})
                packet({}, "stop")
                self.wfile.write(b"data: [DONE]\n\n")
                self.wfile.flush()

    with ThreadingHTTPServer((HOST, 0), Fixture) as server:
        worker = Thread(target=server.serve_forever, daemon=True)
        worker.start()
        try:
            yield f"http://{HOST}:{server.server_port}/v1", started, disconnected, requests
        finally:
            release.set()
            server.shutdown()
            worker.join(timeout=4)


def seed_receipts(profile):
    path = profile / "conversations.json"
    snapshot = json.loads(path.read_bytes())
    now = int(time.time() * 1000)
    entries = []
    for index in range(383):
        command = f"history-{index}"
        outcome = {"state": "applied", "attempts": 1, "updatedAt": now,
                   "receipt": {"commandId": command, "requestId": None, "disposition": "accepted", "acceptedAt": now}}
        entries.append({"commandId": command, "deviceId": "older-fixture-device", "fingerprint": f"{index:064x}", "outcome": outcome})
    snapshot["remoteThreadReceipts"] = entries
    replacement = profile / "receipt-fixture.json"
    put_private(replacement, json.dumps(snapshot).encode())
    replacement.replace(path)
    return entries


def verify(bundle, root, saturated):
    profile, exchange = root / "profile", root / "exchange"
    project, neighbor = root / "Owned Project", root / "Other Project"
    for path in (profile, exchange, project, neighbor):
        path.mkdir(mode=0o700)
    for name, value in {"window-authority": OWNER, "remote-pairing-window": "f" * 48}.items():
        target = exchange / name
        target.write_text(value)
        target.chmod(0o600)
    env = dict(os.environ) | {"ANTIMATTER_KEYRING": "on", "ANTIMATTER_STATE_DIR": str(profile),
                              "ANTIMATTER_FOLDER_EXCHANGE": str(exchange)}
    tls = unused_port()
    with held_provider() as (endpoint, started, disconnected, requests):
        with packaged_server(bundle, root, env, use_fixture_exchange=True) as port:
            create_threads(port, "owned", "neighbor")
            choose(port, exchange, "owned", project)
            choose(port, exchange, "neighbor", neighbor)
            model = {"providerId": "cancel-provider", "modelId": MODEL}
            bridge(port, "providers:add", {"id": model["providerId"], "name": "Disposable cancel model",
                                           "kind": "openai-compatible", "protocol": "openai-chat", "baseUrl": endpoint,
                                           "apiKey": "", "models": [{"id": MODEL, "name": "Disposable cancel model"}]})
            bridge(port, "remote:configure", OWNER, {"address": HOST, "port": tls, "enabled": True})
            pin = wait_running(lambda: bridge(port, "remote:state", OWNER))["certificatePin"]
            owner = pair(port, tls, pin, exchange, ["chat"])
            other = pair(port, tls, pin, exchange, ["chat"])
            approval_only = pair(port, tls, pin, exchange, ["approvals"])

            def request(method, target, token=owner, body=None, status=200):
                credentials = {"Authorization": f"Bearer {token}"} if token else None
                return network(tls, method, target, pin=pin, fields=credentials, body=body, status=status)

            def submit(command, token=owner, status=202):
                return request("POST", "/v1/commands", token, command, status)

            def replay(token, cursor, wait=0):
                return authenticate_events(tls, pin, token, epoch=cursor["epoch"], after=cursor["sequence"], wait=wait)

            bootstrap = request("GET", "/v1/bootstrap")
            observed = request("GET", "/v1/bootstrap", other)
            projects = {row["name"]: row["id"] for row in bootstrap["projects"]}
            thread = next(row for row in bootstrap["conversations"] if row["id"] == "owned")
            common = {"protocolVersion": 1, "workspaceId": bootstrap["workspace"]["id"], "projectId": thread["projectId"]}
            start = common | {"commandId": "start-held", "kind": "turn.start", "expectedThreadRevision": thread["revision"],
                              "payload": {"threadId": "owned", "requestId": "held-run", "userMessageId": "held-user",
                                          "responseMessageId": "held-assistant", "model": model,
                                          "content": "Synthetic prompt for Stop", "attachmentIds": [], "accessMode": "read"}}
            cancel = common | {"commandId": "stop-held", "kind": "turn.cancel", "payload": {"requestId": "held-run"}}
            prior = seed_receipts(profile) if saturated else []
            assert submit(start)["outcome"]["state"] == "applied"
            assert started.wait(5)
            if saturated:
                steer = common | {"commandId": "steer-at-capacity", "kind": "turn.steer",
                                  "payload": {"requestId": "held-run", "note": "Synthetic", "now": False}}
                assert submit(steer, status=503)["error"]["code"] == "HOST_BUSY"
            assert len(requests) == 1
            offered = {tool["function"]["name"] for tool in requests[0]["tools"]}
            assert "read_file" in offered and not offered & {"write_file", "ask_user", "run_command"}
            cursor = observed["cursor"]
            packets = []
            for _ in range(4):
                replayed = replay(other, cursor, 3500)
                cursor = replayed["cursor"]
                packets.extend(record["event"] for record in replayed["events"])
                if any(event["kind"] == "text.delta" for event in packets):
                    break
            assert "".join(event["payload"]["content"] for event in packets if event["kind"] == "text.delta") == PREFIX
            assert submit(cancel, None, 401)["error"]["code"] == "UNAUTHORIZED"
            assert submit(cancel, approval_only, 403)["error"]["code"] == "CAPABILITY_REQUIRED"
            assert submit(cancel, other, 403)["error"]["code"] == "TURN_OWNERSHIP"
            assert submit(cancel | {"workspaceId": "another-host"}, status=409)["error"]["code"] == "WORKSPACE_MISMATCH"
            assert submit(cancel | {"projectId": "unavailable-project"}, status=403)["error"]["code"] == "PROJECT_MISMATCH"
            assert submit(cancel | {"projectId": projects["Other Project"]}, status=404)["error"]["code"] == "TURN_NOT_FOUND"
            assert submit(cancel | {"payload": {"requestId": "held-assistant"}}, status=404)["error"]["code"] == "TURN_NOT_FOUND"
            assert submit(cancel | {"payload": {"requestId": ""}}, status=400)["error"]["code"] == "INVALID_REQUEST"
            assert submit(cancel | {"expectedThreadRevision": 1}, status=400)["error"]["code"] == "INVALID_REQUEST"
            assert not disconnected.is_set()

            result = submit(cancel)
            assert result["replayed"] is False and result["outcome"]["state"] == "applied"
            assert result["receipt"] == result["outcome"]["receipt"]
            assert {key: result["receipt"][key] for key in ("requestId", "commandId", "disposition")} == {
                "requestId": "held-run", "commandId": "stop-held", "disposition": "accepted",
            }
            assert disconnected.wait(5), "The synthetic provider still had an open stream after Stop"
            terminal = None
            for _ in range(4):
                batch = replay(other, cursor, 3500)
                cursor = batch["cursor"]
                terminals = [record["event"] for record in batch["events"]
                             if record["event"]["kind"] in ("turn.finished", "turn.failed")]
                if terminals:
                    terminal, = terminals
                    break
            assert terminal and terminal["kind"] == "turn.finished" and terminal["payload"] == {
                "requestId": "held-run", "responseMessageId": "held-assistant", "finishReason": "cancelled",
            }
            assert submit(cancel) == result | {"replayed": True}
            assert submit(cancel | {"payload": {"requestId": "other-request"}}, status=409)["error"]["code"] == "IDEMPOTENCY_CONFLICT"
            assert request("GET", "/v1/commands/stop-held", other, status=404)["error"]["code"] == "NOT_FOUND"
            assert submit(cancel | {"expectedThreadRevision": "client-revision"}, status=409)["error"]["code"] == "IDEMPOTENCY_CONFLICT"
            late = cancel | {"commandId": "stop-already-finished"}
            assert submit(late, other, status=404)["error"]["code"] == "TURN_NOT_FOUND"
            assert submit(late | {"projectId": projects["Other Project"]}, status=404)["error"]["code"] == "TURN_NOT_FOUND"
            if saturated:
                assert submit(late, status=503)["error"]["code"] == "HOST_BUSY"
                history = json.loads((profile / "conversations.json").read_bytes())["remoteThreadReceipts"]
                receipts = history["hot"] if isinstance(history, dict) else history
                assert receipts[:383] == prior and len(receipts) == 385
                assert receipts[383]["commandId"] == "start-held" and receipts[383]["turnStart"]["responseMessageId"] == "held-assistant"
                assert receipts[384]["commandId"] == "stop-held" and receipts[384]["liveStopOverflow"] is True
            else:
                finished = submit(late)
                assert finished["replayed"] is False and finished["outcome"]["state"] == "already_finished"
                assert finished["receipt"] == finished["outcome"]["receipt"]
                assert finished["receipt"]["disposition"] == "already_finished"
                assert submit(late) == finished | {"replayed": True}
                assert submit(late | {"payload": {"requestId": "other-request"}}, status=409)["error"]["code"] == "IDEMPOTENCY_CONFLICT"
                assert request("GET", "/v1/bootstrap")["commandOutcomes"] == [finished["outcome"]]
            assert request("GET", "/v1/bootstrap", other)["commandOutcomes"] == []
            assert request("GET", "/v1/commands/stop-already-finished", other, status=404)["error"]["code"] == "NOT_FOUND"
            assert replay(other, cursor, 250)["events"] == []
            messages = request("GET", "/v1/threads/owned")["messages"]
            assert [(row["id"], row["content"]) for row in messages] == [
                ("held-user", "Synthetic prompt for Stop"), ("held-assistant", PREFIX),
            ]
            assert PRIVATE_REASONING not in json.dumps(messages) and LATE_TEXT not in json.dumps(messages)

        with packaged_server(bundle, root, env, use_fixture_exchange=True) as port:
            bridge(port, "remote:configure", OWNER, {"enabled": True})
            assert wait_running(lambda: bridge(port, "remote:state", OWNER))["certificatePin"] == pin
            assert request("GET", "/v1/commands/stop-held") == result["outcome"]
            assert submit(cancel) == result | {"replayed": True}
            if not saturated:
                assert request("GET", "/v1/commands/stop-already-finished") == finished["outcome"]
                assert request("GET", "/v1/bootstrap")["commandOutcomes"] == [finished["outcome"]]
                assert submit(late) == finished | {"replayed": True}
            assert request("GET", "/v1/threads/owned")["messages"] == messages
            assert replay(other, cursor)["reason"] == "epoch_changed"
            assert len(requests) == 1


def main():
    parser = ArgumentParser(description=__doc__)
    parser.add_argument("--package", required=True, type=lambda value: Path(value).resolve())
    parser.add_argument("--isolated", type=Path)
    parser.add_argument("--saturated", action="store_true")
    args = parser.parse_args()
    if args.isolated:
        with keyring_daemon():
            verify(args.package, args.isolated, args.saturated)
        return
    with TemporaryDirectory(prefix="am-stop-") as directory:
        root = Path(directory)
        subprocess.run(["dbus-run-session", "--", sys.executable, str(Path(__file__).resolve()),
                        "--package", args.package, "--isolated", root, *(["--saturated"] if args.saturated else [])], env=private_env(root / "env"),
                       check=True, timeout=100)
    print("Pinned Remote Stop closed only the owner's held turn, retained the visible reply, and replayed the same receipt after restart."
          + (" The full ordinary history retained every receipt." if args.saturated else ""))


if __name__ == "__main__":
    main()
