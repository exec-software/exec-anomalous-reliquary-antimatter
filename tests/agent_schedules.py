#!/usr/bin/env python3
"""Verify Scheduled text tasks against a private provider and controlled interpreter wall clock."""

from argparse import ArgumentParser
from datetime import datetime, timezone
import os
from pathlib import Path
import signal
import subprocess
from tempfile import TemporaryDirectory
import time

from agent_tasks import application, add_provider, create_agent, find_task, provider, transcript, wait_for
from desktop_window_actions import reject, until
from elf_package import bridge
from movie_workbench import OWNER


CLOCK_SOURCE = r"""
#define _GNU_SOURCE
#include <dlfcn.h>
#include <fcntl.h>
#include <stdlib.h>
#include <time.h>
#include <unistd.h>

int clock_gettime(clockid_t clock, struct timespec *stamp) {
    if (clock == CLOCK_REALTIME) {
        const char *path = getenv("ANTIMATTER_FIXTURE_CLOCK_FILE");
        if (path != NULL) {
            int file = open(path, O_CLOEXEC | O_NOFOLLOW | O_RDONLY);
            if (file >= 0) {
                char data[32] = {0};
                ssize_t count = read(file, data, sizeof(data) - 1);
                close(file);
                if (count > 0) {
                    char *end = NULL;
                    long long value = strtoll(data, &end, 10);
                    if (value > 0 && *end == '\n') {
                        stamp->tv_sec = value / 1000;
                        stamp->tv_nsec = (value % 1000) * 1000000;
                        return 0;
                    }
                }
            }
        }
    }
    int (*actual)(clockid_t, struct timespec *) = dlsym(RTLD_NEXT, "clock_gettime");
    return actual(clock, stamp);
}
"""
START = 1800000000000
MINUTE = 60000


class PrivateClock:
    def __init__(self, root):
        root.mkdir(mode=0o700)
        self.path = root / "time"
        library = root / "wall-clock.so"
        subprocess.run(["cc", "-O2", "-x", "c", "-shared", "-fPIC", "-o", library, "-", "-ldl"],
                       input=CLOCK_SOURCE, text=True, check=True, timeout=15)
        self.env = {"LD_PRELOAD": str(library), "ANTIMATTER_FIXTURE_CLOCK_FILE": str(self.path)}
        self.move(START)

    def move(self, stamp):
        candidate = self.path.with_suffix(".next")
        candidate.write_text(f"{stamp}\n")
        os.replace(candidate, self.path)
        return stamp


def order(port, prompt, spec, *, agent="scheduled-agent", source=None):
    arguments = {"agentId": agent, "prompt": prompt, "title": prompt, "source": "schedule", "spec": spec, "notify": "never"}
    choice = None if source is None else {"providerId": source, "modelId": "primary-fixture"}
    return bridge(port, "agents:dispatch", OWNER, arguments, choice)


def pause(port, identity, paused):
    row = bridge(port, "agents:setSchedulePaused", OWNER, identity, paused)
    assert row["paused"] is paused
    return row


def once(stamp):
    return {"kind": "once", "at": stamp}


def interval(minutes, anchor):
    return {"kind": "interval", "minutes": minutes, "anchor": anchor}


def wait_for_runs(port, identity, total):
    return until(lambda: row if len((row := find_task(port, identity))["runs"]) == total else None,
                 f"{identity} to retain {total} runs", timeout=10)


def assert_idle(calls):
    before = len(calls)
    time.sleep(0.35)
    assert len(calls) == before


