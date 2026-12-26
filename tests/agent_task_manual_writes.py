"""Exercise manual Full Agent file changes over the packaged Matrix dispatcher."""

from argparse import ArgumentParser
from hashlib import sha256
from pathlib import Path
from tempfile import TemporaryDirectory
from threading import Event
import zlib

from agent_schedules import START, once
from agent_task_workspaces import scope
from agent_tasks import application, create_agent, wait_for
from desktop_window_actions import until
from elf_package import bridge
from image_preview import choose
from local_chat import MODEL, add_source
from memory_tools import call, names, provider, tool_results
from movie_media import private_dir, put_private
from movie_workbench import OWNER
from workspace_bridge import create_threads
from workspace_history import blob_at, bucket_at, lines


MUTATIONS = {"write_file", "edit_file"}


def verify(bundle, room):
    profile = private_dir(room / "profile")
    workspace = private_dir(room / "workspace")
    outside = private_dir(room / "outside")
    outside_note = outside / "note.txt"
    outside_note.write_text("This belongs to the other project.\n")
    (workspace / "link").symlink_to(outside_note)
    path = "docs/note.txt"
    first = "Synthetic original 🧪\n"
    appended = "Appended line.\n"
    paused = {prompt: (Event(), Event()) for prompt in ("Rebound while running", "Retired window")}
    plans = {
        "Write selected files": [
            [call("create", "write_file", path=path, content=first),
             call("append", "write_file", path=path, content=appended, append=True),
             call("edit", "edit_file", path=path, old_string="original", new_string="edited")],
            [call("outside", "write_file", path="../outside/note.txt", content="Forbidden"),
             call("symlink", "write_file", path="link", content="Forbidden"),
             call("protected", "write_file", path="artifact.nil", content="Forbidden"),
             call("unknown", "run_command")],
        ],
        "Unmarked Full remains read only": [[call("unmarked", "write_file", path="unmarked.txt", content="Forbidden")]],
        **{prompt: [[call("revoked", "write_file", path="revoked.txt", content="Forbidden")]] for prompt in paused},
    }

    def before_response(prompt, turn):
        if prompt in paused and turn == 0:
            entered, release = paused[prompt]
            entered.set()
            assert release.wait(12)

    with provider(plans, before_response=before_response) as (address, requests):
        with application(bundle, room / "initial", profile) as (port, _):
            exchange = room / "initial/exchange"
            source = add_source(port, address, MODEL)
            tools = ["read_file", "write_file", "edit_file", "run_command"]
            create_agent(port, "full-writer", tools=tools)
            create_agent(port, "read-agent", access="read", tools=tools)
            create_threads(port, "primary", "read-only")
            for thread in ("primary", "read-only"):
                choose(port, exchange, thread, workspace)
            saved = bridge(port, "conversations:load")
            next(thread for thread in saved["threads"] if thread["id"] == "read-only")["accessMode"] = "read"
            bridge(port, "conversations:save", saved)
            read_origin = scope(port, "read-only", workspace)
            selected = scope(port, "primary", workspace)
            model = {"providerId": source["id"], "modelId": MODEL}

            def grant_id(thread_id="primary"):
                saved = bridge(port, "conversations:load")
                thread = next(entry for entry in saved["threads"] if entry["id"] == thread_id)
                return thread["workspaceBinding"]["grantId"]

            def dispatch(prompt, *, status=200, owner=OWNER, **overrides):
                payload = {"agentId": "full-writer", "source": "manual", "title": prompt, "prompt": prompt,
                           "workspaceSelection": selected, "workspaceWriteGrant": grant_id()} | overrides
                return bridge(port, "agents:dispatch", owner, payload, model, status=status)

            dispatch("Wrong window", status=403, owner="f" * 48)
            dispatch("No workspace", status=422, workspaceSelection=None)
            dispatch("No manual action", status=422, source=None)
            dispatch("Read Agent", status=422, agentId="read-agent")
            dispatch("Read-only conversation", status=422, workspaceSelection=read_origin, workspaceWriteGrant=grant_id("read-only"))
            dispatch("Scheduled Read Agent", status=422, source="schedule", spec=once(START), agentId="read-agent")
            assert not requests

            assert bridge(port, "file-history:set-enabled", OWNER, True) == {"enabled": True}
            written = dispatch("Write selected files")
            assert written["workspace"] == str(workspace) and written["workspaceAccess"] == "write"
            assert "workspaceGrant" not in written and "workspaceWriteGrant" not in written
            assert wait_for(port, written["id"], "done")["summary"] == "Read/write workspace run"
            assert (workspace / path).read_bytes() == (first.replace("original", "edited") + appended).encode()
            assert outside_note.read_text() == "This belongs to the other project.\n"
            assert (workspace / "link").is_symlink() and not (workspace / "artifact.nil").exists()
            offered, *_ = requests["Write selected files"]
            assert names(offered) == MUTATIONS | {"read_file"}
            outcomes = {row["tool_call_id"]: row["content"] for row in tool_results(requests["Write selected files"][-1])}
            assert "workspace-relative path" in outcomes["outside"]
            assert any(term in outcomes["symlink"].lower() for term in ("ordinary", "symlink", "verified"))
            assert "read-only" in outcomes["protected"] and "unavailable to this Agent" in outcomes["unknown"]
            history = bucket_at(profile, workspace)
            entries = lines(history / "timeline.jsonl")
            assert [entry["tool"] for entry in entries] == ["write_file", "write_file", "edit_file"]
            assert entries[0]["skipped"] == "created" and "blob" not in entries[0]
            assert all(entry["thread"] == "primary" and entry["path"] == path for entry in entries)
            for entry, original in zip(entries[1:], (first, first + appended), strict=True):
                assert entry["blob"] == sha256(original.encode()).hexdigest()
                assert zlib.decompress(blob_at(history, entry["blob"]).read_bytes()) == original.encode()

            old = dispatch("Unmarked Full remains read only", workspaceWriteGrant=None)
            assert old["workspaceAccess"] == "read"
            assert wait_for(port, old["id"], "done")["summary"] == "Read-only workspace run"
            assert names(requests["Unmarked Full remains read only"][0]) == {"read_file"}
            assert not (workspace / "unmarked.txt").exists()

            stale_id = grant_id()
            entered, release = paused["Rebound while running"]
            rebound = dispatch("Rebound while running")
            try:
                assert entered.wait(8)
                choose(port, exchange, "primary", outside)
                choose(port, exchange, "primary", workspace)
                assert scope(port, "primary", workspace) == selected and grant_id() != stale_id
                dispatch("Stale selection", status=422, workspaceWriteGrant=stale_id)
            finally:
                release.set()
            assert "confirmed workspace or profile changed" in wait_for(port, rebound["id"], "failed")["error"]

            entered, release = paused["Retired window"]
            retired = dispatch("Retired window")
            new_owner = "e" * 48
            try:
                assert entered.wait(8)
                replacement = exchange / "replacement-window-authority"
                put_private(replacement, new_owner.encode())
                replacement.replace(exchange / "window-authority")
            finally:
                release.set()

            def failed():
                row = next(item for item in bridge(port, "agents:tasks", new_owner) if item["id"] == retired["id"])
                return row if row["state"] == "failed" else None

            assert "confirmed workspace or profile changed" in until(failed, "retired Agent writer", timeout=12)["error"]
            assert not (workspace / "revoked.txt").exists() and not (outside / "revoked.txt").exists()


if __name__ == "__main__":
    parser = ArgumentParser(description=__doc__)
    parser.add_argument("--package", type=Path, required=True)
    options = parser.parse_args()
    with TemporaryDirectory(prefix="antimatter-agent-manual-writes-") as directory:
        verify(options.package.resolve(strict=True), Path(directory))
    print("Manual Full Agents changed only their chosen files and lost write access on workspace or window revocation.")
