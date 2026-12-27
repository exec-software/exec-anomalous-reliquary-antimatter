"""Drive paired steering through pinned TLS and private synthetic provider rounds."""

from argparse import ArgumentParser
import json
import os
from pathlib import Path
import subprocess
import sys
from tempfile import TemporaryDirectory
from urllib.parse import urlencode
from uuid import uuid4

from chat_partial_recovery import Run, stored_thread
from chat_steering import Reply, fixture
from desktop_window_actions import until
from elf_package import HOST, bridge, packaged_server, private_env, unused_port
from image_preview import choose
from keyring import keyring_daemon
from local_chat import MODEL, add_source
from movie_workbench import OWNER
from remote_readonly import pair
from remote_tls_host import network, wait_running
from workspace_bridge import create_threads


def queue(common, request_id, note):
    identifier = str(uuid4())
    return common | {"commandId": identifier, "kind": "turn.steer",
                     "payload": {"requestId": request_id, "clientNoteId": identifier, "note": note, "now": False}}


def control(queued, *, send=False):
    request = queued["payload"]
    payload = {"requestId": request["requestId"], "guidanceId": request["clientNoteId"]}
    if send:
        payload.update(note=request["note"], now=True)
    return queued | {"commandId": str(uuid4()), "kind": "turn.steer" if send else "turn.unsteer", "payload": payload}


