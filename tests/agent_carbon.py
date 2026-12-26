#!/usr/bin/env python3
"""Verify v55's originating conversation Carbon link and private Scheduled report binding."""

from argparse import ArgumentParser
import json
from pathlib import Path
import stat
from tempfile import TemporaryDirectory
from threading import Event

from agent_schedules import MINUTE, START, PrivateClock, once, wait_for_runs
from agent_tasks import application, create_agent, find_task, wait_for
from carbon import export, ledger, state_path
from desktop_window_actions import reject, until
from elf_package import bridge
from image_preview import choose
from local_chat import MODEL, add_source
from memory_tools import Turn, call, provider, tool_results
from movie_workbench import OWNER
from workspace_bridge import create_threads


BRIEF = "PRIVATE_AGENT_INPUT"
ANSWER = "PRIVATE_AGENT_ANSWER"
NOTE = "PRIVATE_AGENT_PROGRESS_NOTE"
TITLE = "PRIVATE_TASK_TITLE"
FAILED = "PRIVATE_FAILED_AGENT_INPUT"
ROUTINE = "PRIVATE_ROUTINE_AGENT_INPUT"
AUTHORED = "PRIVATE_USER_SCHEDULE_INPUT"
MANUAL = "PRIVATE_USER_MANUAL_INPUT"
TERMINAL = {"choices": [{"message": {"content": ANSWER}, "finish_reason": "stop"}]}


def schedule_call(task, title, policy):
    return call("create-schedule", "schedule_task", agent="fixture-agent", task=task, title=title,
                schedule="every 1 minute on the clock", notify=policy)


def prepare(package, room, profile):
    """Return a profile whose originating chat Carbon has two real scheduled outcomes."""
    workspace = room / "workspace"
    workspace.mkdir()
    clock = PrivateClock(room / "clock")
    suspended, release = Event(), Event()
    scenes = {
        "create-notable": [[schedule_call(BRIEF, TITLE, "notable")]],
        "create-failed": [[schedule_call(FAILED, "This synthetic task will fail", "notable")]],
        "create-routine": [[schedule_call(ROUTINE, "Routine fixture", "notable")]],
        "create-detached": [[schedule_call(AUTHORED, "Delete originating chat fixture", "always")]],
        "parallel-chat": [],
        "unrelated-chat": [],
        BRIEF: [[call("progress", "report_progress", notable=True, note=NOTE)], TERMINAL],
        FAILED: [TERMINAL],
        ROUTINE: [[call("routine", "report_progress", notable=False, note=NOTE)], TERMINAL],
        AUTHORED: [TERMINAL],
        MANUAL: [TERMINAL],
    }

    def before_response(prompt, count):
        if prompt == "parallel-chat" and count == 0:
            suspended.set()
            assert release.wait(timeout=10)

    env = clock.env | {"TZ": "UTC0"}
    with provider(scenes, before_response=before_response) as (url, submitted):
        with application(package, room / "server", profile, extra_env=env) as (port, _):
            bridge(port, "setup:complete")
            source = add_source(port, url, MODEL)
            create_agent(port, "fixture-agent", provider=source["id"], model=MODEL)
            create_threads(port, "primary", "unrelated", "removed")
            for identity in ("primary", "removed"):
                choose(port, room / "server/exchange", identity, workspace)
            bridge(port, "notifications:update", {"desktop": False})
            snapshot = bridge(port, "conversations:load")
            next(row for row in snapshot["threads"] if row["id"] == "primary")["title"] = "Native Carbon fixture"
            bridge(port, "conversations:save", snapshot)

            def schedule(case, thread="primary"):
                turn = Turn(port, source, case, owner=OWNER, thread=thread)
                activity = turn.approval("schedule_task")
                assert turn.invoke("tools:approve", activity["approvalId"], True)
                turn.finish()
                return json.loads(tool_results(submitted[case][-1])[-1]["content"])

            def settle_next(task):
                clock.move(task["nextRunAt"])
                row = wait_for_runs(port, task["id"], 1)
                bridge(port, "agents:setSchedulePaused", OWNER, task["id"], True)
                return row

            Turn(port, source, "unrelated-chat", owner=OWNER, thread="unrelated").finish()
            notable = schedule("create-notable")
            concurrent = Turn(port, source, "parallel-chat", owner=OWNER, tools=False)
            assert suspended.wait(timeout=5)
            try:
                settled = settle_next(notable)
                recorded = until(
                    lambda: any(item[2] == "scheduled-agent" and item[4] == notable["id"] for item in ledger(profile, "primary")),
                    "scheduled result recorded while the conversation is open",
                )
                assert recorded
            finally:
                release.set()
            concurrent.finish()
            events = ledger(profile, "primary")
            markers = [item for item in events if item[2] == "scheduled-agent"]
            assert len(markers) == 1 and markers[0][2:] == ["scheduled-agent", 1, notable["id"], 0, "complete"]
            assert events[-1][2:] == ["finished", 1, "", 0, "complete"]
            assert events[-1][0] == markers[0][0] and events[-1][0] > 1

            report_id = settled["runs"][0]["carbonId"]
            read = bridge(port, "agents:runTranscript", OWNER, report_id)
            session = bridge(port, "agents:session", OWNER, notable["id"])
            assert session["task"]["carbonId"] == read["carbonId"] == report_id and session["path"] is None
            assert session["markdown"] == read["markdown"]
            assert BRIEF in session["markdown"] and ANSWER in session["markdown"]
            reject(port, "agents:session", 403, "_" * 48, notable["id"])

            failed = schedule("create-failed")
            failed_run = settle_next(failed)["runs"][0]
            assert not failed_run["ok"] and failed_run["carbonId"]
            routine = schedule("create-routine")
            assert not settle_next(routine)["runs"][0]["notable"]
            unbound = bridge(port, "agents:dispatch", OWNER, {
                "agentId": "fixture-agent", "title": "User-authored schedule", "prompt": AUTHORED,
                "source": "schedule", "spec": once(routine["nextRunAt"] + MINUTE), "notify": "always",
            }, None)
            clock.move(unbound["dueAt"])
            wait_for(port, unbound["id"], "done")
            manual = bridge(port, "agents:dispatch", OWNER, {
                "agentId": "fixture-agent", "title": "User-authored manual", "prompt": MANUAL, "source": "manual",
            }, None)
            wait_for(port, manual["id"], "done")
            assert bridge(port, "agents:session", OWNER, manual["id"])["transcript"]["content"] == ANSWER

            removed = schedule("create-detached", "removed")
            update = bridge(port, "conversations:load")
            update["threads"] = [row for row in update["threads"] if row["id"] != "removed"]
            bridge(port, "conversations:save", update)
            assert not state_path(profile, "removed").exists()
            settle_next(removed)
            assert not state_path(profile, "removed").exists()
            results = [(item[4], item[6]) for item in ledger(profile, "primary") if item[2] == "scheduled-agent"]
            assert results == [(notable["id"], "complete"), (failed["id"], "failed")]
            assert all(item[2] != "scheduled-agent" for item in ledger(profile, "unrelated"))
            # The real desktop fixture can now reopen the profile with a stopped provider.
            assert bridge(port, "providers:delete", source["id"])

    return env, notable["id"], failed["id"], report_id, session["markdown"]


