"""Qualify Remote read-only projections against the packaged main server."""
from argparse import ArgumentParser
from concurrent.futures import ThreadPoolExecutor
from contextlib import closing
import json
import os
from pathlib import Path
import socket
import subprocess
import sys
from tempfile import TemporaryDirectory
import time
from urllib.parse import parse_qs

from elf_package import HOST, bridge, packaged_server, private_env, unused_port
from keyring import keyring_daemon
from local_chat import MODEL, inference_fixture, start_payload
from movie_workbench import OWNER
from remote_tls_host import authenticate_events, network, wait_running


def local_pairing_offer(main, exchange, owner=OWNER):
    offer = bridge(main, "remote:pairing-offer", owner)
    path = exchange / "remote-clipboard.sock"
    with closing(socket.socket(socket.AF_UNIX)) as local, ThreadPoolExecutor(max_workers=1) as pool:
        local.bind(str(path))
        path.chmod(0o600)
        local.listen(1)
        local.settimeout(4)
        task = pool.submit(bridge, main, "remote:pairing-copy", owner, offer["id"])
        client, _ = local.accept()
        with closing(client), client.makefile("rb") as stream:
            client.settimeout(4)
            assert stream.readline().strip() == owner.encode()
            assert stream.readline().strip() == offer["id"].encode()
            code = stream.readline(2049).strip().decode()
            client.sendall(b"1")
        assert task.result(timeout=4) is True
    path.unlink()
    values = {name: rows[0] for name, rows in parse_qs(code.split("?", 1)[1], strict_parsing=True).items()}
    assert code.startswith("ANTIMATTER-PAIRING-V1?") and values["offer"] == offer["id"]
    return values


def pair(main, tls, pin, exchange, capabilities):
    values = local_pairing_offer(main, exchange)
    paired = network(tls, "POST", "/v1/pair", pin=pin, status=201, fields={
        "Authorization": "Pair " + values["secret"],
    }, body={
        "offerId": values["offer"], "deviceName": "Isolated Read Device", "clientVersion": "0.55",
        "protocol": {"major": 1, "minor": 0}, "requestedCapabilities": capabilities,
    })
    return paired["credential"]["token"]


