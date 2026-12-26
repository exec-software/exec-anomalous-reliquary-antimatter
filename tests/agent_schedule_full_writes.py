"""Exercise explicitly authorized Scheduled Full writes in a private packaged profile."""

from argparse import ArgumentParser
import json
from pathlib import Path
from stat import S_IMODE
from tempfile import TemporaryDirectory
from threading import Event
import time

from agent_schedules import MINUTE, START, PrivateClock, interval, once
from agent_task_workspaces import scope
from agent_tasks import application, create_agent
from desktop_window_actions import until
from elf_package import bridge
from image_preview import choose
from local_chat import MODEL, add_source
from memory_tools import Turn, call, names, provider, tool_results
from movie_media import private_dir, put_private
from movie_workbench import OWNER
from workspace_bridge import create_threads


RECURRING = "Append the synthetic run marker"
REBOUND = "Workspace rebind during a scheduled run"
ENDPOINT_CHANGED = "Endpoint change during a scheduled run"
TAMPERED = "Stay queued until the store is checked"
MODEL_BRIEF = "Synthetic model-created schedule"
STOPPED = {"choices": [{"message": {"content": "Fixture finished."}, "finish_reason": "stop"}]}


def verify(bundle, room):
    profile = private_dir(room / "profile")
    workspace = private_dir(room / "workspace")
    other = private_dir(room / "other")
    counter = workspace / "counter.txt"
    counter.write_text("run log\n")
    clock = PrivateClock(room / "clock")
    paused = {prompt: (Event(), Event()) for prompt in (RECURRING, REBOUND, ENDPOINT_CHANGED)}
    append_marker = call("marker", "write_file", path="counter.txt", content="run\n", append=True)
    edit_header = call("edit", "edit_file", path="counter.txt", old_string="run log", new_string="verified run log")
    plans = {
        RECURRING: [[append_marker], STOPPED, [edit_header, append_marker], STOPPED],
        REBOUND: [[call("revoked", "write_file", path="revoked.txt", content="Must never be written")]],
        ENDPOINT_CHANGED: [[call("changed-endpoint", "write_file", path="changed.txt", content="Must never be written")]],
        "update-writer": [],
        "create-model-schedule": [[call("create", "schedule_task", agent="scheduled-writer", task=MODEL_BRIEF,
                                          schedule="every 5 minutes", notify="never")]],
        MODEL_BRIEF: [],
    }

    def before_response(prompt, turn):
        if prompt in paused and turn == 0:
            entered, release = paused[prompt]
            entered.set()
            assert release.wait(12)

    def row_at(port, task_id, owner=OWNER):
        return next(row for row in bridge(port, "agents:tasks", owner) if row["id"] == task_id)

    def wait_row(port, task_id, condition, owner=OWNER):
        return until(lambda: row if condition(row := row_at(port, task_id, owner)) else None, "scheduled Agent state", timeout=12)

    def schedule(port, prompt, spec, *, owner=OWNER, status=200):
        binding = bridge(port, "conversations:load")["threads"][0]["workspaceBinding"]
        return bridge(port, "agents:dispatch", owner, {
            "agentId": "scheduled-writer", "source": "schedule", "title": prompt, "prompt": prompt, "spec": spec, "notify": "never",
            "workspaceSelection": scope(port, "primary", workspace), "workspaceWriteGrant": binding["grantId"],
        }, None, status=status)

    with provider(plans, before_response=before_response) as (address, requests):
        with application(bundle, room / "initial", profile, extra_env=clock.env) as (port, _):
            source = add_source(port, address, MODEL)
            create_agent(port, "scheduled-writer", provider=source["id"], model=MODEL, tools=["write_file", "edit_file", "run_command"])
            create_threads(port, "primary")
            choose(port, room / "initial/exchange", "primary", workspace)
            schedule(port, "Wrong native window", interval(1, "completion"), owner="f" * 48, status=403)
            recurring = schedule(port, RECURRING, interval(1, "clock"))
            assert recurring["workspaceAccess"] == "write" and recurring["workspace"] == str(workspace)
            assert recurring["dueAt"] == START + MINUTE
            assert not {"workspaceGrant", "scheduleWriteMac", "scheduleWorkspaceBinding"}.intersection(recurring)
            key = profile / "agent-schedule-write-key"
            assert S_IMODE(key.stat().st_mode) == 0o600 and len(key.read_bytes()) == 64

            plans["update-writer"] = [[call("update", "update_schedule", task=recurring["id"], task_brief="Replaced by a model")]]
            edit = Turn(port, source, "update-writer", owner=OWNER)
            approval = edit.approval("update_schedule")
            assert edit.invoke("tools:approve", approval["approvalId"], True)
            edit.finish()
            assert "Open Schedules" in tool_results(requests["update-writer"][-1])[-1]["content"]
            assert row_at(port, recurring["id"])["prompt"] == RECURRING

            client = Turn(port, source, "create-model-schedule", owner=OWNER)
            approval = client.approval("schedule_task")
            assert client.invoke("tools:approve", approval["approvalId"], True)
            client.finish()
            model_task = next(row for row in bridge(port, "agents:tasks", OWNER) if row["prompt"] == MODEL_BRIEF)
            assert model_task["scheduleOwner"] == "chat" and "workspaceAccess" not in model_task

        with application(bundle, room / "restored", profile, extra_env=clock.env) as (port, _):
            exchange = room / "restored/exchange"
            new_owner = "e" * 48
            replacement = exchange / "replacement-window-authority"
            put_private(replacement, new_owner.encode())
            replacement.replace(exchange / "window-authority")

            entered, release = paused[RECURRING]
            clock.move(recurring["dueAt"])
            try:
                assert entered.wait(8), row_at(port, recurring["id"], new_owner)
                assert names(requests[RECURRING][0]) == {"write_file", "edit_file"}
                active = row_at(port, recurring["id"], new_owner)
                assert active["state"] == "running", active
                bridge(port, "agents:setSchedulePaused", new_owner, recurring["id"], True)
                clock.move(recurring["dueAt"] + 2 * MINUTE)
                assert counter.read_text() == "run log\n" and len(requests[RECURRING]) == 1
            finally:
                release.set()
            ended = wait_row(port, recurring["id"], lambda row: len(row["runs"]) == 1, new_owner)
            assert ended["paused"] and ended["runs"][0]["ok"] and counter.read_text() == "run log\nrun\n"

            resumed = bridge(port, "agents:setSchedulePaused", new_owner, recurring["id"], False)
            clock.move(resumed["dueAt"])
            settled = wait_row(port, recurring["id"], lambda row: len(row["runs"]) == 2, new_owner)
            assert settled["runs"][0]["ok"] and counter.read_text() == "verified run log\nrun\nrun\n"
            bridge(port, "agents:cancelTask", new_owner, recurring["id"])
            cancelled = row_at(port, recurring["id"], new_owner)
            assert cancelled["paused"] and cancelled["state"] == "queued"
            assert cancelled["error"] == "Stopped by the user."

            rebound = schedule(port, REBOUND, once(resumed["dueAt"] + MINUTE), owner=new_owner)
            entered, release = paused[REBOUND]
            clock.move(rebound["dueAt"])
            try:
                assert entered.wait(8), row_at(port, rebound["id"], new_owner)
                choose(port, exchange, "primary", other)
                choose(port, exchange, "primary", workspace)
            finally:
                release.set()
            assert wait_row(port, rebound["id"], lambda row: row["paused"], new_owner)["error"]
            assert not (workspace / "revoked.txt").exists() and not (other / "revoked.txt").exists()

            changed = schedule(port, ENDPOINT_CHANGED, once(rebound["dueAt"] + MINUTE), owner=new_owner)
            entered, release = paused[ENDPOINT_CHANGED]
            clock.move(changed["dueAt"])
            try:
                assert entered.wait(8), row_at(port, changed["id"], new_owner)
                assert bridge(port, "providers:delete", source["id"]) is True
            finally:
                release.set()
            assert wait_row(port, changed["id"], lambda row: row["paused"], new_owner)["error"]
            assert not (workspace / "changed.txt").exists()
            source = add_source(port, address, MODEL)

            original = schedule(port, TAMPERED, once(changed["dueAt"] + MINUTE), owner=new_owner)

        store = profile / "tasks.json"
        document = json.loads(store.read_text())
        original_row = next(row for row in document["tasks"] if row["id"] == original["id"])
        original_row["prompt"] = "Modified without new authorization"
        unsigned = original_row | {"id": "imported-untrusted-schedule", "prompt": "Imported write request"}
        unsigned.pop("scheduleWriteMac")
        document["tasks"].append(unsigned)
        put_private(store, json.dumps(document).encode())
        with application(bundle, room / "tampered", profile, extra_env=clock.env) as (port, _):
            clock.move(original["dueAt"])
            for task_id in (original["id"], unsigned["id"]):
                refused = wait_row(port, task_id, lambda row: row["paused"])
                assert "workspace file authorization changed" in refused["error"]
            assert not {"Modified without new authorization", "Imported write request"}.intersection(requests)
            time.sleep(.15)
            assert names(requests[MODEL_BRIEF][0]) == set() and counter.read_text() == "verified run log\nrun\nrun\n"


if __name__ == "__main__":
    parser = ArgumentParser(description=__doc__)
    parser.add_argument("--package", type=Path, required=True)
    options = parser.parse_args()
    with TemporaryDirectory(prefix="antimatter-agent-schedule-writes-") as directory:
        verify(options.package.resolve(strict=True), Path(directory))
    print("Scheduled Full file writes kept one live run, survived restart, and stopped on changed or unsigned authority.")