def verify(package, room):
    profile = room / "profile"
    profile.mkdir(mode=0o700)
    env, notable, failed, report_id, expected_report = prepare(package, room, profile)
    with application(package, room / "restarted", profile, extra_env=env) as (port, _):
        assert find_task(port, notable)["carbonId"] == report_id
        assert bridge(port, "agents:session", OWNER, notable)["markdown"] == expected_report
        exchange = room / "restarted/exchange"
        destination = room / "scheduled activity.md"
        receipt = export(port, OWNER, exchange, "primary", destination)
        assert bridge(port, "carbon:poll-export", receipt, OWNER)["saved"]
        document = destination.read_text()
        assert stat.S_IMODE(destination.stat().st_mode) == 0o600
        assert f"Scheduled Agent task completed ({notable})" in document
        assert f"Scheduled Agent task failed ({failed})" in document
        assert all(secret not in document for secret in (BRIEF, TITLE, ANSWER, NOTE, FAILED, ROUTINE, AUTHORED, report_id))
        second = export(port, OWNER, exchange, "primary", destination)
        reject(port, "carbon:poll-export", 422, second, OWNER)
        assert destination.read_text() == document


if __name__ == "__main__":
    parser = ArgumentParser(description=__doc__)
    parser.add_argument("--package", type=Path, required=True)
    options = parser.parse_args()
    with TemporaryDirectory(prefix="antimatter-agent-carbon-") as scratch:
        verify(options.package.resolve(strict=True), Path(scratch))
    print("Scheduled Carbon matched the originating chat, kept concurrent chat events and private reports, and exported redacted outcomes after restart.")