def verify(bundle, root):
    profile = root / "profile"
    profile.mkdir(mode=0o700)
    exchange = root / "exchange"
    exchange.mkdir(mode=0o700)
    for name, text in {"window-authority": OWNER, "remote-pairing-window": "f" * 48}.items():
        entry = exchange / name
        entry.write_text(text)
        entry.chmod(0o600)
    alpha = root / "Alpha"
    beta = root / "Beta"
    alpha.mkdir()
    beta.mkdir()
    environment = dict(os.environ) | {
        "ANTIMATTER_KEYRING": "on", "ANTIMATTER_STATE_DIR": str(profile),
        "ANTIMATTER_FOLDER_EXCHANGE": str(exchange), "ANTIMATTER_RELEASE_VERSION": "0.55-fixture",
    }
    tls = unused_port()
    with packaged_server(bundle, root, environment, use_fixture_exchange=True) as main:
        entry = {"id": "assistant-1", "role": "assistant", "content": "Visible answer 🧪", "meta": {
            "createdAt": 20, "modelId": "fixture-model", "sourceName": "Private local fixture",
            "tools": [{"callId": "c1", "requestId": "r1", "serverName": "workspace", "toolName": "read_file",
                       "tier": "read", "status": "done", "args": "PRIVATE-ARGUMENT", "result": "PRIVATE-RESULT",
                       "preview": {"target": "PRIVATE-PREVIEW"}}],
        }, "attachments": [{"id": "attach-1", "name": "/secret/example.txt", "size": 3, "content": "PRIVATE-ATTACHMENT"}]}
        threads = [{
            "id": name, "title": name + " conversation", "createdAt": 10, "updatedAt": 21,
            "providerId": "fixture-provider", "modelId": "fixture-model",
            "messages": [entry] if name == "alpha-a" else [],
        } for name in ("alpha-a", "alpha-b", "beta", "unbound")]
        bridge(main, "conversations:save", {"version": 1, "activeThreadId": "beta", "threads": threads})
        for name, path in (("alpha-a", alpha), ("alpha-b", alpha), ("beta", beta)):
            ticket = bridge(main, "workspace:begin-pick", name)
            assert ticket["mode"] == "native"
            selection = exchange / "folder-reply"
            selection.write_text(json.dumps({"id": ticket["id"], "path": str(path), "error": ""}))
            selection.chmod(0o600)
            assert bridge(main, "workspace:poll-pick", ticket["id"]) == {"done": True, "path": str(path)}
        bridge(main, "providers:add", {"id": "fixture-provider", "name": "Private local fixture", "kind": "openai-compatible",
               "protocol": "openai-chat", "baseUrl": "http://127.0.0.1:42424/v1", "apiKey": "",
               "models": [{"id": "other", "name": "Other model"}, {"id": "fixture-model", "name": "Selected model"}]})
        bridge(main, "model:set", "fixture-provider", "fixture-model")
        configure = lambda value: bridge(main, "remote:configure", OWNER, value)
        state = lambda: bridge(main, "remote:state", OWNER)
        configure({"address": HOST, "port": tls, "enabled": True})
        pin = wait_running(state)["certificatePin"]
        network(tls, "GET", "/v1/bootstrap", pin=pin, status=401)
        no_chat = pair(main, tls, pin, exchange, ["approvals"])
        network(tls, "GET", "/v1/bootstrap", pin=pin, fields={"Authorization": "Bearer " + no_chat}, status=403)
        bearer = pair(main, tls, pin, exchange, ["chat"])
        authorization = {"Authorization": "Bearer " + bearer}
        def read(route, status=200):
            return network(tls, "GET", route, pin=pin, fields=authorization, status=status)

        bootstrap = read("/v1/bootstrap")
        assert bootstrap["protocolVersion"] == 1 and bootstrap["hostVersion"] == "0.55-fixture"
        assert bootstrap["workspace"] == bootstrap["host"]
        assert bootstrap["capabilities"] == ["chat"]
        initial = bootstrap["cursor"]
        assert initial["sequence"] == 0
        peer = pair(main, tls, pin, exchange, ["chat"])
        peer_auth = {"Authorization": "Bearer " + peer}
        peer_initial = network(tls, "GET", "/v1/bootstrap", pin=pin, fields=peer_auth)["cursor"]
        assert peer_initial["epoch"] != initial["epoch"] and peer_initial["sequence"] == 0
        assert authenticate_events(tls, pin, bearer, epoch=peer_initial["epoch"])["reason"] == "epoch_changed"
        authenticate_events(tls, pin, no_chat, epoch=initial["epoch"], status=403)

        def events(token, cursor, *, wait=0, status=200):
            return authenticate_events(tls, pin, token, epoch=cursor["epoch"], after=cursor["sequence"], wait=wait, status=status)
        assert [row["name"] for row in bootstrap["projects"]] == ["Beta", "Alpha"]
        assert [row["isDefault"] for row in bootstrap["projects"]] == [True, False]
        assert all(str(alpha) not in row["id"] and str(beta) not in row["id"] for row in bootstrap["projects"])
        assert bootstrap["selectedThread"]["id"] == "beta"
        assert [row["modelId"] for row in bootstrap["models"]] == ["fixture-model", "other"]
        assert {row["id"] for row in bootstrap["conversations"]} == {"alpha-a", "alpha-b", "beta"}
        project_ids = {row["name"]: row["id"] for row in bootstrap["projects"]}
        assert {row["projectId"] for row in bootstrap["conversations"] if row["id"].startswith("alpha")} == {project_ids["Alpha"]}
        requested = read("/v1/bootstrap?threadId=alpha-a")["selectedThread"]
        assert read("/v1/threads/alpha-a") == requested
        assert requested["messages"][0]["content"] == "Visible answer 🧪"
        assert requested["messages"][0]["attachments"] == [{"id": "attach-1", "name": "example.txt", "size": 3}]
        tool, = requested["messages"][0]["tools"]
        assert tool["toolName"] == "read_file" and tool["status"] == "done"
        encoded = json.dumps({"bootstrap": bootstrap, "thread": requested})
        for private in ("PRIVATE-ARGUMENT", "PRIVATE-RESULT", "PRIVATE-ATTACHMENT", "PRIVATE-PREVIEW",
                        "127.0.0.1:42424", str(alpha), "/secret/"):
            assert private not in encoded
        assert "selectedThread" not in read("/v1/bootstrap?threadId=unbound")
        read("/v1/bootstrap?threadId=%2F", status=400)
        read("/v1/bootstrap?threadId=alpha-a&threadId=beta", status=400)
        read("/v1/threads/unbound", status=404)

        def submit(command, status=202, credentials=authorization):
            return network(tls, "POST", "/v1/commands", pin=pin, fields=credentials, body=command, status=status)

        rename = {
            "protocolVersion": 1, "workspaceId": bootstrap["workspace"]["id"], "projectId": project_ids["Alpha"],
            "commandId": "rename-qa", "kind": "thread.rename", "expectedThreadRevision": requested["revision"],
            "payload": {"threadId": "alpha-a", "title": "Renamed from Remote"},
        }
        submit(rename, status=403, credentials={"Authorization": "Bearer " + no_chat})
        assert submit(rename | {"projectId": project_ids["Beta"]}, status=403)["error"]["code"] == "PROJECT_MISMATCH"
        assert submit(rename | {"expectedThreadRevision": "invalid"}, status=409)["error"]["code"] == "REVISION_INVALID"
        assert submit(rename | {"workspaceId": "another-workspace"}, status=409)["error"]["code"] == "WORKSPACE_MISMATCH"
        assert submit({key: value for key, value in rename.items() if key != "expectedThreadRevision"}, status=409)["error"]["code"] == "REVISION_REQUIRED"
        with ThreadPoolExecutor(max_workers=3) as waits:
            watches = [waits.submit(events, token, cursor, wait=6000)
                       for token, cursor in [(bearer, initial), (bearer, initial), (peer, peer_initial)]]
            time.sleep(.3)
            assert not any(watch.done() for watch in watches)
            accepted = submit(rename)
            batches = [watch.result(timeout=3) for watch in watches]
        assert accepted["replayed"] is False and accepted["outcome"]["state"] == "applied"
        assert accepted["receipt"] == accepted["outcome"]["receipt"]
        assert submit(rename) == accepted | {"replayed": True}
        assert read("/v1/commands/rename-qa") == accepted["outcome"]
        assert submit(rename | {"payload": rename["payload"] | {"title": "Different content"}}, status=409)["error"]["code"] == "IDEMPOTENCY_CONFLICT"
        assert submit(rename | {"commandId": "stale-qa"}, status=409)["error"]["code"] == "REVISION_CONFLICT"
        renamed = read("/v1/threads/alpha-a")
        assert renamed["title"] == "Renamed from Remote" and int(renamed["revision"]) == int(requested["revision"]) + 1
        assert renamed["messages"] == requested["messages"]
        assert batches[0] == batches[1]
        rename_event, = batches[0]["events"]
        assert batches[0]["cursor"] == {"epoch": initial["epoch"], "sequence": 1}
        peer_event, = batches[2]["events"]
        assert peer_event == rename_event | {"cursor": {"epoch": peer_initial["epoch"], "sequence": 1}}
        assert rename_event["workspaceId"] == bootstrap["workspace"]["id"]
        assert rename_event["cursor"] == batches[0]["cursor"] and rename_event["occurredAt"] > 0
        assert rename_event["event"] == {
            "protocolVersion": 1, "hostId": bootstrap["workspace"]["id"], "projectId": project_ids["Alpha"],
            "threadId": "alpha-a", "kind": "thread.changed",
            "payload": {key: renamed[key] for key in ("id", "projectId", "title", "pinned", "archived",
                                                     "updatedAt", "revision", "providerId", "modelId", "model")},
        }
        assert events(bearer, batches[0]["cursor"])["events"] == []
        assert submit(rename | {"commandId": "no-op-rename", "expectedThreadRevision": renamed["revision"]})["replayed"] is False
        assert read("/v1/threads/alpha-a") == renamed
        assert events(bearer, batches[0]["cursor"])["events"] == []

        late = pair(main, tls, pin, exchange, ["chat"])
        late_auth = {"Authorization": "Bearer " + late}
        late_initial = network(tls, "GET", "/v1/bootstrap", pin=pin, fields=late_auth)["cursor"]
        assert late_initial["sequence"] == 0 and events(late, late_initial)["events"] == []
        pin_thread = rename | {"commandId": "pin-qa", "kind": "thread.set_pinned", "expectedThreadRevision": renamed["revision"],
                               "payload": {"threadId": "alpha-a", "pinned": True}}
        assert submit(pin_thread)["replayed"] is False
        pinned = read("/v1/threads/alpha-a")
        assert pinned["pinned"] is True
        changes = events(bearer, initial)
        assert changes["events"][0] == rename_event and changes["cursor"]["sequence"] == 2
        pin_event = changes["events"][1]
        assert pin_event["event"]["payload"]["pinned"] is True
        assert pin_event["event"]["payload"]["revision"] == pinned["revision"]
        late_event, = events(late, late_initial)["events"]
        assert late_event == pin_event | {"cursor": {"epoch": late_initial["epoch"], "sequence": 1}}
        assert submit(pin_thread | {"commandId": "no-op-pin", "expectedThreadRevision": pinned["revision"]})["replayed"] is False
        assert read("/v1/threads/alpha-a") == pinned
        assert events(bearer, changes["cursor"])["events"] == []

        with ThreadPoolExecutor(max_workers=2) as waits:
            peer_cursor = peer_initial | {"sequence": 2}
            ending = waits.submit(events, peer, peer_cursor, wait=6000, status=401)
            staying = waits.submit(events, bearer, changes["cursor"], wait=6000)
            time.sleep(.3)
            assert not ending.done() and not staying.done()
            bridge(main, "remote:device-revoke", OWNER, peer.split(".", 1)[0])
            assert ending.result(timeout=3)["error"]["code"] == "UNAUTHORIZED"
            submit(pin_thread | {"commandId": "unpin-qa", "expectedThreadRevision": pinned["revision"],
                                 "payload": {"threadId": "alpha-a", "pinned": False}})
            last = staying.result(timeout=3)
            assert last["cursor"]["sequence"] == 3 and last["events"][0]["event"]["payload"]["pinned"] is False
        events(peer, peer_cursor, status=401)

        create = {"protocolVersion": 1, "workspaceId": bootstrap["workspace"]["id"], "projectId": project_ids["Beta"],
                  "commandId": "create-qa", "kind": "thread.create",
                  "payload": {"clientThreadId": "temporary-qa", "title": "New paired conversation",
                              "model": {"providerId": "fixture-provider", "modelId": "fixture-model"}}}
        assert submit(create | {"projectId": "missing-project"}, status=403)["error"]["code"] == "PROJECT_MISMATCH"
        assert submit(create | {"payload": create["payload"] | {"model": {"providerId": "fixture-provider", "modelId": "missing"}}},
                      status=409)["error"]["code"] == "MODEL_UNAVAILABLE"
        created = submit(create)
        assert created["replayed"] is False and created["receipt"]["result"]["clientThreadId"] == "temporary-qa"
        latest_id = created["receipt"]["result"]["threadId"]
        assert latest_id != "temporary-qa"
        assert submit(create) == created | {"replayed": True}
        assert submit(create | {"commandId": "create-qa-again"}, status=409)["error"]["code"] == "CLIENT_THREAD_CONFLICT"
        fresh = read("/v1/threads/" + latest_id)
        assert fresh["title"] == "New paired conversation" and fresh["projectId"] == project_ids["Beta"]
        assert fresh["messages"] == [] and fresh["accessMode"] == "ask" and fresh["modelId"] == "fixture-model"
        created_cursor = events(bearer, last["cursor"])
        newest, = created_cursor["events"]
        assert newest["event"]["kind"] == "thread.changed" and newest["event"]["threadId"] == latest_id
        assert newest["event"]["payload"]["title"] == "New paired conversation"
        assert events(bearer, created_cursor["cursor"])["events"] == []
        change_model = rename | {"commandId": "model-qa", "kind": "thread.set_model", "projectId": fresh["projectId"],
            "expectedThreadRevision": fresh["revision"],
            "payload": {"threadId": latest_id, "model": {"providerId": "fixture-provider", "modelId": "other"}}}
        missing_model = {"threadId": latest_id, "model": {"providerId": "fixture-provider", "modelId": "unavailable"}}
        assert submit(change_model | {"payload": missing_model}, status=409)["error"]["code"] == "MODEL_UNAVAILABLE"
        delete = change_model | {"commandId": "delete-qa", "kind": "thread.delete", "payload": {"threadId": latest_id}}
        with inference_fixture() as (model_port, finish, started, canceled):
            bridge(main, "providers:add", {"id": "busy-fixture", "name": "Busy synthetic provider", "kind": "openai-compatible",
                "protocol": "openai-chat", "baseUrl": f"http://127.0.0.1:{model_port}/v1", "apiKey": "",
                "models": [{"id": MODEL, "name": "Busy synthetic model"}]})
            turn = bridge(main, "chat:stream", start_payload({"id": "busy-fixture", "models": [{"id": MODEL}]}, "active-fixture", "Cancel") | {"threadId": latest_id, "useTools": False})
            assert started.wait(5)
            assert submit(change_model, status=409)["error"]["code"] == "THREAD_BUSY"
            assert submit(delete, status=409)["error"]["code"] == "THREAD_BUSY"
            assert bridge(main, "chat:cancel", turn["id"], turn["receipt"]) is True
            assert canceled.wait(5)
        assert submit(change_model)["replayed"] is False
        updated = read("/v1/threads/" + latest_id)
        assert updated["model"] == {"providerId": "fixture-provider", "modelId": "other"}
        model_event, = events(bearer, created_cursor["cursor"])["events"]
        assert model_event["event"]["payload"]["model"] == updated["model"]
        snapshot_before_delete = bridge(main, "conversations:load")
        snapshot_before_delete = bridge(main, "conversations:save", snapshot_before_delete | {
            "activeThreadId": latest_id, "drafts": {latest_id: {"text": "Fixture draft", "attachments": []}},
        })
        current_target = read("/v1/threads/" + latest_id)
        deletion = delete | {"expectedThreadRevision": current_target["revision"]}
        assert submit(deletion | {"projectId": project_ids["Alpha"]}, status=403)["error"]["code"] == "PROJECT_MISMATCH"
        removed = submit(deletion)
        assert removed["replayed"] is False and submit(deletion) == removed | {"replayed": True}
        read("/v1/threads/" + latest_id, status=404)
        deleted_event, = events(bearer, model_event["cursor"])["events"]
        assert deleted_event["event"]["kind"] == "thread.deleted"
        assert deleted_event["event"]["payload"]["threadId"] == latest_id
        assert events(bearer, deleted_event["cursor"])["events"] == []
        assert latest_id not in bridge(main, "conversations:load")["drafts"]
        stale = snapshot_before_delete | {"threads": snapshot_before_delete["threads"] + [{
            "id": "new-local-during-delete", "title": "Created in old desktop view", "createdAt": 100, "messages": [],
        }]}
        stored_after_stale = bridge(main, "conversations:save", stale)
        available = {thread["id"] for thread in stored_after_stale["threads"]}
        assert latest_id not in available and "new-local-during-delete" in available
        assert stored_after_stale["activeThreadId"] != latest_id
        assert "remoteDeletionRevision" not in stored_after_stale


        current = bridge(main, "conversations:load")
        assert "remoteThreadReceipts" not in current
        assert "remoteThreadReceipts" not in bridge(main, "conversations:save", current)
        separate = {"Authorization": "Bearer " + pair(main, tls, pin, exchange, ["chat"])}
        network(tls, "GET", "/v1/commands/rename-qa", pin=pin, fields=separate, status=404)

        configure({"enabled": False})
        configure({"enabled": True})
        assert wait_running(state)["certificatePin"] == pin
        restarted = read("/v1/bootstrap")
        assert {row["name"]: row["id"] for row in restarted["projects"]} == project_ids
        assert restarted["cursor"]["sequence"] == 0 and restarted["cursor"]["epoch"] != initial["epoch"]
        assert events(bearer, last["cursor"]) == {"kind": "reset", "reason": "epoch_changed",
                                                  "cursor": restarted["cursor"], "minimumSequence": 0}
        assert submit(rename)["replayed"] is True
        assert events(bearer, restarted["cursor"])["events"] == []
        alpha.rename(root / "Former Alpha")
        alpha.mkdir()
        assert [row["name"] for row in read("/v1/bootstrap")["projects"]] == ["Beta"]
        read("/v1/threads/alpha-a", status=404)
    with packaged_server(bundle, root, environment, use_fixture_exchange=True) as reopened:
        bridge(reopened, "remote:configure", OWNER, {"enabled": True})
        recovered = wait_running(lambda: bridge(reopened, "remote:state", OWNER))
        assert recovered["certificatePin"] == pin
        assert read("/v1/commands/rename-qa") == accepted["outcome"]
        assert submit(rename)["replayed"] is True
        process_epoch = read("/v1/bootstrap")["cursor"]
        assert process_epoch["sequence"] == 0 and process_epoch["epoch"] != restarted["cursor"]["epoch"]
        assert events(bearer, process_epoch)["events"] == []
        assert submit(create) == created | {"replayed": True}
        assert submit(deletion) == removed | {"replayed": True}
        read("/v1/threads/" + latest_id, status=404)
        desktop = bridge(reopened, "conversations:load")
        assert next(thread for thread in desktop["threads"] if thread["id"] == "alpha-a")["title"] == "Renamed from Remote"
        bridge(reopened, "remote:device-revoke", OWNER, bearer.split(".", 1)[0])
        read("/v1/bootstrap", status=401)


def main():
    parser = ArgumentParser(description=__doc__)
    parser.add_argument("--package", required=True, type=lambda value: Path(value).resolve())
    parser.add_argument("--isolated", type=Path)
    args = parser.parse_args()
    if args.isolated:
        with keyring_daemon():
            verify(args.package, args.isolated)
        return
    with TemporaryDirectory(prefix="am-read-") as directory:
        root = Path(directory)
        subprocess.run(["dbus-run-session", "--", sys.executable, str(Path(__file__).resolve()),
                        "--package", args.package, "--isolated", root], env=private_env(root / "env"),
                       check=True, timeout=100)
    print("Packaged Remote verified scoped creation, rename, pin, model and delete, durable receipts, multi-client replay, revocation, and epoch reset.")


if __name__ == "__main__":
    main()
