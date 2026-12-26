"""Qualify paired Chat creation in an independently confirmed Code workspace."""

from argparse import ArgumentParser
import json
import os
from pathlib import Path
import stat
import subprocess
import sys
from tempfile import TemporaryDirectory

from elf_package import HOST, bridge, packaged_server, private_env, unused_port
from image_preview import choose
from keyring import keyring_daemon
from movie_media import private_dir, put_private
from movie_workbench import OWNER
from remote_readonly import pair
from remote_tls_host import network, wait_running


def verify(package, room):
    profile = private_dir(room / "profile")
    exchange = private_dir(room / "exchange")
    selected = private_dir(room / "Chosen Code folder")
    alternate = private_dir(room / "Registered, not opened")
    for name, value in {"window-authority": OWNER, "remote-pairing-window": "f" * 48}.items():
        put_private(exchange / name, value.encode())
    env = os.environ | {"ANTIMATTER_STATE_DIR": str(profile), "ANTIMATTER_KEYRING": "off"}
    # The standalone path picker records the same independently confirmed Code default.
    with packaged_server(package, room, env) as app:
        bridge(app, "setup:complete")
        for workspace in (selected, alternate):
            picker = bridge(app, "workspace:begin-pick", None, "code")
            assert picker["mode"] == "path"
            assert bridge(app, "workspace:finish-pick", picker["id"], str(workspace)) == str(workspace)
        opened = bridge(app, "env:open", str(selected))
        confirmation = {"path": str(selected), "confirmed": True, "available": True, "identity": opened["identity"]}
        assert bridge(app, "mcp:workspaceState") == confirmation
        assert bridge(app, "conversations:load")["threads"] == []

    tls = unused_port()
    remote_env = env | {"ANTIMATTER_KEYRING": "on", "ANTIMATTER_FOLDER_EXCHANGE": str(exchange)}
    with keyring_daemon(), packaged_server(package, room, remote_env, use_fixture_exchange=True) as app:
        bridge(app, "providers:add", {"id": "synthetic", "name": "Fixture source", "kind": "llama-cpp",
            "protocol": "openai-chat", "baseUrl": "http://127.0.0.1:37371/v1", "apiKey": "",
            "models": [{"id": "synthetic-model", "name": "Fixture model"}]})
        bridge(app, "remote:configure", OWNER, {"address": HOST, "port": tls, "enabled": True})
        pin = wait_running(lambda: bridge(app, "remote:state", OWNER))["certificatePin"]
        limited = pair(app, tls, pin, exchange, ["approvals"])
        network(tls, "GET", "/v1/bootstrap", pin=pin, fields={"Authorization": f"Bearer {limited}"}, status=403)
        bearer = pair(app, tls, pin, exchange, ["chat"])
        authorization = {"Authorization": f"Bearer {bearer}"}

        def read(route="/v1/bootstrap", status=200):
            return network(tls, "GET", route, pin=pin, fields=authorization, status=status)

        def submit(document, status=202):
            return network(tls, "POST", "/v1/commands", pin=pin, fields=authorization, body=document, status=status)

        first = read()
        project, = first["projects"]
        assert project["name"] == selected.name and project["isDefault"] is True
        assert first["conversations"] == [] and "selectedThread" not in first
        assert str(selected) not in json.dumps(first) and opened["identity"] not in json.dumps(first)
        scope = {"protocolVersion": 1, "workspaceId": first["workspace"]["id"], "projectId": project["id"]}

        def create(command_id, status=202):
            return submit(scope | {"commandId": command_id, "kind": "thread.create", "payload": {
                "clientThreadId": command_id, "title": "Paired synthetic conversation",
                "model": {"providerId": "synthetic", "modelId": "synthetic-model"},
            }}, status=status)

        def delete(thread_id, command_id):
            thread = read("/v1/threads/" + thread_id)
            submit(scope | {"commandId": command_id, "kind": "thread.delete",
                "expectedThreadRevision": thread["revision"], "payload": {"threadId": thread_id}})
            read("/v1/threads/" + thread_id, status=404)

        saved_file = profile / "conversations.json"
        assert not saved_file.exists()
        thread_id = create("before-any-chat")["receipt"]["result"]["threadId"]
        assert stat.S_IMODE(saved_file.stat().st_mode) == 0o600
        first_save = json.loads(saved_file.read_bytes())
        assert first_save["revision"] == 1 and [row["id"] for row in first_save["threads"]] == [thread_id]
        assert create("before-any-chat")["receipt"]["result"]["threadId"] == thread_id
        assert json.loads(saved_file.read_bytes()) == first_save
        thread = read("/v1/threads/" + thread_id)
        assert thread["projectId"] == project["id"] and thread["messages"] == [] and thread["accessMode"] == "ask"
        assert bridge(app, "mcp:workspaceState", thread_id) == confirmation
        assert read()["projects"] == [project]

        stored = bridge(app, "conversations:load")
        other = {"id": "other-active-chat", "title": "Other workspace", "createdAt": 1, "messages": []}
        bridge(app, "conversations:save", stored | {"threads": [*stored["threads"], other], "activeThreadId": other["id"]})
        choose(app, exchange, other["id"], alternate)
        both = read()
        assert [row["name"] for row in both["projects"]] == [selected.name, alternate.name]
        assert [row["isDefault"] for row in both["projects"]] == [True, False]
        assert both["selectedThread"]["id"] == other["id"]

        delete(thread_id, "delete-last-chat-in-default")
        after = read()
        assert after["projects"][0] == project
        assert all(row["projectId"] != project["id"] for row in after["conversations"])
        again = create("recreate-after-delete")["receipt"]["result"]["threadId"]
        assert read("/v1/threads/" + again)["projectId"] == project["id"]
        delete(again, "delete-recreated-chat")

        selected.rename(room / "Original Code folder")
        selected.mkdir(mode=0o700)
        assert bridge(app, "mcp:workspaceState")["available"] is False
        assert [row["name"] for row in read()["projects"]] == [alternate.name]
        assert create("stale-root", 403)["error"]["code"] == "PROJECT_MISMATCH"
        choose(app, exchange, other["id"], selected)
        replacement, formerly_bound = read()["projects"]
        assert replacement["name"] == selected.name and replacement["id"] != project["id"]
        assert replacement["isDefault"] and formerly_bound == both["projects"][1]
        assert create("replaced-root", 403)["error"]["code"] == "PROJECT_MISMATCH"

        bridge(app, "remote:device-revoke", OWNER, bearer.split(".", 1)[0])
        assert create("revoked-device", 401)["error"]["code"] == "UNAUTHORIZED"
        read(status=401)


if __name__ == "__main__":
    parser = ArgumentParser(description=__doc__)
    parser.add_argument("--package", type=Path, required=True)
    parser.add_argument("--isolated", type=Path)
    args = parser.parse_args()
    if args.isolated:
        verify(args.package.resolve(), args.isolated)
    else:
        with TemporaryDirectory(prefix="am-remote-default-") as directory:
            root = Path(directory)
            subprocess.run(["dbus-run-session", "--", sys.executable, Path(__file__).resolve(),
                            "--package", args.package.resolve(), "--isolated", root],
                           env=private_env(root / "env"), check=True, timeout=100)
        print("Packaged Remote verified a confirmed default through empty, deleted, replaced, and revoked states.")