def verify(bundle, root):
    exchange, profile, workspace = (root / name for name in ("exchange", "profile", "Paired Workspace"))
    for directory in (exchange, profile, workspace):
        directory.mkdir(mode=0o700)
    for name, value in {"window-authority": OWNER, "remote-pairing-window": "f" * 48}.items():
        marker = exchange / name
        marker.write_text(value)
        marker.chmod(0o600)
    env = os.environ | {"ANTIMATTER_KEYRING": "on", "ANTIMATTER_STATE_DIR": str(profile),
                        "ANTIMATTER_FOLDER_EXCHANGE": str(exchange)}
    address = unused_port()
    paired = Reply("paired prefix")
    desktop = Reply("desktop prefix")
    controls = Reply("First 🪐")
    resumed = Reply("Next round")
    stopped = Reply("Before Stop")
    revoked = Reply("Before revocation")
    plans = {"Paired fixture": [paired, Reply.ready("paired ending")],
             "Desktop fixture": [desktop, Reply.ready("desktop ending")],
             "Controlled fixture": [controls, resumed], "Stopped fixture": [stopped], "Revoked fixture": [revoked]}

    with fixture(plans, hold_timeout=60) as (endpoint, seen), packaged_server(bundle, root, env, use_fixture_exchange=True) as port:
        threads = ("paired", "desktop", "controls", "stopped", "revoked")
        create_threads(port, *threads)
        for thread in threads:
            choose(port, exchange, thread, workspace)
        source = add_source(port, endpoint, MODEL)
        bridge(port, "remote:configure", OWNER, {"enabled": True, "address": HOST, "port": address})
        pin = wait_running(lambda: bridge(port, "remote:state", OWNER))["certificatePin"]
        owner = pair(port, address, pin, exchange, ["chat"])
        observer = pair(port, address, pin, exchange, ["chat"])
        approvals_only = pair(port, address, pin, exchange, ["approvals"])

        def get(path, token):
            return network(address, "GET", path, pin=pin, fields={"Authorization": "Bearer " + token})

        def post(command, token=owner, status=202):
            return network(address, "POST", "/v1/commands", pin=pin, fields={"Authorization": "Bearer " + token},
                           body=command, status=status)

        def replay(token, cursor, wait=0):
            query = urlencode({"epoch": cursor["epoch"], "after": cursor["sequence"], "waitMs": wait})
            return get("/v1/events?" + query, token)

        def await_event(token, cursor, kind, value):
            collected = []
            for _ in range(8):
                page = replay(token, cursor, 2500)
                cursor = page["cursor"]
                collected.extend(row["event"] for row in page["events"])
                if any(event["kind"] == kind and value in event["payload"].values() for event in collected):
                    return cursor, collected
            raise AssertionError(f"Missing {kind} for {value!r}")

        def guidance(thread, token):
            direct = get("/v1/threads/" + thread, token)["messages"][-1]
            selected = get("/v1/bootstrap?threadId=" + thread, token)["selectedThread"]["messages"][-1]
            assert direct["role"] == "assistant" and direct["id"] == selected["id"]
            notes = direct.get("typedGuidance", [])
            assert notes == selected.get("typedGuidance", [])
            return [(row["id"], row["text"], row["status"], row["contentOffset"]) for row in notes]

        def hidden(thread, token, *private):
            wire = json.dumps([get("/v1/threads/" + thread, token),
                               get("/v1/bootstrap?threadId=" + thread, token)], ensure_ascii=False)
            assert all(item not in wire for item in private)

        snapshot = get("/v1/bootstrap", owner)
        assert snapshot["supportsSteeringControls"] is True
        owner_cursor = snapshot["cursor"]
        observer_cursor = get("/v1/bootstrap", observer)["cursor"]
        primary = next(thread for thread in snapshot["conversations"] if thread["id"] == "paired")
        common = {"protocolVersion": 1, "workspaceId": snapshot["workspace"]["id"], "projectId": primary["projectId"]}
        start = common | {"commandId": "start", "kind": "turn.start", "expectedThreadRevision": primary["revision"],
                          "payload": {"threadId": "paired", "requestId": "wire-run", "userMessageId": "wire-user",
                                      "responseMessageId": "wire-reply", "model": {"providerId": source["id"], "modelId": MODEL},
                                      "content": "Paired fixture", "attachmentIds": [], "accessMode": "read"}}
        post(start)
        owner_cursor, _ = await_event(owner, owner_cursor, "text.delta", "paired prefix")
        pending = queue(common, "wire-run", "Withdraw this phone note")
        note_id = pending["commandId"]
        remove = control(pending)
        for command, overrides in (
            (pending, {"clientNoteId": str(uuid4())}),
            (pending, {"now": True}),
            (pending, {"guidanceId": note_id}),
            (remove, {"guidanceId": None}),
            (remove, {"guidanceId": ""}),
        ):
            invalid = command | {"payload": command["payload"] | overrides}
            assert post(invalid, status=400)["error"]["code"] == "INVALID_REQUEST"
        for bad_id in ("not-a-uuid", "A" * 8 + "-1234-1234-1234-123456789abc"):
            invalid = pending | {"commandId": bad_id, "payload": pending["payload"] | {"clientNoteId": bad_id}}
            assert post(invalid, status=400)["error"]["code"] == "INVALID_REQUEST"

        accepted_queue = post(pending)
        assert post(pending) == accepted_queue | {"replayed": True}
        assert guidance("paired", owner) == [(note_id, pending["payload"]["note"], "queued", len(paired.text))]
        hidden("paired", observer, note_id, pending["payload"]["note"])
        assert post(remove, observer, 403)["error"]["code"] == "TURN_OWNERSHIP"
        assert post(remove, approvals_only, 403)["error"]["code"] == "CAPABILITY_REQUIRED"
        unknown = remove | {"payload": remove["payload"] | {"requestId": "wrong-run"}}
        assert post(unknown, status=404)["error"]["code"] == "TURN_NOT_FOUND"
        removed = post(remove)
        assert removed["outcome"]["state"] == "applied" and post(remove) == removed | {"replayed": True}
        changed_id = remove | {"payload": remove["payload"] | {"guidanceId": str(uuid4())}}
        assert post(changed_id, status=409)["error"]["code"] == "IDEMPOTENCY_CONFLICT"
        assert post(control(pending), status=409)["error"]["code"] == "STEER_CHANGED"
        assert post(pending) == accepted_queue | {"replayed": True}
        assert guidance("paired", owner) == [(note_id, pending["payload"]["note"], "cancelled", len(paired.text))]

        instruction = "Synthetic paired instruction ☀"
        steer = common | {"commandId": "steer-private", "kind": "turn.steer",
                          "payload": {"requestId": "wire-run", "note": instruction, "now": True}}
        assert post(steer, observer, 403)["error"]["code"] == "TURN_OWNERSHIP"
        assert post(steer, approvals_only, 403)["error"]["code"] == "CAPABILITY_REQUIRED"
        invalid = steer | {"payload": steer["payload"] | {"now": "true"}}
        assert post(invalid, status=400)["error"]["code"] == "INVALID_REQUEST"
        oversized = steer | {"payload": steer["payload"] | {"note": "💫" * 16385}}
        assert post(oversized, status=413)["error"]["code"] == "LIMIT_EXCEEDED"
        accepted = post(steer)
        assert accepted["receipt"]["requestId"] == "wire-run" and accepted["outcome"]["state"] == "applied"
        assert post(steer) == accepted | {"replayed": True}
        changed = steer | {"payload": steer["payload"] | {"note": "Changed note"}}
        assert post(changed, status=409)["error"]["code"] == "IDEMPOTENCY_CONFLICT"
        owner_cursor, updates = await_event(owner, owner_cursor, "turn.finished", "wire-run")
        acknowledgements = [event["payload"] for event in updates if event["kind"] == "steer.acknowledged"]
        assert acknowledgements == [{"requestId": "wire-run", "commandId": identifier}
                                    for identifier in (note_id, "steer-private")]
        observer_cursor, observed = await_event(observer, observer_cursor, "turn.finished", "wire-run")
        assert not any(event["kind"] == "steer.acknowledged" for event in observed)
        assert instruction not in json.dumps(updates + observed, ensure_ascii=False)
        assert note_id not in json.dumps(observed) and pending["payload"]["note"] not in json.dumps(updates + observed)
        request = seen["Paired fixture"]
        assert len(request) == 2 and instruction in json.dumps(request[1], ensure_ascii=False)
        assert pending["payload"]["note"] not in json.dumps(request)
        transcript = get("/v1/threads/paired", owner)
        assert [row["id"] for row in transcript["messages"]] == ["wire-user", "wire-reply"]
        assert transcript["messages"][-1]["content"] == "paired prefix\n\npaired ending"
        late = control(pending)
        assert post(late, observer, 404)["error"]["code"] == "TURN_NOT_FOUND"
        finished = post(late)
        assert finished["outcome"]["state"] == finished["receipt"]["disposition"] == "already_finished"
        assert post(late) == finished | {"replayed": True}

        assert bridge(port, "chat:renderer-ready", OWNER, "desktop-steering") is True
        view = Run(port, source, "desktop-steering", "Desktop fixture", "desktop-answer", "desktop")
        owner_cursor, _ = await_event(owner, owner_cursor, "text.delta", "desktop prefix")
        desktop_note = "Synthetic queued desktop instruction"
        queued = common | {"commandId": "desktop-queue", "kind": "turn.steer",
                           "payload": {"requestId": "desktop-answer", "note": desktop_note, "now": False}}
        post(queued, observer)
        observer_cursor, _ = await_event(observer, observer_cursor, "steer.acknowledged", "desktop-queue")
        assert not any(row["event"]["kind"] == "steer.acknowledged" for row in replay(owner, owner_cursor)["events"])
        assert len(seen["Desktop fixture"]) == 1
        desktop.release.set()
        view.done("complete")
        assert view.content == "desktop prefix\n\ndesktop ending"
        assert desktop_note in json.dumps(seen["Desktop fixture"][1])
        assert all(note not in (profile / "conversations.json").read_text() for note in (instruction, desktop_note))

        # Both phones can steer a desktop run. Neither inherits a desktop note or the other's controls.
        run_id = "controls-answer"
        view = Run(port, source, "desktop-steering", "Controlled fixture", run_id, "controls")
        owner_cursor, _ = await_event(owner, owner_cursor, "text.delta", controls.text)
        observer_cursor, _ = await_event(observer, observer_cursor, "text.delta", controls.text)
        private = "Keep this desktop draft private"
        assert view.invoke("chat:steer", private, False)
        local_note, = stored_thread(port, "controls")["messages"][-1]["meta"]["typedGuidance"]
        for device in (owner, observer):
            hidden("controls", device, private, local_note["id"])
        guessed = common | {"kind": "turn.unsteer", "commandId": "cancel-local",
                            "payload": {"requestId": run_id, "guidanceId": local_note["id"]}}
        assert post(guessed, status=409)["error"]["code"] == "STEER_CHANGED"
        competing = queue(common, run_id, "Another device cannot replace the pending note")
        legacy_now = common | {"kind": "turn.steer", "commandId": "other-device-now",
                               "payload": {"requestId": run_id, "note": "Unrelated immediate note", "now": True}}
        for command in (competing, legacy_now):
            assert post(command, status=409)["error"]["code"] == "STEER_CHANGED"
        assert view.invoke("chat:steer-cancel")

        previous = queue(common, run_id, "Superseded phone note")
        current = queue(common, run_id, "  Deliver the revised phone note  ")
        text = current["payload"]["note"].strip()
        post(previous)
        post(current)
        # A delayed click on the desktop's old bubble cannot take control
        # of a phone note in the same slot, even with the current text.
        assert view.invoke("chat:steer-cancel", local_note["id"]) is False
        assert view.invoke("chat:steer", private, True, local_note["id"]) is False
        assert view.invoke("chat:steer", text, True, local_note["id"]) is False
        assert view.invoke("chat:steer-cancel") is False
        assert stored_thread(port, "controls")["messages"][-1]["meta"]["typedGuidance"] == [
            {**local_note, "status": "cancelled"}
        ]
        send = control(current, send=True)
        for command in (competing, legacy_now, control(current), send):
            assert post(command, observer, 409)["error"]["code"] == "STEER_CHANGED"
        for command in (control(previous), control(previous, send=True),
                        send | {"payload": send["payload"] | {"note": "Different text"}}):
            assert post(command, status=409)["error"]["code"] == "STEER_CHANGED"
        offset = len(controls.text.encode("utf-16-le")) // 2
        replaced = (previous["commandId"], previous["payload"]["note"], "replaced", offset)
        assert guidance("controls", owner) == [replaced, (current["commandId"], text, "queued", offset)]
        concealed = (private, local_note["id"], previous["commandId"], current["commandId"],
                     previous["payload"]["note"], text)
        hidden("controls", observer, *concealed)
        assert len(seen["Controlled fixture"]) == 1
        owner_cursor, events = await_event(owner, owner_cursor, "steer.acknowledged", current["commandId"])
        assert any(event["kind"] == "thread.changed" and event["threadId"] == "controls" for event in events)

        accepted_send = post(send)
        assert post(send) == accepted_send | {"replayed": True}
        combined = controls.text + "\n\n" + resumed.text
        until(lambda: view.poll() == "running" and view.content == combined, "promoted phone note", timeout=8)
        assert not controls.release.is_set()
        assert post(control(current), status=409)["error"]["code"] == "STEER_CHANGED"
        resumed.release.set()
        view.done("complete")
        assert view.content == combined
        assert guidance("controls", owner) == [replaced, (current["commandId"], text, "delivered", offset)]
        hidden("controls", observer, *concealed)
        hidden("controls", owner, private, local_note["id"])
        observer_wire = json.dumps(replay(observer, observer_cursor), ensure_ascii=False)
        assert all(item not in observer_wire for item in concealed)
        owner_wire = json.dumps([events, replay(owner, owner_cursor)], ensure_ascii=False)
        assert all(item not in owner_wire for item in (private, local_note["id"], previous["payload"]["note"], text))
        first, second = seen["Controlled fixture"]
        assert second["messages"][-1] == {"role": "user", "content": text}
        assert all(item not in json.dumps([first, second]) for item in (private, previous["payload"]["note"]))
        assert post(steer) == accepted | {"replayed": True}

        # A stopped turn reports undelivered so the owner can restore its draft.
        view = Run(port, source, "desktop-steering", "Stopped fixture", "stopped-answer", "stopped")
        owner_cursor, _ = await_event(owner, owner_cursor, "text.delta", stopped.text)
        draft = queue(common, "stopped-answer", "Restore to the original phone")
        post(draft)
        assert view.invoke("chat:cancel")
        view.done("cancelled")
        stopped.release.set()
        assert guidance("stopped", owner) == [(draft["commandId"], draft["payload"]["note"], "undelivered", len(stopped.text))]
        hidden("stopped", observer, draft["commandId"], draft["payload"]["note"])

        # A revoked phone's pending note cannot act on a later step.
        view = Run(port, source, "desktop-steering", "Revoked fixture", "revoked-answer", "revoked")
        owner_cursor, _ = await_event(owner, owner_cursor, "text.delta", revoked.text)
        withdrawn = queue(common, "revoked-answer", "Withdraw on revocation")
        post(withdrawn)
        bridge(port, "remote:device-revoke", OWNER, owner.split(".", 1)[0])
        assert post(send, status=401)["error"]["code"] == "UNAUTHORIZED"
        revoked.release.set()
        view.done("complete")
        assert view.content == revoked.text and len(seen["Revoked fixture"]) == 1
        on_disk = (profile / "conversations.json").read_text()
        for command in (pending, previous, current, draft, withdrawn):
            assert command["payload"]["note"].strip() not in on_disk

        # Pairing the same display name again creates a new device identity.
        renewed = pair(port, address, pin, exchange, ["chat"])
        assert renewed.split(".", 1)[0] != owner.split(".", 1)[0]
        hidden("controls", renewed, *concealed)
        hidden("paired", renewed, note_id, pending["payload"]["note"])
        hidden("revoked", renewed, withdrawn["commandId"], withdrawn["payload"]["note"])


def main():
    parser = ArgumentParser(description=__doc__)
    parser.add_argument("--package", required=True, type=lambda value: Path(value).resolve())
    parser.add_argument("--isolated", type=Path)
    args = parser.parse_args()
    if args.isolated:
        with keyring_daemon():
            verify(args.package, args.isolated)
        return
    with TemporaryDirectory(prefix="paired-steering-") as directory:
        root = Path(directory)
        subprocess.run(["dbus-run-session", "--", sys.executable, str(Path(__file__).resolve()),
                        "--package", args.package, "--isolated", root], check=True, timeout=100,
                       env=private_env(root / "env"))
    print("Paired steering preserved private desktop notes, isolated phone controls and delivered only the promoted note.")


if __name__ == "__main__":
    main()
