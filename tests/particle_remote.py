#!/usr/bin/env python3
"""Check Particle turn exclusion and project-scoped device events on the packaged ELF."""

from argparse import ArgumentParser, SUPPRESS
import json
import os
from pathlib import Path
import subprocess
import sys
from tempfile import TemporaryDirectory
from threading import Event

from desktop_window_actions import until
from elf_package import HOST, bridge, packaged_server, private_env, unused_port
from image_preview import choose
from keyring import keyring_daemon
from local_chat import MODEL, inference_fixture
from movie_media import private_dir, put_private
from movie_workbench import OWNER
from remote_readonly import pair
from remote_tls_host import authenticate_events, network, wait_running
from workspace_bridge import create_threads


def verify(bundle, root):
    profile = private_dir(root / "profile")
    exchange = private_dir(root / "exchange")
    project = private_dir(root / "Visible Workspace")
    put_private(exchange / "window-authority", OWNER.encode())
    put_private(exchange / "remote-pairing-window", b"f" * 48)
    env = dict(os.environ) | {
        "ANTIMATTER_KEYRING": "on", "ANTIMATTER_STATE_DIR": str(profile),
        "ANTIMATTER_FOLDER_EXCHANGE": str(exchange), "ANTIMATTER_SESSION_DIR": str(exchange),
        "ANTIMATTER_RESTORE_REMOTE": "1",
    }
    started, release = Event(), Event()
    with (inference_fixture(metadata_sent=started, release_measured=release, workspace_tools=True) as fixture,
          packaged_server(bundle, root, env, use_fixture_exchange=True, startup_timeout=90) as app):
        provider, finish, _, _ = fixture
        descriptor = profile / "particle-history.json"
        discovery = until(lambda: json.loads(descriptor.read_bytes()), "Particle discovery", 15)
        create_threads(app, "shared", "unbound")
        choose(app, exchange, "shared", project)
        model = {"providerId": "paired-fixture", "modelId": MODEL}
        bridge(app, "providers:add", {
            "id": model["providerId"], "name": "Paired fixture", "kind": "openai-compatible",
            "protocol": "openai-chat", "baseUrl": f"http://{HOST}:{provider}/v1", "apiKey": "",
            "models": [{"id": MODEL, "name": "Fixture model"}],
        })
        tls = unused_port()
        bridge(app, "remote:configure", OWNER, {"address": HOST, "port": tls, "enabled": True})
        pin = wait_running(lambda: bridge(app, "remote:state", OWNER))["certificatePin"]
        device = pair(app, tls, pin, exchange, ["chat"])

        def phone(path, command=None, status=200):
            return network(tls, "GET" if command is None else "POST", path, pin=pin, body=command,
                           fields={"Authorization": "Bearer " + device}, status=status)

        def particle(thread, turn=None, status=200):
            path = f"/v1/chats/{thread}" + ("" if turn is None else "/turn")
            return network(discovery["port"], "GET" if turn is None else "POST", path, body=turn,
                           fields={"Authorization": "Bearer " + discovery["token"]}, status=status)

        def events(cursor):
            return authenticate_events(tls, pin, device, epoch=cursor["epoch"], after=cursor["sequence"])

        initial = phone("/v1/bootstrap")
        shared, = initial["conversations"]
        assert shared["id"] == "shared"
        command = {
            "protocolVersion": 1, "workspaceId": initial["workspace"]["id"], "projectId": shared["projectId"],
            "kind": "turn.start", "commandId": "paired-start", "expectedThreadRevision": shared["revision"],
            "payload": {"threadId": "shared", "requestId": "paired-run", "userMessageId": "phone-user",
                        "responseMessageId": "phone-answer", "model": model, "content": "Measured",
                        "accessMode": "read", "attachmentIds": []},
        }
        turn = {"user": "Continue from the terminal", "assistant": "Terminal answer"}
        try:
            assert phone("/v1/commands", command, 202)["outcome"]["state"] == "applied"
            assert started.wait(10), "The paired provider did not start"
            # Read the current revision while the provider is paused, so a
            # stale revision cannot accidentally satisfy the busy assertion.
            active = particle("shared")
            error = particle("shared", turn | {"revision": active["revision"]}, 409)["error"]
            assert "active turn" in error["message"]
            assert particle("shared") == active
        finally:
            finish.set()
            release.set()

        def completed():
            snapshot = phone("/v1/bootstrap")
            return snapshot if not snapshot["activeTurns"] else None

        settled = until(completed, "completion of the paired turn", 20)
        before = particle("shared")
        assert before["messages"] == [{"role": "user", "content": "Measured"},
                                       {"role": "assistant", "content": "Hello ☀ from NIL"}]
        saved = particle("shared", turn | {"revision": before["revision"]})
        assert saved["revision"] == before["revision"] + 1
        replay = events(settled["cursor"])
        record, = replay["events"]
        event = record["event"]
        assert event["kind"] == "thread.changed" and event["threadId"] == shared["id"]
        assert record["workspaceId"] == initial["workspace"]["id"] and event["projectId"] == shared["projectId"]
        assert int(event["payload"]["revision"]) == saved["revision"]
        assert "messages" not in event["payload"] and turn["assistant"] not in json.dumps(event)
        detail = phone("/v1/threads/shared")
        assert int(detail["revision"]) == saved["revision"]
        assert [item["content"] for item in detail["messages"]] == [
            "Measured", "Hello ☀ from NIL", turn["user"], turn["assistant"],
        ]
        # The terminal update must preserve the paired command's replay receipt.
        assert phone("/v1/commands", command, 202)["replayed"] is True

        # An unbound chat is visible to the desktop, even while a phone is paired.
        local = bridge(app, "remote:conversation-changes", OWNER, "", 0)["cursor"]
        private = {"user": "Local question", "assistant": "Local answer", "revision": particle("unbound")["revision"]}
        particle("unbound", private)
        update = bridge(app, "remote:conversation-changes", OWNER, local["epoch"], local["sequence"])
        assert update["changes"] == [{"threadId": "unbound", "kind": "turn"}]
        assert events(replay["cursor"])["events"] == []
        assert [row["id"] for row in phone("/v1/bootstrap")["conversations"]] == ["shared"]
        phone("/v1/threads/unbound", status=404)


if __name__ == "__main__":
    parser = ArgumentParser(description=__doc__)
    parser.add_argument("--package", type=Path, required=True)
    parser.add_argument("--isolated", type=Path, help=SUPPRESS)
    args = parser.parse_args()
    if not __debug__:
        parser.error("Python assertions must be enabled")
    if args.isolated:
        assert Path.home() == args.isolated / "env/home" and "DBUS_SESSION_BUS_ADDRESS" in os.environ
        with keyring_daemon():
            verify(args.package, args.isolated)
    else:
        with TemporaryDirectory(prefix="am-particle-pair-") as directory:
            root = Path(directory)
            subprocess.run(["dbus-run-session", "--", sys.executable, str(Path(__file__).resolve()),
                            "--package", args.package.resolve(strict=True), "--isolated", root],
                           env=private_env(root / "env"), check=True, timeout=160)
        print("Particle respected a live paired turn and notified the device only for the confirmed project.")
