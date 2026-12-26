"""Exercise explicitly selected Agent workspaces with a disposable profile and local provider."""

from argparse import ArgumentParser
import json
from pathlib import Path
from tempfile import TemporaryDirectory
from threading import Event

from agent_schedules import MINUTE, START, PrivateClock, once
from agent_tasks import application, create_agent, find_task, transcript, wait_for
from desktop_window_actions import until
from elf_package import bridge
from image_preview import choose
from local_chat import MODEL, add_source
from memory_tools import call, names, provider, tool_results
from movie_media import private_dir
from movie_workbench import OWNER
from workspace_bridge import create_threads


NOTE = "SYNTHETIC-SELECTED-WORKSPACE-CONTENT"
OTHER = "SYNTHETIC-UNSELECTED-WORKSPACE-CONTENT"
CHANGED = "SYNTHETIC-REPLACED-WORKSPACE-CONTENT"


def scope(port, thread, path):
    saved = bridge(port, "mcp:workspaceState", thread)
    assert saved["confirmed"] and saved["available"] and saved["path"] == str(path) and saved["identity"]
    return {"threadId": thread, "path": saved["path"], "identity": saved["identity"]}


def verify(bundle, room):
    profile = private_dir(room / "profile")
    workspace = private_dir(room / "chosen")
    other = private_dir(room / "outside")
    retired = private_dir(room / "old-schedule-workspace")
    (workspace / "note.txt").write_text(NOTE)
    (other / "note.txt").write_text(OTHER)
    (retired / "note.txt").write_text("SYNTHETIC-SCHEDULE-OLD-CONTENT")
    (workspace / "unsafe-link").symlink_to(other / "note.txt")
    synthetic_clock = PrivateClock(room / "clock")
    locks = {key: (Event(), Event()) for key in ("Block queue", "Stale while running")}
    plans = {
        "Manual scoped": [[call("review", "read_file", path="note.txt"),
                           call("outside", "read_file", path="../outside/note.txt"),
                           call("link", "read_file", path="unsafe-link"),
                           call("write-refused", "write_file", path="must-not-exist.txt", content="Refused")]],
        "Text only": [],
        "Block queue": [],
        "Stale while running": [[call("stale-read", "read_file", path="note.txt")]],
        "Scoped schedule": [[call("schedule-read", "read_file", path="note.txt"),
                             call("schedule-report", "report_progress", notable=False, note="Synthetic scheduled work reviewed.")]],
    }

    def before_response(prompt, index):
        if prompt in locks and index == 0:
            entered, release = locks[prompt]
            entered.set()
            assert release.wait(12)

    def assert_grant(row, path):
        assert row["workspace"] == str(path) and row["workspaceAccess"] == "read" and "workspaceGrant" not in row, row

    with provider(plans, before_response=before_response) as (address, calls):
        with application(bundle, room / "initial", profile, extra_env=synthetic_clock.env) as (port, _):
            source = add_source(port, address, MODEL)
            create_agent(port, "fixture-reader", brief="Review the user's synthetic fixture.", tools=["read_file", "write_file", "run_command"])
            create_agent(port, "fixture-no-reader", tools=["write_file"])
            create_threads(port, "primary", "other", "retired")
            for thread, path in (("primary", workspace), ("other", other), ("retired", retired)):
                choose(port, room / "initial/exchange", thread, path)
            saved_workspace = scope(port, "primary", workspace)
            model = {"providerId": source["id"], "modelId": MODEL}

            def input_for(prompt, selection=None, **fields):
                payload = {"agentId": "fixture-reader", "source": "manual", "title": prompt, "prompt": prompt} | fields
                return payload | ({"workspaceSelection": selection} if selection is not None else {})

            def dispatch(prompt, selection=None, **fields):
                return bridge(port, "agents:dispatch", OWNER, input_for(prompt, selection, **fields), model)

            bridge(port, "agents:dispatch", "f" * 48, input_for("Unauthorized", saved_workspace), model, status=403)
            bridge(port, "agents:dispatch", OWNER, input_for("Raw path", workspace=str(workspace)), model, status=422)
            bridge(port, "agents:dispatch", OWNER, input_for("Raw grant", workspaceGrant=saved_workspace), model, status=422)
            bridge(port, "agents:dispatch", OWNER, input_for("Different identity", saved_workspace | {"identity": "false"}), model, status=422)
            bridge(port, "agents:dispatch", OWNER, input_for("Wrong conversation", saved_workspace | {"threadId": "other"}), model, status=422)
            bridge(port, "agents:dispatch", OWNER, input_for("Unlisted read", saved_workspace, agentId="fixture-no-reader"), model, status=422)
            assert not calls

            plain = dispatch("Text only")
            assert plain["workspace"] is None and "workspaceAccess" not in plain
            wait_for(port, plain["id"], "done")
            assert "tools" not in calls["Text only"][0]
            manual = dispatch("Manual scoped", saved_workspace)
            assert_grant(manual, workspace)
            assert wait_for(port, manual["id"], "done")["summary"] == "Read-only workspace run"
            first, replay = calls["Manual scoped"]
            assert names(first) == {"read_file"}
            results = {row["tool_call_id"]: row["content"] for row in tool_results(replay)}
            assert results["review"] == NOTE and "safe workspace-relative path" in results["outside"], results
            assert "Could not read" in results["link"] and "unavailable to this Agent" in results["write-refused"]
            assert OTHER not in json.dumps(replay) and not (workspace / "must-not-exist.txt").exists()

            dispatch("Block queue")
            entered, release = locks["Block queue"]
            try:
                assert entered.wait(6)
                queued = dispatch("Never start after rebind", saved_workspace)
                choose(port, room / "initial/exchange", "primary", other)
            finally:
                release.set()
            stale = wait_for(port, queued["id"], "failed")
            assert "confirmed workspace or profile changed" in stale["error"] and "Never start after rebind" not in calls
            choose(port, room / "initial/exchange", "primary", workspace)

            running = dispatch("Stale while running", saved_workspace)
            entered, release = locks["Stale while running"]
            displaced = room / "original-chosen"
            try:
                assert entered.wait(6)
                workspace.rename(displaced)
                workspace.mkdir(mode=0o700)
                (workspace / "note.txt").write_text(CHANGED)
                # Even a newly confirmed replacement at this pathname grants no access to the existing run.
                choose(port, room / "initial/exchange", "primary", workspace)
            finally:
                release.set()
            terminal = wait_for(port, running["id"], "failed")
            assert "confirmed workspace or profile changed" in terminal["error"]
            assert len(calls["Stale while running"]) == 1 and CHANGED not in transcript(port, running["id"])
            workspace.rename(room / "replacement-chosen")
            displaced.rename(workspace)
            choose(port, room / "initial/exchange", "primary", workspace)

            due = START + MINUTE
            scheduled = dispatch("Scoped schedule", scope(port, "primary", workspace), source="schedule", spec=once(due), notify="notable")
            invalidated = dispatch("Never start after replacement", scope(port, "retired", retired), source="schedule", spec=once(due), notify="never")
            assert_grant(scheduled, workspace)
            assert_grant(invalidated, retired)
            assert "Scoped schedule" not in calls
            stored = json.loads((profile / "tasks.json").read_bytes())
            [persisted] = [row for row in stored["tasks"] if row["id"] == scheduled["id"]]
            assert persisted["workspaceGrant"]["identity"] == saved_workspace["identity"]
            assert persisted["workspaceGrant"]["threadId"] == "primary" and persisted["workspaceGrant"]["profileRevision"]

        retired.rename(room / "previous-schedule-workspace")
        retired.mkdir(mode=0o700)
        (retired / "note.txt").write_text(CHANGED)
        with application(bundle, room / "restart", profile, extra_env=synthetic_clock.env) as (port, _):
            assert_grant(find_task(port, scheduled["id"]), workspace)
            synthetic_clock.move(due + MINUTE)
            done = wait_for(port, scheduled["id"], "done")
            blocked = until(lambda: (row if (row := find_task(port, invalidated["id"]))["paused"] else None),
                            "replaced workspace schedule paused", timeout=12)
            assert "confirmed workspace or profile changed" in blocked["error"] and "Never start after replacement" not in calls
            assert names(calls["Scoped schedule"][0]) == {"read_file", "report_progress"}
            results = tool_results(calls["Scoped schedule"][-1])
            assert results[0]["content"] == NOTE and "Recorded as routine" in results[1]["content"]
            assert done["runs"][0]["ok"] and done["runs"][0]["summary"] == "Read-only workspace run"
            assert CHANGED not in json.dumps(calls["Scoped schedule"])


if __name__ == "__main__":
    parser = ArgumentParser(description=__doc__)
    parser.add_argument("--package", type=Path, required=True)
    options = parser.parse_args()
    with TemporaryDirectory(prefix="antimatter-agent-task-workspaces-") as directory:
        verify(options.package.resolve(strict=True), Path(directory))
    print("Named Agent tasks used the verified read-only workspace, preserved text-only tasks, and refused rebindings after queueing or restart.")
