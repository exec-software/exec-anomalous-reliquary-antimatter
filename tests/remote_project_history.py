"""Qualify Remote project history with a private host and synthetic paired devices."""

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
from movie_media import private_dir, put_private
from movie_workbench import OWNER
from remote_readonly import pair
from remote_tls_host import network, wait_running
from workspace_bridge import create_threads


def choose_code(app, exchange, folder, *, opened=True):
    picker = bridge(app, "workspace:begin-pick", None, "code", OWNER)
    assert picker["mode"] == "native"
    details = folder.stat()
    identity = f"{details.st_dev}:{details.st_ino}"
    put_private(exchange / "folder-reply", json.dumps({
        "id": picker["id"], "kind": "verified-directory", "path": str(folder), "identity": identity, "error": "",
    }).encode())
    assert bridge(app, "workspace:poll-pick", picker["id"], "code", OWNER) == {"done": True, "path": str(folder)}
    if opened:
        assert bridge(app, "env:open", str(folder))["identity"] == identity
    return identity


def verify(package, room):
    profile, exchange = [private_dir(room / name) for name in ("profile", "exchange")]
    history_file = profile / "remote" / "project-roots.json"
    first, second, task, unrelated = [private_dir(room / name) for name in (
        "First default", "Second default", "Former confirmed chat", "Local registration only",
    )]
    for name, value in {"window-authority": OWNER, "remote-pairing-window": "f" * 48}.items():
        put_private(exchange / name, value.encode())
    env = os.environ | {
        "ANTIMATTER_KEYRING": "on", "ANTIMATTER_STATE_DIR": str(profile),
        "ANTIMATTER_FOLDER_EXCHANGE": str(exchange), "ANTIMATTER_SESSION_DIR": str(exchange),
        "ANTIMATTER_RESTORE_REMOTE": "1",
    }
    tls = unused_port()

    def call(token, method, route, status=200, body=None):
        fields = {"Authorization": f"Bearer {token}"} if token else {}
        return network(tls, method, route, pin=pin, fields=fields, status=status, body=body)

    def bootstrap(token):
        snapshot = call(token, "GET", "/v1/bootstrap")
        wire = json.dumps(snapshot)
        for folder in (first, second, task, unrelated):
            assert str(folder) not in wire
            folder_stat = folder.stat()
            assert f"{folder_stat.st_dev}:{folder_stat.st_ino}" not in wire
        return snapshot

    def create(credential, project, command_id, status=202):
        return call(credential, "POST", "/v1/commands", status, scope | {
            "projectId": project["id"], "commandId": command_id, "kind": "thread.create",
            "payload": {"clientThreadId": command_id, "title": "Fixture paired chat",
                        "model": {"providerId": "fixture-source", "modelId": "fixture-model"}},
        })

    def delete(credential, project, thread, command_id):
        request = call(credential, "GET", "/v1/threads/" + thread)
        call(credential, "POST", "/v1/commands", 202, scope | {
            "projectId": project["id"], "commandId": command_id, "kind": "thread.delete",
            "expectedThreadRevision": request["revision"], "payload": {"threadId": thread},
        })
        call(credential, "GET", "/v1/threads/" + thread, 404)

    with keyring_daemon():
        with packaged_server(package, room, env, use_fixture_exchange=True) as app:
            bridge(app, "setup:complete")
            unrelated_id = choose_code(app, exchange, unrelated, opened=False)
            first_id = choose_code(app, exchange, first)
            create_threads(app, "bound-desktop-chat")
            choose(app, exchange, "bound-desktop-chat", task)
            task_id = bridge(app, "mcp:workspaceState", "bound-desktop-chat")["identity"]
            bridge(app, "providers:add", {
                "id": "fixture-source", "name": "Fixture source", "kind": "llama-cpp", "protocol": "openai-chat",
                "baseUrl": "http://127.0.0.1:37371/v1", "apiKey": "", "models": [{"id": "fixture-model", "name": "Fixture model"}],
            })
            assert not history_file.exists()
            bridge(app, "remote:configure", OWNER, {"address": HOST, "port": tls, "enabled": True})
            pin = wait_running(lambda: bridge(app, "remote:state", OWNER))["certificatePin"]
            started = history_file.read_bytes()
            stored = json.loads(started)
            assert history_file.stat().st_mode & 0o777 == 0o600
            assert [(row["path"], row["identity"]) for row in stored["roots"]] == [
                (str(first), first_id), (str(task), task_id),
            ]
            inode = history_file.stat().st_ino

            call(None, "GET", "/v1/bootstrap", 401)
            approvals_only = pair(app, tls, pin, exchange, ["approvals"])
            call(approvals_only, "GET", "/v1/bootstrap", 403)
            token = pair(app, tls, pin, exchange, ["chat"])
            peer = pair(app, tls, pin, exchange, ["chat"])
            call(token, "GET", "/v1/bootstrap?threadId=%2F", 400)
            assert history_file.read_bytes() == started and history_file.stat().st_ino == inode

            initial = bootstrap(token)
            first_project, task_project = initial["projects"]
            assert [item["name"] for item in initial["projects"]] == [first.name, task.name]
            scope = {"protocolVersion": 1, "workspaceId": initial["workspace"]["id"]}
            assert history_file.read_bytes() == started
            assert all(row["proof"] not in json.dumps(initial) for row in stored["roots"])
            assert bootstrap(token)["projects"] == initial["projects"]
            assert history_file.stat().st_ino == inode

            second_id = choose_code(app, exchange, second)
            assert json.loads(history_file.read_bytes()) == stored
            switched = bootstrap(token)
            second_project, historical, still_live = switched["projects"]
            assert second_project["name"] == second.name and second_project["isDefault"] is True
            assert still_live == task_project and historical["id"] == first_project["id"] and not historical["isDefault"]
            assert json.loads(history_file.read_bytes())["roots"][-1]["identity"] == second_id

            delete(token, task_project, "bound-desktop-chat", "delete-original-chat")
            after_delete = bootstrap(token)
            assert after_delete["projects"] == switched["projects"]
            assert [row["id"] for row in after_delete["projects"]] == [
                second_project["id"], first_project["id"], task_project["id"],
            ]
            recreated = create(token, task_project, "create-after-last-delete")["receipt"]["result"]["threadId"]
            assert bridge(app, "mcp:workspaceState", recreated) == {
                "path": str(task), "identity": task_id, "confirmed": True, "available": True,
            }
            delete(token, task_project, recreated, "delete-recreated-chat")

        with packaged_server(package, room, env, use_fixture_exchange=True) as app:
            assert wait_running(lambda: bridge(app, "remote:state", OWNER))["certificatePin"] == pin
            assert bootstrap(token)["projects"] == after_delete["projects"]
            again = create(token, first_project, "create-after-host-restart")["receipt"]["result"]["threadId"]
            delete(token, first_project, again, "delete-restarted-chat")

            first.rename(room / "Original first directory")
            first.mkdir(mode=0o700)
            assert [row["id"] for row in bootstrap(token)["projects"]] == [second_project["id"], task_project["id"]]
            assert create(token, first_project, "replaced-historical-directory", 403)["error"]["code"] == "PROJECT_MISMATCH"
            first.rmdir()
            (room / "Original first directory").rename(first)
            assert bootstrap(token)["projects"] == after_delete["projects"]

            registry = profile / "workspaces.json"
            registered = registry.read_bytes()
            reduced = json.loads(registered)
            reduced["roots"] = [row for row in reduced["roots"] if row["path"] != str(task)]
            put_private(registry, json.dumps(reduced).encode())
            assert [row["id"] for row in bootstrap(token)["projects"]] == [second_project["id"], first_project["id"]]
            assert create(token, task_project, "retired-registration", 403)["error"]["code"] == "PROJECT_MISMATCH"
            put_private(registry, registered)
            assert bootstrap(token)["projects"] == after_delete["projects"]

            second.rename(room / "Unavailable default")
            second.mkdir(mode=0o700)
            first_as_default, task_as_history = bootstrap(token)["projects"]
            assert first_as_default == first_project and task_as_history == task_project
            second.rmdir()
            (room / "Unavailable default").rename(second)

            raw = history_file.read_bytes()
            tampered = json.loads(raw)
            tampered["roots"].append({"path": str(unrelated), "identity": unrelated_id, "proof": tampered["roots"][0]["proof"]})
            put_private(history_file, json.dumps(tampered).encode())
            assert bootstrap(token)["projects"] == after_delete["projects"]
            history_file.chmod(0o644)
            assert bootstrap(token)["projects"] == [second_project]
            put_private(history_file, raw)
            assert bootstrap(token)["projects"] == after_delete["projects"]

            bridge(app, "remote:device-revoke", OWNER, token.split(".", 1)[0])
            call(token, "GET", "/v1/bootstrap", 401)
            assert create(token, task_project, "revoked-creation", 401)["error"]["code"] == "UNAUTHORIZED"
            assert bootstrap(peer)["projects"] == after_delete["projects"]


if __name__ == "__main__":
    parser = ArgumentParser(description=__doc__)
    parser.add_argument("--package", type=Path, required=True)
    parser.add_argument("--isolated", type=Path)
    args = parser.parse_args()
    if args.isolated:
        verify(args.package.resolve(), args.isolated)
    else:
        with TemporaryDirectory(prefix="am-remote-project-history-") as directory:
            root = Path(directory)
            subprocess.run(["dbus-run-session", "--", sys.executable, Path(__file__).resolve(),
                            "--package", args.package.resolve(), "--isolated", root],
                           env=private_env(root / "env"), check=True, timeout=120)
        print("Remote project history survived switch, deletion, and restart with rooted identity and paired device checks.")
