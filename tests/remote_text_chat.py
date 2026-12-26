"""Run a paired text Chat turn through the standalone ELF on pinned loopback TLS."""
from argparse import ArgumentParser
from pathlib import Path
from tempfile import TemporaryDirectory
from urllib.parse import urlencode
import json
import os
import subprocess
import sys

from chat_attachment_capacity import attachments, bridge as chat_bridge
from elf_package import HOST, bridge, packaged_server, private_env, unused_port
from keyring import keyring_daemon
from local_chat import MODEL, inference_fixture
from movie_workbench import OWNER
from remote_readonly import pair
from remote_tls_host import network, wait_running


def verify(bundle, root, *, large_desktop_state=False):
    profile = root / "profile"
    exchange = root / "exchange"
    project = root / "Visible Workspace"
    for folder in (profile, exchange, project):
        folder.mkdir(mode=0o700)
    for name, value in {"window-authority": OWNER, "remote-pairing-window": "f" * 48}.items():
        file = exchange / name
        file.write_text(value)
        file.chmod(0o600)
    environment = dict(os.environ) | {
        "ANTIMATTER_KEYRING": "on", "ANTIMATTER_STATE_DIR": str(profile), "ANTIMATTER_FOLDER_EXCHANGE": str(exchange),
    }
    tls = unused_port()
    with inference_fixture(workspace_tools=True) as (provider_port, finish, _, _), packaged_server(bundle, root, environment, use_fixture_exchange=True) as port:
        bridge(port, "conversations:save", {"version": 1, "activeThreadId": "remote-text", "threads": [{
            "id": "remote-text", "title": "Remote text fixture", "createdAt": 1, "messages": [],
        }]})
        if large_desktop_state:
            document = bridge(port, "conversations:load")
            document["threads"].append({
                "id": "private-local-attachments", "title": "Local-only attachment fixture",
                "createdAt": 2, "messages": [],
            })
            document["drafts"]["private-local-attachments"] = {
                "text": "LOCAL_DRAFT_MUST_STAY_PRIVATE", "attachments": attachments(),
            }
            chat_bridge(port, "conversations:save", document, path="/api/chat-payload")
            assert (profile / "conversations.json").stat().st_size > 1024 * 1024
        ticket = bridge(port, "workspace:begin-pick", "remote-text")
        response = exchange / "folder-reply"
        response.write_text(json.dumps({"id": ticket["id"], "path": str(project), "error": ""}))
        response.chmod(0o600)
        assert bridge(port, "workspace:poll-pick", ticket["id"])["path"] == str(project)
        model = {"providerId": "fixture-text", "modelId": MODEL}
        bridge(port, "providers:add", {"id": model["providerId"], "name": "Synthetic model", "kind": "openai-compatible",
                                      "protocol": "openai-chat", "baseUrl": f"http://{HOST}:{provider_port}/v1", "apiKey": "",
                                      "models": [{"id": MODEL, "name": "Synthetic model"}]})
        bridge(port, "remote:configure", OWNER, {"address": HOST, "port": tls, "enabled": True})
        pin = wait_running(lambda: bridge(port, "remote:state", OWNER))["certificatePin"]
        bearer = pair(port, tls, pin, exchange, ["chat"])
        observer = pair(port, tls, pin, exchange, ["chat"])
        headers = {"Authorization": "Bearer " + bearer}
        observed = {"Authorization": "Bearer " + observer}
        workspace = network(tls, "GET", "/v1/bootstrap", pin=pin, fields=headers)
        watched = network(tls, "GET", "/v1/bootstrap", pin=pin, fields=observed)
        if large_desktop_state:
            rendered = json.dumps(workspace)
            assert "private-local-attachments" not in rendered and "LOCAL_DRAFT_MUST_STAY_PRIVATE" not in rendered
        baseline = bridge(port, "remote:conversation-changes", OWNER, "", 0)["cursor"]
        thread, = workspace["conversations"]
        command = {"protocolVersion": 1, "workspaceId": workspace["workspace"]["id"], "projectId": thread["projectId"],
                   "commandId": "start-synthetic", "kind": "turn.start", "expectedThreadRevision": thread["revision"],
                   "payload": {"threadId": thread["id"], "requestId": "external-start", "userMessageId": "remote-user-msg",
                               "responseMessageId": "remote-response-msg", "model": model, "content": "Measured",
                               "attachmentIds": [], "accessMode": "read"}}
        def submit(request, status=202):
            return network(tls, "POST", "/v1/commands", pin=pin, body=request, fields=headers, status=status)

        assert submit(command | {"payload": command["payload"] | {"attachmentIds": ["unavailable"]}}, status=422)["error"]["code"] == "ATTACHMENTS_UNAVAILABLE"
        assert submit(command | {"projectId": "incorrect-project"}, status=403)["error"]["code"] == "PROJECT_MISMATCH"
        accepted = submit(command)
        assert accepted["receipt"]["requestId"] == "external-start" and accepted["outcome"]["state"] == "applied"
        if large_desktop_state:
            private = json.loads((profile / "conversations.json").read_text())
            receipts = private["remoteThreadReceipts"]
            assert any(receipt.get("turnStart") == {
                "threadId": "remote-text", "userMessageId": "remote-user-msg",
                "responseMessageId": "remote-response-msg",
            } for receipt in receipts)
            visible = bridge(port, "conversations:load")
            assert "remoteThreadReceipts" not in visible and "remoteDeletionRevision" not in visible
            assert visible["drafts"]["private-local-attachments"] == document["drafts"]["private-local-attachments"]
        assert submit(command) == accepted | {"replayed": True}
        reconnect = network(tls, "GET", "/v1/bootstrap", pin=pin, fields=observed)
        projected, = reconnect["activeTurns"]
        assert projected["requestId"] == "external-start" and projected["responseMessageId"] == "remote-response-msg"
        assert projected["threadId"] == thread["id"] and projected["projectId"] == thread["projectId"]
        assert projected["startedAt"] > 0 and not projected["waiting"] and not projected["cancellationRequested"]
        assert reconnect["conversations"][0]["activeRequestId"] == "external-start"
        active = network(tls, "GET", "/v1/threads/remote-text", pin=pin, fields=headers)
        another = command | {"commandId": "second-while-busy", "expectedThreadRevision": active["revision"]}
        assert submit(another, status=409)["error"]["code"] == "TURN_ACTIVE"

        def poll(cursor):
            query = urlencode({"epoch": cursor["epoch"], "after": cursor["sequence"], "waitMs": 4000})
            return network(tls, "GET", "/v1/events?" + query, pin=pin, fields=observed)

        cursor = watched["cursor"]
        deltas = []
        progress = []
        thread_updates = []
        for _ in range(5):
            result = poll(cursor)
            cursor = result["cursor"]
            deltas.extend(record["event"]["payload"] for record in result["events"] if record["event"]["kind"] == "text.delta")
            progress.extend(record["event"]["payload"] for record in result["events"] if record["event"]["kind"] == "context.updated")
            thread_updates.extend(record for record in result["events"] if record["event"]["kind"] == "thread.changed")
            if deltas:
                break
        assert "".join(item["content"] for item in deltas) == "Hello ☀"
        assert all(item["requestId"] == "external-start" and item["responseMessageId"] == "remote-response-msg" for item in deltas)
        assert any(item.get("contextLimit", 0) > item["inputTokens"] >= 0 for item in progress if "inputTokens" in item)
        assert all(item["requestId"] == "external-start" for item in progress)
        running, = network(tls, "GET", "/v1/bootstrap", pin=pin, fields=observed)["activeTurns"]
        assert running["inference"]["phase"] == "streaming" and running["inference"]["firstTokenMs"] >= 0
        updates = bridge(port, "remote:conversation-changes", OWNER, baseline["epoch"], baseline["sequence"])
        assert updates["changes"] == [{"threadId": "remote-text", "kind": "turn"}] * 2 and len(thread_updates) == 1
        finish.set()
        terminal = None
        for _ in range(5):
            result = poll(cursor)
            cursor = result["cursor"]
            for record in result["events"]:
                event = record["event"]
                if event["kind"] == "text.delta":
                    deltas.append(event["payload"])
                if event["kind"] == "context.updated":
                    progress.append(event["payload"])
                if event["kind"] in ("turn.finished", "turn.failed"):
                    terminal = event
            if terminal:
                break
        assert terminal and terminal["kind"] == "turn.finished" and terminal["payload"]["finishReason"] == "finished"
        assert "".join(item["content"] for item in deltas) == "Hello ☀ from NIL"
        inferred = [entry["inference"] for entry in progress if "inference" in entry]
        measured = inferred[-1]
        assert measured["phase"] == "complete" and measured["promptTokens"] == 64 and measured["cachedPromptTokens"] == 16
        assert measured["prefillTokens"] == 48 and measured["requestStartedAt"] > 0
        fields = {"round", "phase", "requestStartedAt", "requestDurationMs", "promptTokens", "cachedPromptTokens",
                  "prefillTokens", "firstTokenMs"}
        assert all(set(entry) <= fields for entry in inferred)
        settled = network(tls, "GET", "/v1/threads/remote-text", pin=pin, fields=headers)
        user, answer = settled["messages"]
        assert user["content"] == "Measured" and answer["content"] == "Hello ☀ from NIL"
        assert (user["id"], answer["id"]) == ("remote-user-msg", "remote-response-msg")
        assert "Private thought" not in (profile / "conversations.json").read_text()
        assert network(tls, "GET", "/v1/bootstrap", pin=pin, fields=observed)["activeTurns"] == []
        assert submit(command) == accepted | {"replayed": True}
        assert network(tls, "GET", "/v1/commands/start-synthetic", pin=pin, fields=headers) == accepted["outcome"]

    with packaged_server(bundle, root, environment, use_fixture_exchange=True) as port:
        bridge(port, "remote:configure", OWNER, {"enabled": True})
        state = wait_running(lambda: bridge(port, "remote:state", OWNER))
        assert state["certificatePin"] == pin
        assert submit(command) == accepted | {"replayed": True}
        assert network(tls, "GET", "/v1/threads/remote-text", pin=pin, fields=headers)["messages"] == settled["messages"]

    with inference_fixture(workspace_tools=True) as (provider_port, _, provider_held, _), packaged_server(
        bundle, root, environment, use_fixture_exchange=True, abrupt_shutdown=True
    ) as port:
        second_model = {"providerId": "fixture-interrupted", "modelId": MODEL}
        bridge(port, "providers:add", {"id": second_model["providerId"], "name": "Interrupted synthetic model",
                                      "kind": "openai-compatible", "protocol": "openai-chat",
                                      "baseUrl": f"http://{HOST}:{provider_port}/v1", "apiKey": "",
                                      "models": [{"id": MODEL, "name": "Synthetic model"}]})
        bridge(port, "remote:configure", OWNER, {"enabled": True})
        assert wait_running(lambda: bridge(port, "remote:state", OWNER))["certificatePin"] == pin
        before = network(tls, "GET", "/v1/bootstrap", pin=pin, fields=observed)
        interruption = command | {"commandId": "crash-synthetic", "expectedThreadRevision": settled["revision"],
                                  "payload": command["payload"] | {"requestId": "external-crash", "userMessageId": "interrupted-user",
                                                                   "responseMessageId": "interrupted-answer",
                                                                   "content": "Cancel", "model": second_model}}
        interrupted = submit(interruption)
        assert provider_held.wait(3), "The interrupted private provider never started"
        cursor = before["cursor"]
        for _ in range(5):
            replay = poll(cursor)
            cursor = replay["cursor"]
            if any(row["event"]["kind"] == "text.delta" for row in replay["events"]):
                break
        else:
            raise AssertionError("Remote never published the interrupted reply's prefix")
        partial = network(tls, "GET", "/v1/threads/remote-text", pin=pin, fields=headers)["messages"][-1]
        assert partial["id"] == "interrupted-answer" and partial["content"] == "Hello ☀"

    with packaged_server(bundle, root, environment, use_fixture_exchange=True) as port:
        local = bridge(port, "conversations:load")
        partial = local["threads"][0]["messages"][-1]
        assert partial["id"] == "interrupted-answer" and partial["content"] == "Hello ☀"
        assert partial["meta"]["failed"] is True and partial["meta"]["finishedAt"] > 0
        assert "Private thought" not in json.dumps(local) and "remoteThreadReceipts" not in local
        bridge(port, "remote:configure", OWNER, {"enabled": True})
        state = wait_running(lambda: bridge(port, "remote:state", OWNER))
        assert state["certificatePin"] == pin
        assert submit(interruption) == interrupted | {"replayed": True}
        restarted = network(tls, "GET", "/v1/bootstrap", pin=pin, fields=observed)
        assert restarted["activeTurns"] == []
        assert network(tls, "GET", "/v1/threads/remote-text", pin=pin, fields=headers)["messages"][-1]["id"] == "interrupted-answer"


def main():
    parser = ArgumentParser(description=__doc__)
    parser.add_argument("--package", required=True, type=lambda value: Path(value).resolve())
    parser.add_argument("--isolated", type=Path)
    parser.add_argument("--large-desktop-state", action="store_true",
                        help="Keep unrelated local-only attachment data alongside the paired conversation.")
    args = parser.parse_args()
    if args.isolated:
        with keyring_daemon():
            verify(args.package, args.isolated, large_desktop_state=args.large_desktop_state)
        return
    with TemporaryDirectory(prefix="am-text-") as directory:
        root = Path(directory)
        command = ["dbus-run-session", "--", sys.executable, str(Path(__file__).resolve()),
                   "--package", args.package, "--isolated", root]
        if args.large_desktop_state:
            command.append("--large-desktop-state")
        subprocess.run(command, env=private_env(root / "env"), check=True, timeout=100)
    print("Packaged Remote streamed paired text, projected reconnect state, and kept one exact reply through normal and abrupt restart.")


if __name__ == "__main__":
    main()
