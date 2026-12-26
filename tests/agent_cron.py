#!/usr/bin/env python3
"""Qualify v55 cron rules in Matrix and the relocated standalone Scheduled queue."""

from argparse import ArgumentParser
from datetime import datetime
import os
from pathlib import Path
import subprocess
from tempfile import TemporaryDirectory

from agent_schedules import PrivateClock, MINUTE, assert_idle, order, pause, wait_for_runs
from agent_tasks import application, add_provider, create_agent, provider, transcript, find_task
from desktop_window_actions import reject
from elf_package import bridge
from movie_workbench import OWNER


ROOT = Path(__file__).resolve().parent.parent
EASTERN = "EST5EDT,M3.2.0/2,M11.1.0/2"


def epoch(stamp):
    return int(datetime.fromisoformat(stamp + "+00:00").timestamp()) * 1000


def check_parser(directory):
    sdk = Path(os.environ.get("NIL_SDK", ROOT / "build/nil-sdk"))
    compiler = Path(os.environ.get("NIL_COMPILER", sdk / "bin/nilcompiler"))
    interpreter = Path(os.environ.get("NIL_INTERPRETER", sdk / "bin/nilinterpreter"))
    stdlib = Path(os.environ.get("NIL_STD", ROOT / "build/deps/nil/nilstd/src"))
    program = directory / "agent-cron.nil"
    cases = [
        ("UTC0", "0 9 * * *", "2026-11-30T08:00:00", "2026-11-30T09:00:00"),
        ("UTC0", "0 9 * * *", "2026-11-30T09:00:00", "2026-12-01T09:00:00"),
        ("UTC0", "*/15 * * * *", "2026-11-30T09:01:00", "2026-11-30T09:15:00"),
        ("UTC0", "05/15 9,17 * * *", "2026-11-30T10:00:00", "2026-11-30T17:05:00"),
        ("UTC0", "30 8 * * 1-5", "2026-11-28T09:00:00", "2026-11-30T08:30:00"),
        ("UTC0", "0 9 1 * MON", "2026-11-29T12:00:00", "2026-11-30T09:00:00"),
        ("UTC0", "0 9 1 * MON", "2026-11-30T09:00:00", "2026-12-01T09:00:00"),
        ("UTC0", "0 9 * Jan-Mar MON-FRI/2", "2026-12-30T10:00:00", "2027-01-01T09:00:00"),
        ("UTC0", "  0\t9   *  *   SUN ", "2026-11-30T10:00:00", "2026-12-06T09:00:00"),
        ("UTC0", "0 9 * * 7", "2026-11-30T10:00:00", "2026-12-06T09:00:00"),
        ("UTC0", "@Hourly", "2026-11-30T08:10:00", "2026-11-30T09:00:00"),
        ("UTC0", "@midnight", "2026-11-30T08:10:00", "2026-12-01T00:00:00"),
        ("UTC0", "@daily", "2026-11-30T08:10:00", "2026-12-01T00:00:00"),
        ("UTC0", "@weekly", "2026-11-30T08:10:00", "2026-12-06T00:00:00"),
        ("UTC0", "@monthly", "2026-11-30T08:10:00", "2026-12-01T00:00:00"),
        ("UTC0", "@yearly", "2026-11-30T08:10:00", "2027-01-01T00:00:00"),
        ("UTC0", "@annually", "2026-11-30T08:10:00", "2027-01-01T00:00:00"),
        ("UTC0", "0 9 29 2 *", "2027-12-31T10:00:00", "2028-02-29T09:00:00"),
        ("UTC0", "0 9 29 2 *", "2028-03-01T10:00:00", None),
        ("UTC0", "0 9 30 2 *", "2026-11-30T10:00:00", None),
        (EASTERN, "0 9 * * *", "2027-03-13T15:00:00", "2027-03-14T13:00:00"),
        (EASTERN, "30 2 * * *", "2027-03-14T06:59:00", "2027-03-15T06:30:00"),
        (EASTERN, "0 3 * * *", "2027-03-14T06:59:00", "2027-03-14T07:00:00"),
        (EASTERN, "30 1 * * *", "2027-11-07T05:01:00", "2027-11-07T05:30:00"),
        (EASTERN, "30 1 * * *", "2027-11-07T06:10:00", "2027-11-08T06:30:00"),
        (EASTERN, "* * * * *", "2027-11-07T06:59:59", "2027-11-07T07:00:00"),
        ("NPT-5:45", "0 9 * * *", "2027-03-13T02:00:00", "2027-03-13T03:15:00"),
    ]
    if Path("/usr/share/zoneinfo/Pacific/Apia").is_file():
        cases.append(("Pacific/Apia", "0 12 * * *", "2011-12-29T22:30:00", "2011-12-30T22:00:00"))

    for flags in ([], ["--emit-binary-nil"]):
        subprocess.run([compiler, "--quiet", "--no-bundle", *flags, "-I", stdlib, "-I", ROOT / "backend",
                        "-o", program, ROOT / "tests/agent_cron.matrix"], check=True, timeout=30)

        def invoke(expression, after, zone):
            return subprocess.run([interpreter, "--no-ai", program, "--", expression, str(epoch(after))],
                                  env=os.environ | {"TZ": zone}, text=True, capture_output=True, timeout=3)

        for zone, expression, after, expected in cases:
            result = invoke(expression, after, zone)
            assert result.returncode == 0 and result.stdout.strip() == ("none" if expected is None else str(epoch(expected))), (
                zone, expression, after, expected, result.stdout, result.stderr)

        invalid = {
            "@someday": "five fields", "0 9 * *": "five fields", "*/0 * * * *": "step", "*/ * * * *": "step",
            "5/2/3 * * * *": "step", "0, * * * *": "list", "0 24 * * *": "hour", "9-5 * * * *": "range",
            "0 0 * * 9": "weekday", "0 0 * * sunday": "weekday", "0 9 * foo *": "month",
            "0 0 * * * " + " " * 512: "512 bytes", "0 0 -1 * *": "day-of-month",
        }
        for expression, notice in invalid.items():
            result = invoke(expression, "2026-11-30T08:00:00", "UTC0")
            assert result.returncode == 2 and notice in result.stdout, (expression, result.stdout, result.stderr)


