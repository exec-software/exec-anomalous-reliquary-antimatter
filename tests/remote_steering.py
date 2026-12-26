"""Drive paired steering through pinned TLS and private synthetic provider rounds."""

from argparse import ArgumentParser
import json
import os
from pathlib import Path
import subprocess
import sys
from tempfile import TemporaryDirectory
from urllib.parse import urlencode

from chat_partial_recovery import Run
from chat_steering import Reply, fixture
from elf_package import HOST, bridge, packaged_server, private_env, unused_port
from image_preview import choose
from keyring import keyring_daemon
from local_chat import MODEL, add_source
from movie_workbench import OWNER
from remote_readonly import pair
from remote_tls_host import network, wait_running
from workspace_bridge import create_threads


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
    plans = {"Paired fixture": [paired, Reply.ready("paired ending")],
             "Desktop fixture": [desktop, Reply.ready("desktop ending")]}

    with fixture(plans) as (endpoint, seen), packaged_server(bundle, root, env, use_fixture_exchange=True) as port:
        create_threads(port, "paired", "desktop")
        for thread in ("paired", "desktop"):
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

        snapshot = get("/v1/bootstrap", owner)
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
        assert acknowledgements == [{"requestId": "wire-run", "commandId": "steer-private"}]
        observer_cursor, observed = await_event(observer, observer_cursor, "turn.finished", "wire-run")
        assert not any(event["kind"] == "steer.acknowledged" for event in observed)
        assert instruction not in json.dumps(updates + observed)
        request = seen["Paired fixture"]
        assert len(request) == 2 and instruction in json.dumps(request[1], ensure_ascii=False)
        transcript = get("/v1/threads/paired", owner)
        assert [row["id"] for row in transcript["messages"]] == ["wire-user", "wire-reply"]
        assert transcript["messages"][-1]["content"] == "paired prefix\n\npaired ending"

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

        assert post(steer) == accepted | {"replayed": True}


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
    print("Paired queued and immediate steering used the native provider, preserved the reply, and acknowledged only the initiating device.")


if __name__ == "__main__":
    main()
