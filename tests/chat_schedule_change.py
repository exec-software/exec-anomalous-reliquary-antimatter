#!/usr/bin/env python3
"""Qualify v55 Chat schedule edits with an active, private ELF Agent run."""

from argparse import ArgumentParser
import json
from pathlib import Path
from tempfile import TemporaryDirectory

from agent_schedules import MINUTE, START, PrivateClock, interval, wait_for_runs
from agent_tasks import application, add_provider, create_agent, find_task, provider as agent_provider, transcript
from desktop_window_actions import reject, until
from elf_package import bridge
from image_preview import choose
from local_chat import MODEL, add_source
from memory_tools import Turn, call, names, provider, tool_results
from movie_workbench import OWNER
from workspace_bridge import create_threads


UPDATE = "update_schedule"
CANCEL = "cancel_schedule"
UPDATED_PROMPT = "REPLACEMENT_SYNTHETIC_BRIEF"


def verify(package, room):
    profile = room / "profile"
    profile.mkdir(mode=0o700)
    workspace = room / "workspace"
    workspace.mkdir()
    clock = PrivateClock(room / "clock")
    scenes = {}
    with (provider(scenes) as (chat_url, received),
          agent_provider("scheduled-fixture") as (worker_url, worker_requests, releases)):
        env = clock.env | {"TZ": "UTC0"}
        with application(package, room / "server", profile, extra_env=env) as (port, _):
            chat_source = add_source(port, chat_url, MODEL)
            worker = add_provider(port, "scheduled-fixture", "scheduled-fixture", worker_url)
            create_agent(port, "schedule-agent", provider=worker, model="scheduled-fixture")
            create_threads(port, "primary")
            choose(port, room / "server/exchange", "primary", workspace)

            def author(prompt, title):
                return bridge(port, "agents:dispatch", OWNER, {
                    "agentId": "schedule-agent", "title": title, "prompt": prompt, "source": "schedule",
                    "spec": interval(1, "clock"), "notify": "never",
                }, None)

            def start(case, tool, **fields):
                scenes[case] = [[call(case, tool, **fields)]]
                return Turn(port, chat_source, case, owner=OWNER)

            def result(case):
                return tool_results(received[case][-1])[-1]["content"]

            def changed(turn):
                return any(event["kind"] == "agents-changed" for event in turn.events)

            def authorize(turn, tool, *, approved=True):
                approval = turn.approval(tool)
                assert approval["tier"] == "write"
                assert turn.invoke("tools:approve", approval["approvalId"], approved)
                turn.finish()
                return approval

            scheduled = author("Hold first", "Existing user schedule")
            identity = scheduled["id"]
            clock.move(scheduled["dueAt"])
            until(lambda: transcript(port, identity) == "scheduled-fixture started. ", "the first scheduled response")

            busy = start("busy-cancel", CANCEL, task=identity)
            authorize(busy, CANCEL)
            assert "running" in result("busy-cancel") and not changed(busy)
            assert find_task(port, identity)["state"] == "running"

            edit = start("change-next-run", UPDATE, task=identity[:12], title="Updated schedule", task_brief=UPDATED_PROMPT,
                         schedule="daily at 09:00", paused=True, notify="never")
            approval = edit.approval(UPDATE)
            assert json.loads(approval["args"])["task"] == identity
            unmodified = find_task(port, identity)
            assert unmodified["title"] == "Existing user schedule" and unmodified["prompt"] == "Hold first"
            assert edit.invoke("tools:approve", approval["approvalId"], True)
            edit.finish()
            saved = json.loads(result("change-next-run"))
            assert saved["title"] == "Updated schedule" and saved["paused"] and saved["state"] == "running" and changed(edit)
            assert saved["origin"] == "user" and UPDATED_PROMPT not in result("change-next-run")
            assert find_task(port, identity)["prompt"] == UPDATED_PROMPT

            releases["Hold first"].set()
            paused = wait_for_runs(port, identity, 1)
            assert paused["state"] == "queued" and paused["paused"] and paused["schedule"] == "Cron 0 9 * * *"
            first = paused["runs"][0]["carbonId"]
            archived = bridge(port, "agents:runTranscript", OWNER, first)
            assert "Hold first" in archived["markdown"] and UPDATED_PROMPT not in archived["markdown"]
            clock.move(paused["dueAt"])
            assert len(worker_requests) == 1

            invalid = start("bad-patch", UPDATE, task=identity, schedule="weekdays at 17:30", notify="invalid", paused=False)
            invalid.finish()
            assert invalid.activities()[-1]["status"] == "failed" and not changed(invalid)
            assert find_task(port, identity) == paused

            refused = start("declined-resume", UPDATE, task=identity, paused=False)
            authorize(refused, UPDATE, approved=False)
            assert not changed(refused) and find_task(port, identity)["paused"]

            resumed = start("resume", UPDATE, task=identity, paused=False)
            authorize(resumed, UPDATE)
            assert changed(resumed)
            upcoming = find_task(port, identity)
            assert not upcoming["paused"] and upcoming["dueAt"] > paused["dueAt"]
            clock.move(upcoming["dueAt"])
            settled = wait_for_runs(port, identity, 2)
            second = settled["runs"][0]["carbonId"]
            assert [request["messages"][-1]["content"] for request in worker_requests] == ["Hold first", UPDATED_PROMPT]
            assert UPDATED_PROMPT in bridge(port, "agents:runTranscript", OWNER, second)["markdown"]

            stale = author("Do not run this task", "Stale schedule")
            target = start("stale-prefix", UPDATE, task=stale["id"][:12], title="An old approval")
            pending = target.approval(UPDATE)
            assert json.loads(pending["args"])["task"] == stale["id"]
            bridge(port, "agents:removeTask", OWNER, stale["id"])
            assert target.invoke("tools:approve", pending["approvalId"], True)
            target.finish()
            assert "no longer exists" in result("stale-prefix") and not changed(target)

            manual = bridge(port, "agents:dispatch", OWNER, {
                "agentId": "schedule-agent", "prompt": "Manual synthetic work", "source": "manual",
            }, None)
            unrelated = start("manual-id", CANCEL, task=manual["id"])
            unrelated.finish()
            assert unrelated.activities()[-1]["status"] == "failed" and not changed(unrelated)
            assert "No active or completed schedule" in result("manual-id")

            cancelled = start("final-cancel", CANCEL, task=identity[:12])
            authorize(cancelled, CANCEL)
            assert changed(cancelled)
            closed = find_task(port, identity)
            assert closed["state"] == "cancelled" and closed["scheduleArchived"] and closed["dueAt"] is None
            assert closed["runs"] == settled["runs"]
            reject(port, "agents:reschedule", 422, OWNER, identity, {"spec": interval(1, "clock")})
            reject(port, "agents:setSchedulePaused", 422, OWNER, identity, False)
            listing = start("after-cancel", "list_schedules")
            authorize(listing, "list_schedules")
            assert json.loads(result("after-cancel")) == {"total": 0, "schedules": []}
            assert names(received["final-cancel"][0]).issuperset({UPDATE, CANCEL})

        with application(package, room / "restarted", profile, extra_env=env) as (port, _):
            clock.move(START + 10 * 24 * 60 * MINUTE)
            retained = find_task(port, identity)
            assert retained["scheduleArchived"] and retained["runs"] == settled["runs"]
            assert bridge(port, "agents:runTranscript", OWNER, first) == archived
            assert UPDATED_PROMPT in bridge(port, "agents:runTranscript", OWNER, second)["markdown"]
            assert sum(request["messages"][-1]["content"] == UPDATED_PROMPT for request in worker_requests) == 1


if __name__ == "__main__":
    parser = ArgumentParser(description=__doc__)
    parser.add_argument("--package", type=Path, required=True)
    options = parser.parse_args()
    with TemporaryDirectory(prefix="antimatter-chat-schedule-change-") as temporary:
        verify(options.package.resolve(strict=True), Path(temporary))
    print("ELF Chat schedule edits preserved an in-flight brief, approvals, paused and resumed runs, exact targets, and cancelled reports after restart.")
