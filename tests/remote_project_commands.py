"""Prove paired commands need per-call owner approval and run inside the verified project."""

from argparse import ArgumentParser
import json
import os
from pathlib import Path
import subprocess
import sys
from tempfile import TemporaryDirectory
import time

from elf_package import HOST, bridge, packaged_server, private_env, unused_port
from image_preview import choose
from keyring import keyring_daemon
from local_chat import MODEL, add_source
from memory_tools import call, names, provider, tool_results
from movie_media import private_dir, put_private
from movie_workbench import OWNER
from remote_readonly import pair
from remote_tls_host import authenticate_events, network, wait_running
from workspace_bridge import create_threads


TOOL = "run_command"
PRIVATE = "Synthetic raw build output must stay in the active model turn."


def verify(bundle, root):
    workspace = private_dir(root / "workspace")
    project = private_dir(workspace / "demo")
    exchange = private_dir(root / "exchange")
    put_private(exchange / "window-authority", OWNER.encode())
    put_private(exchange / "remote-pairing-window", b"f" * 48)
    outside = root / "outside.txt"
    outside.write_text("An unrelated host file.")
    (project / "Makefile").write_text("test:\n\t@python3 verify.py\ncheck:\n\t@python3 stoppable.py\n")
    (project / "verify.py").write_text(f"""import os
from pathlib import Path
import socket
for family in (socket.AF_UNIX, socket.AF_INET):
    try:
        socket.socket(family, socket.SOCK_STREAM)
    except PermissionError:
        pass
    else:
        raise AssertionError("The sandbox exposed a socket.")
assert os.getcwd() == "/workspace/demo"
assert os.environ["HOME"] == "/tmp/home"
assert "ANTIMATTER_STATE_DIR" not in os.environ
assert not Path({str(outside)!r}).exists()
assert not any(os.path.exists(f"/proc/self/fd/{{fd}}") for fd in range(3, 8))
assert "CapEff:\t0000000000000000" in Path("/proc/self/status").read_text()
Path("sandbox-proof.txt").write_text("confined")
print({PRIVATE!r})
""")
    (project / "stoppable.py").write_text("""from pathlib import Path
import time
Path("command-started.txt").touch()
time.sleep(2.5)
Path("command-finished.txt").touch()
""")
    env = os.environ | {"ANTIMATTER_KEYRING": "on", "ANTIMATTER_STATE_DIR": str(root / "profile"),
                        "ANTIMATTER_FOLDER_EXCHANGE": str(exchange)}
    cases = ["ask", "full", "declined", "unpaired-approval", "quoted", "obscured", "outside-cwd", "stopped", "scope-changed"]
    approved = {"command": "make test", "cwd": "demo", "timeout_ms": 4500}
    plans = {name: [[call("check", TOOL, **approved)]] for name in cases}
    script = "label='two words'\n" \
        "printf '%s\\n' \"$label\" | tr '[:lower:]' '[:upper:]' > 'paired proof.txt'\n" \
        "test -s 'paired proof.txt' && printf '%s\\n' 'Reviewed shell output'\n"
    plans["quoted"] = [[call("check", TOOL, command=script, cwd=str(project), timeout_ms=5500)]]
    plans["obscured"] = [[call("check", TOOL, command="printf '\u202eunreviewable'", cwd="demo")]]
    plans["outside-cwd"] = [[call("check", TOOL, command="printf 'Never reached'", cwd=str(root))]]
    plans["stopped"] = [[call("check", TOOL, command="make check", cwd="./demo/", timeout_ms=10000)]]
    tls = unused_port()
    with provider(plans) as (url, observed), packaged_server(bundle, root, env, use_fixture_exchange=True) as port:
        create_threads(port, *cases)
        for name in cases:
            choose(port, exchange, name, workspace)
        state = bridge(port, "conversations:load")
        next(row for row in state["threads"] if row["id"] == "full")["accessMode"] = "full"
        bridge(port, "conversations:save", state)
        model = add_source(port, url, MODEL)["id"]
        bridge(port, "remote:configure", OWNER, {"address": HOST, "port": tls, "enabled": True})
        pin = wait_running(lambda: bridge(port, "remote:state", OWNER))["certificatePin"]
        editor = pair(port, tls, pin, exchange, ["chat", "approvals"])
        observer = pair(port, tls, pin, exchange, ["chat", "approvals"])
        reader = pair(port, tls, pin, exchange, ["chat"])

        def remote(device, method, path, body=None, status=200):
            return network(tls, method, path, pin=pin, fields={"Authorization": f"Bearer {device}"}, body=body, status=status)

        def start(device, name, access="ask"):
            boot = remote(device, "GET", "/v1/bootstrap")
            row = next(item for item in boot["conversations"] if item["id"] == name)
            scope = {"protocolVersion": 1, "workspaceId": boot["workspace"]["id"], "projectId": row["projectId"]}
            args = {"threadId": name, "requestId": f"req-{name}", "userMessageId": f"user-{name}",
                    "responseMessageId": f"reply-{name}", "model": {"providerId": model, "modelId": MODEL},
                    "content": name, "attachmentIds": [], "accessMode": access}
            applied = remote(device, "POST", "/v1/commands", scope | {
                "commandId": f"start-{name}", "kind": "turn.start", "expectedThreadRevision": row["revision"], "payload": args,
            }, 202)
            assert applied["outcome"]["state"] == "applied"
            return scope, boot["cursor"]

        def event(device, cursor, name, kind):
            for _ in range(8):
                page = authenticate_events(tls, pin, device, epoch=cursor["epoch"], after=cursor["sequence"], wait=1500)
                assert PRIVATE not in json.dumps(page)
                cursor = page["cursor"]
                for row in page["events"]:
                    entry = row["event"]
                    if entry["kind"] == kind and entry["threadId"] == name:
                        return entry["payload"]
            raise AssertionError(f"No {kind} for {name}")

        proof = project / "sandbox-proof.txt"
        for name in ("ask", "full", "declined"):
            scope, cursor = start(editor, name, "full" if name == "full" else "ask")
            held = event(editor, cursor, name, "approval.requested")["activity"]
            assert held["toolName"] == TOOL and held["argumentsPreview"] == 'Project folder "demo" · 4500 ms timeout'
            assert held["approvalDetails"] == "Bash command for this project\n\nmake test"
            assert not proof.exists()
            command = scope | {"commandId": f"answer-{name}", "kind": "approval.resolve", "payload": {
                "requestId": held["requestId"], "approvalId": held["approvalId"], "approved": name != "declined",
            }}
            assert remote(observer, "POST", "/v1/commands", command, 403)["error"]["code"] == "TURN_OWNERSHIP"
            assert remote(reader, "POST", "/v1/commands", command, 403)["error"]["code"] == "CAPABILITY_REQUIRED"
            remote(editor, "POST", "/v1/commands", command, 202)
            assert event(editor, cursor, name, "turn.finished")["finishReason"] == "finished"
            transcript = remote(editor, "GET", f"/v1/threads/{name}")
            assert PRIVATE not in json.dumps(transcript)
            assert TOOL in names(observed[name][0])
            completed = tool_results(observed[name][-1])[0]["content"]
            if name == "declined":
                assert not proof.exists() and PRIVATE not in completed
            else:
                assert proof.read_text() == "confined" and PRIVATE in completed, completed
                proof.unlink()
        _, cursor = start(reader, "unpaired-approval")
        assert event(reader, cursor, "unpaired-approval", "turn.finished")["finishReason"] == "finished"
        assert TOOL not in names(observed["unpaired-approval"][0]) and not proof.exists()
        scope, cursor = start(editor, "quoted")
        held = event(editor, cursor, "quoted", "approval.requested")["activity"]
        assert held["approvalDetails"] == "Bash command for this project\n\n" + script
        assert held["argumentsPreview"] == 'Project folder "demo" · 5500 ms timeout'
        assert str(workspace) not in json.dumps(held)
        assert not (project / "paired proof.txt").exists()
        remote(editor, "POST", "/v1/commands", scope | {"commandId": "approve-quoted", "kind": "approval.resolve", "payload": {
            "requestId": held["requestId"], "approvalId": held["approvalId"], "approved": True,
        }}, 202)
        assert event(editor, cursor, "quoted", "turn.finished")["finishReason"] == "finished"
        assert (project / "paired proof.txt").read_text() == "TWO WORDS\n"
        assert "Reviewed shell output" in tool_results(observed["quoted"][-1])[0]["content"]
        replay = authenticate_events(tls, pin, editor, epoch=cursor["epoch"], after=cursor["sequence"])
        transcript = remote(editor, "GET", "/v1/threads/quoted")
        assert "two words" not in json.dumps(replay) and "two words" not in json.dumps(transcript)
        _, cursor = start(editor, "obscured")
        assert event(editor, cursor, "obscured", "turn.finished")["finishReason"] == "finished"
        assert "displayed clearly" in tool_results(observed["obscured"][-1])[0]["content"]
        _, cursor = start(editor, "outside-cwd")
        assert event(editor, cursor, "outside-cwd", "turn.finished")["finishReason"] == "finished"
        assert "inside the confirmed workspace" in tool_results(observed["outside-cwd"][-1])[0]["content"]

        scope, cursor = start(editor, "stopped")
        held = event(editor, cursor, "stopped", "approval.requested")["activity"]
        assert held["argumentsPreview"] == 'Project folder "demo" · 10000 ms timeout'
        remote(editor, "POST", "/v1/commands", scope | {"commandId": "approve-stopped", "kind": "approval.resolve", "payload": {
            "requestId": held["requestId"], "approvalId": held["approvalId"], "approved": True,
        }}, 202)
        deadline = time.monotonic() + 4
        while time.monotonic() < deadline and not (project / "command-started.txt").exists():
            time.sleep(0.04)
        assert (project / "command-started.txt").exists()
        remote(editor, "POST", "/v1/commands", scope | {"commandId": "stop-command", "kind": "turn.cancel",
               "payload": {"requestId": held["requestId"]}}, 202)
        assert event(editor, cursor, "stopped", "turn.finished")["finishReason"] == "cancelled"
        time.sleep(2.6)
        assert not (project / "command-finished.txt").exists()

        scope, cursor = start(editor, "scope-changed")
        held = event(editor, cursor, "scope-changed", "approval.requested")["activity"]
        project.rename(workspace / "moved-demo")
        project.mkdir()
        (project / "Makefile").write_text("test:\n\t@touch scope-changed.txt\n")
        remote(editor, "POST", "/v1/commands", scope | {"commandId": "approve-scope-change", "kind": "approval.resolve", "payload": {
            "requestId": held["requestId"], "approvalId": held["approvalId"], "approved": True,
        }}, 202)
        assert event(editor, cursor, "scope-changed", "turn.finished")["finishReason"] == "finished"
        assert "directory changed" in tool_results(observed["scope-changed"][-1])[0]["content"]
        assert not (project / "scope-changed.txt").exists() and not (workspace / "moved-demo" / "sandbox-proof.txt").exists()
        assert outside.read_text() == "An unrelated host file."


def main():
    parser = ArgumentParser(description=__doc__)
    parser.add_argument("--package", type=lambda name: Path(name).resolve(strict=True), required=True)
    parser.add_argument("--isolated", type=Path)
    args = parser.parse_args()
    if args.isolated:
        with keyring_daemon():
            verify(args.package, args.isolated)
        return
    with TemporaryDirectory(prefix="am-paired-command-") as directory:
        root = Path(directory)
        subprocess.run(["dbus-run-session", "--", sys.executable, str(Path(__file__).resolve()),
                        "--package", args.package, "--isolated", root], check=True, timeout=115,
                       env=private_env(root / "environment"))
    print("Paired project commands require current owner approval and keep execution confined to the project.")


if __name__ == "__main__":
    main()