def check_package(package, directory):
    clock = PrivateClock(directory / "clock")
    profile = directory / "profile"
    profile.mkdir(mode=0o700)
    before = clock.move(epoch("2027-03-13T15:00:00"))
    with provider("primary-fixture") as (url, calls, _):
        with application(package, directory / "first", profile, extra_env=clock.env | {"TZ": EASTERN}) as (port, _):
            source = add_provider(port, "calendar-source", "primary-fixture", url)
            create_agent(port, "scheduled-agent", provider=source, model="primary-fixture")

            reject(port, "agents:dispatch", 422, OWNER, {
                "agentId": "scheduled-agent", "prompt": "never", "source": "schedule",
                "spec": {"kind": "cron", "expression": "0 9 30 2 *"},
            }, None)
            created = order(port, "Local calendar fixture", {"kind": "cron", "expression": "0 9 * * *"})
            identity = created["id"]
            due = epoch("2027-03-14T13:00:00")
            assert created["createdAt"] == before and created["dueAt"] == due
            clock.move(due - 1)
            assert_idle(calls)
            clock.move(due)
            finished = wait_for_runs(port, identity, 1)
            assert finished["dueAt"] == epoch("2027-03-15T13:00:00")
            assert transcript(port, identity).endswith("Synthetic report.")
            pause(port, identity, True)
            later = clock.move(epoch("2027-03-16T13:04:00"))
            assert_idle(calls)
            resumed = pause(port, identity, False)
            assert resumed["dueAt"] == epoch("2027-03-17T13:00:00")
            alias = bridge(port, "agents:reschedule", OWNER, identity, {"spec": {"kind": "cron", "expression": "@DAILY"}})
            assert alias["spec"]["expression"] == "@DAILY" and alias["dueAt"] == epoch("2027-03-17T04:00:00") and alias["dueAt"] > later
            assert len(alias["runs"]) == 1 and len(calls) == 1

        with application(package, directory / "second", profile, extra_env=clock.env | {"TZ": EASTERN}) as (port, _):
            restored = find_task(port, identity)
            assert restored["dueAt"] == alias["dueAt"]
            clock.move(restored["dueAt"] - MINUTE)
            assert_idle(calls)
            clock.move(restored["dueAt"])
            finished = wait_for_runs(port, identity, 2)
            assert finished["dueAt"] == epoch("2027-03-18T04:00:00") and len(calls) == 2


if __name__ == "__main__":
    parser = ArgumentParser(description=__doc__)
    parser.add_argument("--package", type=Path)
    options = parser.parse_args()
    with TemporaryDirectory(prefix="antimatter-agent-cron-") as scratch:
        directory = Path(scratch)
        check_parser(directory)
        if options.package:
            check_package(options.package.resolve(strict=True), directory)
    print("Matrix cron verified v55 grammar, local-time DST, strict due stamps, and bounded invalid schedules.")