def verify(package, root):
    profile = root / "profile"
    profile.mkdir(mode=0o700)
    clock = PrivateClock(root / "clock")
    with (provider("primary-fixture") as (url, calls, releases), provider("primary-fixture") as (moved_url, moved_calls, _)):
        with application(package, root / "first", profile, extra_env=clock.env) as (port, process):
            source = add_provider(port, "schedule-source", "primary-fixture", url)
            create_agent(port, "scheduled-agent", provider=source, model="primary-fixture")
            draft = {"agentId": "scheduled-agent", "prompt": "Rejected", "source": "schedule"}
            reject(port, "agents:dispatch", 422, OWNER, draft | {"spec": interval(0, "completion")}, None)
            reject(port, "agents:dispatch", 422, OWNER, draft | {"spec": {"kind": "cron", "expression": "*/0 * * * *"}}, None)
            reject(port, "agents:dispatch", 422, OWNER, draft | {"spec": once(START), "workspace": "/tmp"}, None)
            reject(port, "agents:dispatch", 422, OWNER, draft | {"spec": once(START), "notify": "custom"}, None)
            assert not calls

            first = order(port, "One time only", once(START + MINUTE))
            identity = first["id"]
            assert first["createdAt"] == START and first["dueAt"] == START + MINUTE and first["source"] == "schedule"
            assert first["spec"] == once(START + MINUTE) and not first["paused"]
            assert "scheduleBrief" not in first and "scheduleOrigin" not in first and "answer" not in first
            reject(port, "agents:setSchedulePaused", 403, "_" * 48, identity, True)
            pause(port, identity, True)
            stamp = clock.move(START + 2 * MINUTE)
            assert_idle(calls)
            resumed = pause(port, identity, False)
            assert resumed["dueAt"] == START + MINUTE
            completed = wait_for(port, identity, "done")
            assert completed["dueAt"] is None and completed["finishedAt"] == stamp and len(completed["runs"]) == 1
            assert completed["runs"][0]["ok"] and transcript(port, identity).endswith("Synthetic report.")
            reject(port, "agents:setSchedulePaused", 422, OWNER, identity, True)

            finish_based = order(port, "Hold first", interval(2, "completion"))
            repeated = finish_based["id"]
            assert finish_based["dueAt"] == stamp
            until(lambda: transcript(port, repeated).startswith("primary-fixture started"), "first scheduled interval report")
            assert pause(port, repeated, True)["state"] == "running"
            finished = clock.move(stamp + 1000)
            releases["Hold first"].set()
            settled = wait_for_runs(port, repeated, 1)
            assert settled["state"] == "queued" and settled["paused"] and settled["dueAt"] == finished + 2 * MINUTE
            clock.move(finished + 4 * MINUTE)
            assert_idle(calls)
            resumed = pause(port, repeated, False)
            assert resumed["dueAt"] == finished + 2 * MINUTE
            twice = wait_for_runs(port, repeated, 2)
            assert twice["dueAt"] == finished + 6 * MINUTE and twice["runs"][0]["finishedAt"] == finished + 4 * MINUTE
            assert transcript(port, repeated).endswith("Synthetic report.")
            reports = [run["carbonId"] for run in twice["runs"]]
            assert len(set(reports)) == 2 and all(reports)
            assert (profile / "agent-run-reports").stat().st_mode & 0o777 == 0o700
            reject(port, "agents:runTranscript", 403, "_" * 48, reports[0])
            assert bridge(port, "agents:runTranscript", OWNER, "../tasks.json") is None
            for report, run in zip(reports, twice["runs"], strict=True):
                record = bridge(port, "agents:runTranscript", OWNER, report)
                timestamp = datetime.fromtimestamp(run["startedAt"] / 1000, timezone.utc).isoformat(timespec="milliseconds")
                assert timestamp.replace("+00:00", "Z") in record["markdown"]
                assert "## Request\n\nHold first" in record["markdown"] and record["markdown"].endswith("Synthetic report.\n")
                assert (profile / "agent-run-reports" / f"{report}.md").stat().st_mode & 0o777 == 0o600
            pause(port, repeated, True)

            grid_created = finished + 4 * MINUTE
            grid = order(port, "Fixed slots", interval(3, "clock"))
            grid_id = grid["id"]
            assert grid["dueAt"] == grid_created + 3 * MINUTE
            clock.move(grid_created + 7 * MINUTE)
            grid_run = wait_for_runs(port, grid_id, 1)
            assert grid_run["state"] == "queued" and grid_run["dueAt"] == grid_created + 9 * MINUTE
            grid_paused = pause(port, grid_id, True)
            edited_at = grid_created + 10 * MINUTE
            edit = bridge(port, "agents:reschedule", OWNER, grid_id, {"spec": once(edited_at)})
            assert edit["paused"] is grid_paused["paused"] is True and edit["dueAt"] == edited_at
            assert len(edit["runs"]) == 1
            removed_report = edit["runs"][0]["carbonId"]
            assert bridge(port, "agents:runTranscript", OWNER, removed_report)["markdown"]
            bridge(port, "agents:removeTask", OWNER, grid_id)
            assert bridge(port, "agents:session", OWNER, grid_id) is None
            assert bridge(port, "agents:runTranscript", OWNER, removed_report) is None
            assert not (profile / "agent-run-reports" / f"{removed_report}.md").exists()

            crashed = order(port, "Hold through crash", once(grid_created + 7 * MINUTE + 1000))
            crash_id = crashed["id"]
            crash_due = clock.move(grid_created + 7 * MINUTE + 1000)
            until(lambda: transcript(port, crash_id).startswith("primary-fixture started"), "scheduled task pending during kill")
            assert len(calls) == 5
            process.kill()
            assert process.wait(timeout=6) == -signal.SIGKILL
        releases["Hold through crash"].set()

        with application(package, root / "second", profile, extra_env=clock.env) as (port, _):
            crashed = find_task(port, crash_id)
            assert crashed["paused"] and crashed["state"] == "queued" and not crashed["runs"][0]["ok"]
            assert "Resume it to continue" in crashed["error"] and len(calls) == 5
            clock.move(crash_due + 5 * MINUTE)
            assert_idle(calls)
            assert transcript(port, repeated).endswith("Synthetic report.")
            assert transcript(port, identity).endswith("Synthetic report.")
            assert all(bridge(port, "agents:runTranscript", OWNER, report)["markdown"] for report in reports)
            pause(port, crash_id, False)
            rerun = wait_for(port, crash_id, "done")
            assert len(rerun["runs"]) == 2 and len(calls) == 6 and rerun["runs"][0]["ok"]

            moved_due = clock.move(crash_due + 6 * MINUTE) + MINUTE
            moved = order(port, "Do not follow moved origin", once(moved_due))
            bridge(port, "providers:delete", source)
            add_provider(port, source, "primary-fixture", moved_url)
            clock.move(moved_due)
            until(lambda: find_task(port, moved["id"])["paused"], "changed provider paused a due schedule")
            assert "endpoint changed" in find_task(port, moved["id"])["error"]
            assert not moved_calls and len(calls) == 6
            assert all("tools" not in payload and len(payload["messages"]) == 2 for payload in calls)


if __name__ == "__main__":
    parser = ArgumentParser(description=__doc__)
    parser.add_argument("--package", type=Path, required=True)
    options = parser.parse_args()
    with TemporaryDirectory(prefix="antimatter-agent-schedules-") as scratch:
        verify(options.package.resolve(strict=True), Path(scratch))
    print("Standalone Scheduled verified timers, pause/resume, per-run reports, private retention, and crash safety with a controlled clock.")
