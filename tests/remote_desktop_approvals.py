"""Resolve exact pending desktop approvals through paired TLS using private fixtures."""

from argparse import ArgumentParser
import json
import os
from pathlib import Path
import subprocess
import sys
from tempfile import TemporaryDirectory
from urllib.parse import urlencode

from chat_partial_recovery import Run
from elf_package import HOST, bridge, packaged_server, private_env, unused_port
from image_preview import choose
from keyring import keyring_daemon
from local_chat import MODEL, add_source
from memory_tools import call, provider
from movie_workbench import OWNER
from remote_readonly import pair
from remote_tls_host import network, wait_running
from workspace_bridge import create_threads


def verify(bundle, root):
    profile, exchange, project, other = (root / name for name in ("profile", "exchange", "Approved root", "Other root"))
    for folder in (profile, exchange, project, other):
        folder.mkdir(mode=0o700)
    for name, value in {"window-authority": OWNER, "remote-pairing-window": "f" * 48}.items():
        file = exchange / name
        file.write_text(value)
        file.chmod(0o600)
    environment = os.environ | {"ANTIMATTER_KEYRING": "on", "ANTIMATTER_STATE_DIR": str(profile),
                                "ANTIMATTER_FOLDER_EXCHANGE": str(exchange)}
    tls = unused_port()
    hidden_input = "A fixture content argument stays private until the approved memory write."
    scenarios = {"Approve fixture": [[call("write-note", "remember", name="Accepted note", content=hidden_input)]],
                 "Decline fixture": [[call("discard-note", "remember", name="Declined note", content=hidden_input)]]}
    with provider(scenarios) as (url, _), packaged_server(bundle, root, environment, use_fixture_exchange=True) as port:
        create_threads(port, "allow", "decline", "other")
        for thread, folder in (("allow", project), ("decline", project), ("other", other)):
            choose(port, exchange, thread, folder)
        model = add_source(port, url, MODEL)
        bridge(port, "remote:configure", OWNER, {"address": HOST, "port": tls, "enabled": True})
        pin = wait_running(lambda: bridge(port, "remote:state", OWNER))["certificatePin"]
        operator = pair(port, tls, pin, exchange, ["chat", "approvals"])
        observer = pair(port, tls, pin, exchange, ["chat"])
        approvals = pair(port, tls, pin, exchange, ["approvals"])

        def get(token, route, status=200):
            return network(tls, "GET", route, pin=pin, fields={"Authorization": "Bearer " + token}, status=status)

        def submit(request, token=operator, status=202):
            return network(tls, "POST", "/v1/commands", pin=pin, fields={"Authorization": "Bearer " + token},
                           body=request, status=status)

        def replay(token, cursor, wait=0):
            query = urlencode({"epoch": cursor["epoch"], "after": cursor["sequence"], "waitMs": wait})
            return get(token, "/v1/events?" + query)

        def pending(token, cursor, thread):
            for _ in range(5):
                page = replay(token, cursor, 2500)
                cursor = page["cursor"]
                for record in page["events"]:
                    event = record["event"]
                    if event["kind"] == "approval.requested" and event["threadId"] == thread:
                        return cursor, event["payload"]["activity"]
            raise AssertionError("The live approval did not appear on the paired connection")

        assert bridge(port, "chat:renderer-ready", OWNER, "desktop-approval") is True
        session = get(operator, "/v1/bootstrap")
        project_ids = {entry["name"]: entry["id"] for entry in session["projects"]}
        observer_cursor = get(observer, "/v1/bootstrap")["cursor"]
        assert get(approvals, "/v1/bootstrap", status=403)["error"]["code"] == "CAPABILITY_REQUIRED"
        allow = Run(port, model, "desktop-approval", "Approve fixture", "allow-answer", "allow")
        operator_cursor, activity = pending(operator, session["cursor"], "allow")
        observer_cursor, other_activity = pending(observer, observer_cursor, "allow")
        assert activity == other_activity and activity["toolName"] == "remember" and activity["awaitingApproval"]
        assert activity["argumentsPreview"] == "" and hidden_input not in json.dumps(activity)
        assert not {"args", "result", "token", "directory"} & activity.keys()
        approval = {"threadId": "allow", "requestId": "allow-answer", "approvalId": activity["approvalId"]}
        reconnect = get(operator, "/v1/bootstrap?threadId=allow")
        assert reconnect["chatAlerts"] == {"pendingApprovals": [approval], "completedReplies": []}
        assert get(observer, "/v1/bootstrap")["chatAlerts"] == {"pendingApprovals": [], "completedReplies": []}
        snapshot = reconnect["selectedThread"]
        assert snapshot["messages"][-1]["tools"] == [activity]
        assert get(operator, "/v1/threads/allow") == snapshot
        assert bridge(port, "memory:state", {"threadId": "allow"})["project"]["notes"] == []

        common = {"protocolVersion": 1, "workspaceId": session["workspace"]["id"], "projectId": project_ids["Approved root"],
                  "kind": "approval.resolve"}
        decision = common | {"commandId": "allow-decision", "payload": {"requestId": "allow-answer",
                                                                        "approvalId": activity["approvalId"], "approved": True}}
        assert submit(decision, observer, 403)["error"]["code"] == "CAPABILITY_REQUIRED"
        wrong = decision | {"projectId": project_ids["Other root"]}
        assert submit(wrong, status=404)["error"]["code"] == "TURN_NOT_FOUND"
        wrong = decision | {"payload": decision["payload"] | {"approvalId": "other-approval"}}
        assert submit(wrong, status=404)["error"]["code"] == "APPROVAL_NOT_FOUND"
        original = root / "Original approved root"
        project.rename(original)
        project.mkdir()
        assert get(operator, "/v1/bootstrap")["chatAlerts"]["pendingApprovals"] == []
        assert submit(decision, status=403)["error"]["code"] == "PROJECT_MISMATCH"
        project.rmdir()
        original.rename(project)
        assert get(operator, "/v1/bootstrap")["chatAlerts"]["pendingApprovals"] == [approval]
        accepted = submit(decision)
        assert accepted["outcome"]["state"] == "applied" and accepted["receipt"]["requestId"] == "allow-answer"
        allow.done("complete")
        assert [note["id"] for note in bridge(port, "memory:state", {"threadId": "allow"})["project"]["notes"]] == ["accepted-note"]
        acknowledgements = [row["event"]["payload"] for row in replay(operator, operator_cursor)["events"]
                            if row["event"]["kind"] == "approval.resolved"]
        assert acknowledgements == [{"requestId": "allow-answer", "approvalId": activity["approvalId"], "resolution": "approved"}]
        observed = replay(observer, observer_cursor)
        assert all(row["event"]["kind"] != "approval.resolved" for row in observed["events"])
        assert submit(decision) == accepted | {"replayed": True}
        assert get(operator, "/v1/bootstrap")["chatAlerts"]["pendingApprovals"] == []
        assert get(operator, "/v1/commands/allow-decision") == accepted["outcome"]
        assert get(observer, "/v1/commands/allow-decision", status=404)["error"]["code"] == "NOT_FOUND"

        decline = Run(port, model, "desktop-approval", "Decline fixture", "decline-answer", "decline")
        _, declined = pending(observer, observed["cursor"], "decline")
        assert get(operator, "/v1/bootstrap")["chatAlerts"]["pendingApprovals"] == [
            {"threadId": "decline", "requestId": "decline-answer", "approvalId": declined["approvalId"]}]
        denied = common | {"commandId": "decline-decision", "payload": {"requestId": "decline-answer",
                                                                          "approvalId": declined["approvalId"], "approved": False}}
        receipt = submit(denied, approvals)
        assert get(approvals, "/v1/commands/decline-decision") == receipt["outcome"]
        decline.done("complete")
        assert get(operator, "/v1/bootstrap")["chatAlerts"]["pendingApprovals"] == []
        assert [note["id"] for note in bridge(port, "memory:state", {"threadId": "decline"})["project"]["notes"]] == ["accepted-note"]
        late = denied | {"commandId": "late-decision"}
        assert submit(late, approvals, 404)["error"]["code"] in {"APPROVAL_NOT_FOUND", "TURN_NOT_FOUND"}


def main():
    parser = ArgumentParser(description=__doc__)
    parser.add_argument("--package", required=True, type=lambda value: Path(value).resolve())
    parser.add_argument("--isolated", type=Path)
    options = parser.parse_args()
    if options.isolated:
        with keyring_daemon():
            verify(options.package, options.isolated)
        return
    with TemporaryDirectory(prefix="am-approval-") as directory:
        root = Path(directory)
        subprocess.run(["dbus-run-session", "--", sys.executable, str(Path(__file__).resolve()),
                        "--package", options.package, "--isolated", root], check=True, timeout=100,
                       env=private_env(root / "env"))
    print("Remote projected safe pending approvals, enforced paired capabilities and project scope, and applied only the approved private action.")


if __name__ == "__main__":
    main()
