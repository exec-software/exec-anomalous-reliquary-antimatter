#!/usr/bin/env python3
"""Qualify Chat schedule creation and listing through real private ELF approvals."""

from argparse import ArgumentParser
import json
from pathlib import Path
from tempfile import TemporaryDirectory

from agent_schedules import MINUTE, START, PrivateClock, once, wait_for_runs
from agent_tasks import application, create_agent, wait_for
from desktop_window_actions import reject
from elf_package import bridge
from image_preview import choose
from local_chat import MODEL, add_source
from memory_tools import Turn, call, names, provider, tool_results
from movie_workbench import OWNER
from workspace_bridge import create_threads


CREATE = "schedule_task"
LIST = "list_schedules"
TOOLS = {CREATE, LIST, "update_schedule", "cancel_schedule"}
BRIEF = "PRIVATE_SCHEDULE_BRIEF"
AUTHORED_TASK = "PRIVATE_AUTHORED_BRIEF"


def schedule_call(operation):
    return call(operation, CREATE, agent="schedule-agent", task=BRIEF, title="Approved schedule", schedule="daily at 09:00", notify="never")


def verify(package, room):
    profile = room / "profile"
    profile.mkdir(mode=0o700)
    workspace = room / "workspace"
    workspace.mkdir()
    changed_workspace = room / "changed-workspace"
    changed_workspace.mkdir()
    clock = PrivateClock(room / "clock")
    scenes = {
        "approve": [[schedule_call("create")]],
        "decline": [[schedule_call("declined")]],
        "read-only": [[call("read-list", LIST)]],
        "list": [[call("approved-list", LIST, runs=50)]],
        "full": [[call("full", LIST, runs=0)]],
        "mode-spoof": [[schedule_call("mode-spoof")]],
        "changed": [[schedule_call("stale-confirmation")]],
        "unconfirmed": [],
        "browser": [],
        "tools-off": [],
        "routing-off": [],
        "empty-roster": [],
        "bad-arguments": [[call("forged", CREATE, agent="schedule-agent", task=BRIEF, title="Malformed", schedule="every 5m", workspace="/forged", providerId="somebody")]],
        "unsupported": [[call("not-wired", "cancel_schedule", task="anything")]],
        "bad-calendar": [[call("bad-calendar", CREATE, agent="schedule-agent", task=BRIEF, schedule="every 10 minutes except Tuesdays")]],
        "fixed-grid": [[call("grid", CREATE, agent="schedule-agent", task=BRIEF, title="Fixed grid", schedule="every 2 hours on the clock", notify="never")]],
        BRIEF: [],
        AUTHORED_TASK: [],
        "Manual task": [],
    }
    with provider(scenes) as (url, submitted):
        env = clock.env | {"TZ": "UTC0"}
        with application(package, room / "server", profile, extra_env=env) as (port, _):
            assert bridge(port, "routing:enabled") is True
            reject(port, "routing:set", 403, False, "_" * 48)
            source = add_source(port, url, MODEL)
            create_agent(port, "schedule-agent", provider=source["id"], model=MODEL)
            create_threads(port, "primary", "full", "change", "unconfirmed")
            for thread, folder in [("primary", workspace), ("full", workspace), ("change", changed_workspace)]:
                choose(port, room / "server/exchange", thread, folder)
            conversations = bridge(port, "conversations:load")
            next(entry for entry in conversations["threads"] if entry["id"] == "full")["accessMode"] = "full"
            bridge(port, "conversations:save", conversations)
            manual = bridge(port, "agents:dispatch", OWNER, {
                "agentId": "schedule-agent", "prompt": "Manual task", "source": "manual", "title": "Manual work",
            }, None)
            wait_for(port, manual["id"], "done")
            authored = bridge(port, "agents:dispatch", OWNER, {
                "agentId": "schedule-agent", "title": "User schedule", "prompt": AUTHORED_TASK, "source": "schedule",
                "spec": once(START + MINUTE), "notify": "never", "scheduleOwner": "chat", "scheduleThread": "spoof",
            }, None)
            assert authored["scheduleOwner"] == "user" and "scheduleThread" not in authored

            def visible():
                return bridge(port, "agents:tasks", OWNER)

            def newest_tool(case):
                return tool_results(submitted[case][-1])[-1]["content"]

            for case, kwargs in [
                ("unconfirmed", {"thread": "unconfirmed"}),
                ("browser", {"owner": None}),
                ("tools-off", {"tools": False}),
            ]:
                options = {"owner": OWNER} | kwargs
                Turn(port, source, case, **options).finish()
                assert not names(submitted[case][0]).intersection(TOOLS)

            readonly = Turn(port, source, "read-only", owner=OWNER, mode="read")
            readonly.finish()
            assert [activity["status"] for activity in readonly.activities()] == ["denied"]
            assert readonly.activities()[0]["tier"] == "write"

            denied = Turn(port, source, "decline", owner=OWNER)
            denied_id = denied.approval(CREATE)["approvalId"]
            assert len(visible()) == 2 and len(submitted["decline"]) == 1 and BRIEF not in submitted
            assert denied.invoke("tools:approve", denied_id, False)
            denied.finish()
            assert [activity["status"] for activity in denied.activities()] == ["pending", "denied"]
            assert len(visible()) == 2
            assert not any(event["kind"] == "agents-changed" for event in denied.events)

            spoofed = Turn(port, source, "mode-spoof", owner=OWNER)
            spoofed.approval(CREATE)
            spoofed.invoke("chat:access", "full")
            spoofed.finish()
            assert spoofed.activities()[-1]["status"] == "denied" and len(visible()) == 2

            stale = Turn(port, source, "changed", owner=OWNER, thread="change")
            stale_id = stale.approval(CREATE)["approvalId"]
            changed_workspace.rename(room / "previous-workspace")
            changed_workspace.mkdir()
            assert stale.invoke("tools:approve", stale_id, True)
            stale.finish()
            assert stale.activities()[-1]["status"] == "denied" and len(visible()) == 2

            for case in ("bad-arguments", "bad-calendar", "unsupported"):
                no_call = Turn(port, source, case, owner=OWNER)
                no_call.finish()
                assert set(item["status"] for item in no_call.activities()) == {"failed"}
                assert len(visible()) == 2

            forward = Turn(port, source, "approve", owner=OWNER)
            approval = forward.approval(CREATE)
            assert approval["tier"] == "write" and approval["serverId"] == "antimatter.scheduling"
            assert names(submitted["approve"][0]).intersection(TOOLS) == TOOLS
            assert len(visible()) == 2 and BRIEF not in submitted
            assert forward.invoke("tools:approve", "unrelated-receipt", True) is False
            assert forward.invoke("tools:approve", approval["approvalId"], True)
            assert forward.invoke("tools:approve", approval["approvalId"], True) is False
            forward.finish()
            assert sum(event["kind"] == "agents-changed" for event in forward.events) == 1
            created = json.loads(newest_tool("approve"))
            assert created["origin"] == "chat" and created["nextRunAt"] > START + MINUTE
            assert created["schedule"] == "Cron 0 9 * * *" and created["notify"] == "never"
            assert "prompt" not in created and created["runs"] == []
            assert [row["id"] for row in visible() if row.get("scheduleOwner") == "chat"] == [created["id"]]

            clock.move(START + MINUTE)
            wait_for(port, authored["id"], "done")
            clock.move(created["nextRunAt"])
            row = wait_for_runs(port, created["id"], 1)
            assert row["runs"][0]["ok"] and row["dueAt"] > created["nextRunAt"]
            assert names(submitted[BRIEF][0]) == set()
            assert "Fixture finished." in bridge(port, "agents:runTranscript", OWNER, row["runs"][0]["carbonId"])["markdown"]

            listing = Turn(port, source, "list", owner=OWNER)
            assert listing.approval(LIST)["tier"] == "write"
            assert not tool_results(submitted["list"][0])
            assert listing.invoke("tools:approve", listing.activities()[0]["approvalId"], True)
            listing.finish()
            assert not any(event["kind"] == "agents-changed" for event in listing.events)
            latest = newest_tool("list")
            report = json.loads(latest)
            assert report["total"] == 2
            assert {item["id"]: item["origin"] for item in report["schedules"]} == {created["id"]: "chat", authored["id"]: "user"}
            assert all(len(item["runs"]) == 1 and set(item["runs"][0]) == {"finishedAt", "ok", "notable"} for item in report["schedules"])
            for private in [BRIEF, AUTHORED_TASK, "Fixture finished.", str(workspace), source["id"], manual["id"]]:
                assert private not in latest

            full = Turn(port, source, "full", owner=OWNER, thread="full", mode="full")
            full.finish()
            assert [activity["status"] for activity in full.activities()] == ["running", "done"]
            flat = json.loads(newest_tool("full"))
            assert flat["total"] == 2 and all(item["runs"] == [] for item in flat["schedules"])

            grid = Turn(port, source, "fixed-grid", owner=OWNER, thread="full", mode="full")
            grid.finish()
            periodic = json.loads(newest_tool("fixed-grid"))
            assert periodic["schedule"] == "Every 120 minutes on the clock"
            assert periodic["nextRunAt"] == created["nextRunAt"] + 120 * MINUTE

            assert bridge(port, "routing:set", False, OWNER) is False
            Turn(port, source, "routing-off", owner=OWNER).finish()
            assert not names(submitted["routing-off"][0]).intersection(TOOLS)
            assert bridge(port, "routing:set", True, OWNER) is True
            for agent in bridge(port, "agents:list", OWNER):
                bridge(port, "agents:remove", OWNER, agent["id"], agent["revision"])
            Turn(port, source, "empty-roster", owner=OWNER).finish()
            assert not names(submitted["empty-roster"][0]).intersection(TOOLS)
            assert bridge(port, "routing:set", False, OWNER) is False

        with application(package, room / "restarted", profile, extra_env=env) as (port, _):
            assert bridge(port, "routing:enabled") is False
            survivors = bridge(port, "agents:tasks", OWNER)
            assert {row["id"] for row in survivors if row.get("scheduleOwner") == "chat"} == {created["id"], periodic["id"]}
            assert len(submitted[BRIEF]) == 1


if __name__ == "__main__":
    parser = ArgumentParser(description=__doc__)
    parser.add_argument("--package", type=Path, required=True)
    args = parser.parse_args()
    with TemporaryDirectory(prefix="antimatter-chat-schedule-") as temporary:
        verify(args.package.resolve(strict=True), Path(temporary))
    print("ELF Chat scheduling verified write approvals, confirmed scope, provenance, private listing, due execution and restart.")
