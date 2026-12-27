"""Exercise writes from a paired device through the normal TLS host."""

from argparse import ArgumentParser
import json
import os
from pathlib import Path
import subprocess
import sys
from tempfile import TemporaryDirectory

from elf_package import HOST, bridge, packaged_server, private_env, unused_port
from image_preview import choose
from keyring import keyring_daemon
from local_chat import MODEL, add_source
from memory_tools import call, provider
from movie_workbench import OWNER
from remote_readonly import pair
from remote_tls_host import authenticate_events, network, wait_running
from workspace_bridge import create_threads


def verify(bundle, root):
    workspace, exchange = root / "Fixture workspace", root / "exchange"
    workspace.mkdir(mode=0o700)
    exchange.mkdir(mode=0o700)
    for name, content in {"window-authority": OWNER, "remote-pairing-window": "f" * 48}.items():
        file = exchange / name
        file.write_text(content)
        file.chmod(0o600)
    env = os.environ | {
        "ANTIMATTER_KEYRING": "on", "ANTIMATTER_STATE_DIR": str(root / "profile"),
        "ANTIMATTER_FOLDER_EXCHANGE": str(exchange),
    }
    secret = "Synthetic withheld file body."
    names = ["approved", "declined", "uncapable", "full"]
    plans = {name: [[call("write", "write_file", path=f"{name}.txt", content=secret)]] for name in names}
    tls = unused_port()
    with provider(plans) as (url, requests), packaged_server(bundle, root, env, use_fixture_exchange=True) as port:
        create_threads(port, *names)
        for name in names:
            choose(port, exchange, name, workspace)
        state = bridge(port, "conversations:load")
        next(thread for thread in state["threads"] if thread["id"] == "full")["accessMode"] = "full"
        bridge(port, "conversations:save", state)
        provider_id = add_source(port, url, MODEL)["id"]
        bridge(port, "remote:configure", OWNER, {"address": HOST, "port": tls, "enabled": True})
        pin = wait_running(lambda: bridge(port, "remote:state", OWNER))["certificatePin"]
        editor = pair(port, tls, pin, exchange, ["chat", "approvals"])
        observer = pair(port, tls, pin, exchange, ["chat", "approvals"])
        reader = pair(port, tls, pin, exchange, ["chat"])

        def request(token, method, route, body=None, status=200):
            return network(tls, method, route, pin=pin, fields={"Authorization": f"Bearer {token}"}, body=body, status=status)

        def alerts(token):
            return request(token, "GET", "/v1/bootstrap")["chatAlerts"]

        def start(token, name, mode):
            bootstrap = request(token, "GET", "/v1/bootstrap")
            thread = next(row for row in bootstrap["conversations"] if row["id"] == name)
            scope = {"protocolVersion": 1, "workspaceId": bootstrap["workspace"]["id"], "projectId": thread["projectId"]}
            command = scope | {
                "commandId": f"start-{name}", "kind": "turn.start", "expectedThreadRevision": thread["revision"],
                "payload": {"threadId": name, "requestId": f"run-{name}", "userMessageId": f"user-{name}",
                            "responseMessageId": f"reply-{name}", "model": {"providerId": provider_id, "modelId": MODEL},
                            "content": name, "attachmentIds": [], "accessMode": mode},
            }
            assert request(token, "POST", "/v1/commands", command, 202)["outcome"]["state"] == "applied"
            return scope, bootstrap["cursor"]

        def events(token, cursor, name, kind):
            for _ in range(8):
                page = authenticate_events(tls, pin, token, epoch=cursor["epoch"], after=cursor["sequence"], wait=1800)
                cursor = page["cursor"]
                assert secret not in json.dumps(page)
                for row in page["events"]:
                    event = row["event"]
                    if event["kind"] == kind and event["threadId"] == name:
                        return event["payload"]
            raise AssertionError(f"No {kind} for {name}")

        completed = []
        for name in ("approved", "declined"):
            observer_cursor = request(observer, "GET", "/v1/bootstrap")["cursor"]
            scope, cursor = start(editor, name, "ask")
            activity = events(editor, cursor, name, "approval.requested")["activity"]
            assert activity["requestId"] == f"run-{name}" and activity["toolName"] == "write_file"
            assert activity["argumentsPreview"] == f"{name}.txt" and activity["awaitingApproval"]
            pending = {"threadId": name, "requestId": f"run-{name}", "approvalId": activity["approvalId"]}
            assert alerts(editor) == {"pendingApprovals": [pending], "completedReplies": completed}
            for device in (observer, reader):
                assert alerts(device) == {"pendingApprovals": [], "completedReplies": completed}
            assert not (workspace / f"{name}.txt").exists()
            observed = authenticate_events(tls, pin, observer, epoch=observer_cursor["epoch"], after=observer_cursor["sequence"])
            assert all(row["event"]["kind"] != "approval.requested" for row in observed["events"])
            decision = scope | {"commandId": f"decision-{name}", "kind": "approval.resolve",
                                "payload": {"requestId": activity["requestId"], "approvalId": activity["approvalId"],
                                            "approved": name == "approved"}}
            assert request(observer, "POST", "/v1/commands", decision, 403)["error"]["code"] == "TURN_OWNERSHIP"
            assert request(reader, "POST", "/v1/commands", decision, 403)["error"]["code"] == "CAPABILITY_REQUIRED"
            accepted = request(editor, "POST", "/v1/commands", decision, 202)
            assert request(editor, "POST", "/v1/commands", decision, 202) == accepted | {"replayed": True}
            assert events(editor, cursor, name, "turn.finished")["finishReason"] == "finished"
            replay = authenticate_events(tls, pin, editor, epoch=cursor["epoch"], after=cursor["sequence"])
            terminal, = [row for row in replay["events"] if row["event"]["kind"] == "turn.finished"]
            completed.append({"threadId": name, "requestId": f"run-{name}", "sequence": terminal["cursor"]["sequence"]})
            # Replaying the approval command does not duplicate the reply alert.
            for device in (editor, observer, reader):
                assert alerts(device) == {"pendingApprovals": [], "completedReplies": completed}
            changes = [row["event"]["payload"]["activity"] for row in replay["events"]
                       if row["event"]["kind"] == "tool.changed" and row["event"]["threadId"] == name]
            expected = "done" if name == "approved" else "denied"
            assert changes[-1]["status"] == expected and changes[-1]["requestId"] == f"run-{name}"
            transcript = request(editor, "GET", f"/v1/threads/{name}")
            assert transcript["messages"][-1]["tools"][0]["status"] == expected
            assert secret not in json.dumps(transcript)
        assert (workspace / "approved.txt").read_text() == secret
        assert not (workspace / "declined.txt").exists()

        _, cursor = start(reader, "uncapable", "ask")
        assert events(reader, cursor, "uncapable", "turn.finished")["finishReason"] == "finished"
        assert "write_file" not in [item["function"]["name"] for item in requests["uncapable"][0]["tools"]]
        assert not (workspace / "uncapable.txt").exists()
        _, cursor = start(editor, "full", "full")
        assert events(editor, cursor, "full", "turn.finished")["finishReason"] == "finished"
        assert (workspace / "full.txt").read_text() == secret


def main():
    parser = ArgumentParser(description=__doc__)
    parser.add_argument("--package", required=True, type=lambda value: Path(value).resolve(strict=True))
    parser.add_argument("--isolated", type=Path)
    args = parser.parse_args()
    if args.isolated:
        with keyring_daemon():
            verify(args.package, args.isolated)
        return
    with TemporaryDirectory(prefix="am-remote-writes-") as directory:
        root = Path(directory)
        subprocess.run(["dbus-run-session", "--", sys.executable, str(Path(__file__).resolve()),
                        "--package", args.package, "--isolated", root], check=True, timeout=115,
                       env=private_env(root / "environment"))
    print("Paired workspace writes respect project scope, operating mode, approval capability and device ownership.")


if __name__ == "__main__":
    main()
