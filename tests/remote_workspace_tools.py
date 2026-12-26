"""Check a paired turn's workspace, Memory, and Whiteboard scope over pinned TLS."""

from argparse import ArgumentParser
import json
import os
from pathlib import Path
import subprocess
import sys
from tempfile import TemporaryDirectory
from urllib.parse import urlencode

from elf_package import HOST, bridge, packaged_server, private_env, unused_port
from image_preview import choose
from keyring import keyring_daemon
from local_chat import MODEL, add_source
from memory import save
from memory_tools import call, provider
from movie_workbench import OWNER
from remote_readonly import pair
from remote_tls_host import network, wait_running
from whiteboard_tools import objects, person_note
from workspace_bridge import create_threads


def verify(bundle, root):
    profile, exchange, project, other = (root / name for name in ("profile", "exchange", "Project", "Unrelated"))
    for folder in (profile, exchange, project, other):
        folder.mkdir(mode=0o700)
    for name, value in {"window-authority": OWNER, "remote-pairing-window": "f" * 48}.items():
        path = exchange / name
        path.write_text(value)
        path.chmod(0o600)
    inside = "Scoped synthetic file result only"
    outside = "OUTSIDE_FIXTURE_NEVER_LEAVES"
    (project / "note.txt").write_text("Unselected line\n" + inside + "\n")
    (other / "private.txt").write_text(outside)
    (project / "unsafe-link").symlink_to(other / "private.txt")
    env = os.environ | {"ANTIMATTER_KEYRING": "on", "ANTIMATTER_STATE_DIR": str(profile),
                        "ANTIMATTER_FOLDER_EXCHANGE": str(exchange)}
    prompt = "Read notes in the paired workspace"
    context_prompt = "Read the saved project plan and this conversation's board"
    scope_marker = "Scoped fixture Memory body"
    board_marker = "Scoped fixture Whiteboard body"
    user_marker = "PRIVATE_USER_MEMORY_BODY"
    foreign_note = "PRIVATE_OTHER_PROJECT_MEMORY_BODY"
    foreign_board = "PRIVATE_OTHER_THREAD_BOARD_BODY"
    scripts = {
        prompt: [[
            call("valid-read", "read_file", path="note.txt", start_line=2, end_line=2),
            call("outside-read", "read_file", path="../Unrelated/private.txt"),
            call("link-read", "read_file", path="unsafe-link"),
            call("unoffered-write", "write_file", path="forbidden.txt", content="Forbidden write"),
        ]],
        context_prompt: [
            [call("project-memory", "recall", name="Project plan"),
             call("user-memory", "recall", name="Personal note", scope="user"),
             call("no-fallback", "recall", name="Personal note"),
             call("foreign-memory", "recall", name="Other project note", scope="project")],
            [call("own-board", "whiteboard_read"),
             call("foreign-board", "whiteboard_read", threadId="unrelated-thread"),
             call("remember", "remember", name="Unapproved", content="Unapproved paired edit"),
             call("add-board", "whiteboard_add", kind="note", text="Unapproved paired edit")],
            [call("launch-program", "launch_program", path="/does-not-exist")],
        ],
    }
    with provider(scripts) as (url, sent), packaged_server(bundle, root, env, use_fixture_exchange=True) as port:
        budget = {"enabled": True, "limit": 1}
        assert bridge(port, "chat-turn-budget:set", OWNER, budget) == budget
        create_threads(port, "remote-workspace", "unrelated-thread")
        choose(port, exchange, "remote-workspace", project)
        choose(port, exchange, "unrelated-thread", other)
        bridge(port, "memory:settings", {"enabled": False})
        provider_model = add_source(port, url, MODEL)
        tls = unused_port()
        bridge(port, "remote:configure", OWNER, {"address": HOST, "port": tls, "enabled": True})
        pin = wait_running(lambda: bridge(port, "remote:state", OWNER))["certificatePin"]
        token = pair(port, tls, pin, exchange, ["chat"])
        headers = {"Authorization": "Bearer " + token}

        def get(route):
            return network(tls, "GET", route, pin=pin, fields=headers)

        initial = get("/v1/bootstrap")
        thread = next(thread for thread in initial["conversations"] if thread["id"] == "remote-workspace")
        unrelated = next(thread for thread in initial["conversations"] if thread["id"] == "unrelated-thread")

        def command_for(thread, name, prompt, mode):
            return {"protocolVersion": 1, "workspaceId": initial["workspace"]["id"],
                "projectId": thread["projectId"], "commandId": name, "kind": "turn.start",
                "expectedThreadRevision": thread["revision"],
                "payload": {"threadId": thread["id"], "requestId": name + "-turn",
                    "userMessageId": name + "-prompt", "responseMessageId": name + "-reply", "content": prompt,
                    "model": {"providerId": provider_model["id"], "modelId": MODEL}, "attachmentIds": [], "accessMode": mode}}

        def submit(command, status=202, authorization=headers):
            return network(tls, "POST", "/v1/commands", pin=pin, body=command, fields=authorization, status=status)

        def finish(command, cursor):
            assert submit(command)["outcome"]["state"] == "applied"
            events = []
            for _ in range(12):
                batch = get("/v1/events?" + urlencode({"epoch": cursor["epoch"], "after": cursor["sequence"], "waitMs": 2000}))
                cursor = batch["cursor"]
                events += [item["event"] for item in batch["events"]]
                terminals = [item for item in events if item["kind"] in {"turn.finished", "turn.failed"}]
                if terminals:
                    terminal, = terminals
                    assert terminal["kind"] == "turn.finished" and terminal["payload"]["finishReason"] == "finished", terminal
                    return events, cursor
            raise AssertionError(events)

        def results_from(request):
            return {message["tool_call_id"]: message["content"] for message in request["messages"] if message["role"] == "tool"}

        events, cursor = finish(command_for(thread, "workspace-read", prompt, "read"), initial["cursor"])
        start, resumed = sent[prompt]
        workspace_tools = {"read_file", "list_directory", "workspace_info", "file_info",
                           "find_files", "search_text", "git_log", "git_status", "git_diff", "read_pull_request",
                           "list_code_reviews", "read_code_review", "create_code_review", "add_review_finding",
                           "reply_to_review", "update_review_finding"}
        assert {entry["function"]["name"] for entry in start["tools"]} == workspace_tools
        results = results_from(resumed)
        assert inside in results["valid-read"] and "Unselected line" not in results["valid-read"]
        assert inside not in results["outside-read"] and inside not in results["link-read"]
        assert outside not in json.dumps(results) and not (project / "forbidden.txt").exists()
        assert "This paired turn" in results["unoffered-write"]
        snapshot = get("/v1/threads/remote-workspace")
        assert snapshot["messages"][-1]["content"] == "Fixture finished."
        for private in (inside, outside, "unsafe-link", "forbidden.txt", str(project)):
            assert private not in json.dumps([events, snapshot])

        bridge(port, "memory:settings", {"enabled": True})
        active_note = save(port, {"threadId": thread["id"]}, "project", "Project plan", scope_marker)
        save(port, {"threadId": unrelated["id"]}, "project", "Other project note", foreign_note)
        save(port, {}, "user", "Personal note", user_marker)
        assert bridge(port, "whiteboard:set-enabled", True)["enabled"]
        active_board = person_note(port, thread["id"], "own-board-note", board_marker)
        person_note(port, unrelated["id"], "unrelated-board-note", foreign_board)

        approvals_only = {"Authorization": "Bearer " + pair(port, tls, pin, exchange, ["approvals"])}
        command = command_for(snapshot, "context-read", context_prompt, "full")
        submit(command, status=403, authorization=approvals_only)
        mismatched = command | {"projectId": unrelated["projectId"]}
        assert submit(mismatched, status=403)["error"]["code"] == "PROJECT_MISMATCH"
        assert context_prompt not in sent
        events, _ = finish(command, cursor)
        start, *_, resumed = sent[context_prompt]
        definitions = {entry["function"]["name"]: entry["function"] for entry in start["tools"]}
        assert set(definitions) - {"edit_file", "write_file"} == workspace_tools | {"recall", "whiteboard_read"}
        assert definitions["recall"]["parameters"]["properties"]["scope"]["enum"] == ["project"]
        assert not any(marker in json.dumps(start) for marker in (scope_marker, board_marker, user_marker, foreign_note, foreign_board))
        results = results_from(resumed)
        assert scope_marker in results["project-memory"] and board_marker in results["own-board"]
        assert "only recall" in results["user-memory"]
        for key in ("no-fallback", "foreign-memory"):
            assert "No Memory note" in results[key]
        assert "Unexpected Whiteboard tool arguments" in results["foreign-board"]
        for key in ("remember", "add-board"):
            assert "This paired turn" in results[key], results[key]
        assert "confirmed desktop workspace" in results["launch-program"], results["launch-program"]
        assert not any(marker in json.dumps(resumed) for marker in (user_marker, foreign_note, foreign_board))
        assert objects(port, thread["id"]) == [active_board]
        saved_notes = bridge(port, "memory:state", {"threadId": thread["id"]})["project"]["notes"]
        assert [note["id"] for note in saved_notes] == [active_note["id"]]
        snapshot = get("/v1/threads/remote-workspace")
        assert snapshot["messages"][-1]["content"] == "Fixture finished."
        for marker in (scope_marker, board_marker, user_marker, foreign_note, foreign_board):
            assert marker not in json.dumps([events, snapshot])


def main():
    parser = ArgumentParser(description=__doc__)
    parser.add_argument("--package", required=True, type=lambda value: Path(value).resolve())
    parser.add_argument("--isolated", type=Path)
    options = parser.parse_args()
    if options.isolated:
        with keyring_daemon():
            verify(options.package, options.isolated)
        return
    with TemporaryDirectory(prefix="am-remote-read-tools-") as directory:
        root = Path(directory)
        subprocess.run(["dbus-run-session", "--", sys.executable, str(Path(__file__).resolve()),
                        "--package", options.package, "--isolated", root], check=True, timeout=80,
                       env=private_env(root / "env"))
    print("Paired Chat read confirmed workspace files and project Memory, plus its own Whiteboard, over pinned TLS without a desktop.")


if __name__ == "__main__":
    main()
