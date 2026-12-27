#!/usr/bin/env python3
# Copyright (C) MMVIII - MMXXVI Execute Software.  All rights reserved.
# SPDX-License-Identifier: MIT
"""Replay signed health comparisons and check that altered evidence is rejected."""

from argparse import ArgumentParser
from copy import deepcopy
from functools import partial
import json
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import patch

import a2e_compare as compare
import a2e_state as state


# Normalized excerpt of a Linux control. Keep this independent of the patterns
# in check_health_trace. A real comparison also checks the listening process.
TRACE = """poll([{fd=4, events=POLLIN}], 1, 100) = 1 ([{fd=4, revents=POLLIN}])
accept(4, NULL, NULL) = 6
fcntl(6, F_GETFD) = 0
fcntl(6, F_SETFD, FD_CLOEXEC) = 0
fcntl(6, F_GETFL) = 0x2 (flags O_RDWR)
fcntl(6, F_SETFL, O_RDWR|O_NONBLOCK) = 0
setsockopt(6, SOL_TCP, TCP_NODELAY, [1], 4) = 0
getpeername(6, {sa_family=AF_INET, sin_port=htons(49420), sin_addr=inet_addr("127.0.0.1")}, [128 => 16]) = 0
accept(4, NULL, NULL) = -1 EAGAIN (Resource temporarily unavailable)
poll([{fd=4, events=POLLIN}, {fd=6, events=POLLIN}], 2, 100) = 1 ([{fd=6, revents=POLLIN}])
close(6) = 0
poll([{fd=4, events=POLLIN}], 1, 100) = 0 (Timeout)""".splitlines()


def verify(row, *, schema):
    bounds = row["observed_monotonic_ms"]
    state.check_clock(row["scenario"], row, bounds["before"], bounds["after"], schema=schema)
    # Only the live comparison records both wall-clock bounds during launch.
    state.check_services(row["scenario"], row, 0, 10**18)
    control = {key: row["linux_" + key] for key in ("profile", "movie", "health")}
    row.pop("matches_linux_health", None)
    state.compare_movie(row, control)
    assert not control and row["matches_linux_health"] is True


def alterations(original):
    for index in range(-33, 0):
        event = original["services"][index]
        for key, value in event.items():
            if key == "value" and event["operation"] == "std_time.now":
                changed = -1
            elif key == "value" and event["operation"] == "net.peer_address":
                changed = "127.0.0.2:50501"
            else:
                changed = float(value) if type(value) is int else str(value) + "!"
            row = deepcopy(original)
            row["services"][index][key] = changed
            yield f"event {index} {key}", row
        row = deepcopy(original)
        del row["services"][index]
        yield f"missing event {index}", row
        row = deepcopy(original)
        row["services"].insert(index, event.copy())
        yield f"repeated event {index}", row
    for key, value in original["linux_health"].items():
        row = deepcopy(original)
        row["linux_health"][key] = (not value if type(value) is bool else
                                    value + 1 if type(value) is int else value + "!")
        yield "Linux " + key, row
    row = deepcopy(original)
    row["anpg"]["monotonic_ms"].pop()
    yield "missing clock", row
    row = deepcopy(original)
    samples = row["anpg"]["monotonic_ms"]
    samples.append(samples[-1])
    yield "extra clock", row


def trace_alterations():
    for i, line in enumerate(TRACE):
        yield f"missing line {i}", TRACE[:i] + TRACE[i+1:]
        yield f"extra close at {i}", TRACE[:i] + ["close(4) = 0"] + TRACE[i:]
        yield f"altered line {i}", TRACE[:i] + [line + "!"] + TRACE[i+1:]
    for before, after in (("POLLIN", "POLLOUT"), ("O_NONBLOCK", "O_APPEND"),
                          ("TCP_NODELAY", "SO_NOSIGPIPE"), ("100)", "101)"),
                          ("EAGAIN", "EPERM"), ("127.0.0.1", "127.0.0.2")):
        yield before, [line.replace(before, after) for line in TRACE]


def check_rejections(check, cases):
    count = 0
    for label, changed in cases:
        try:
            check(changed)
        except (AssertionError, KeyError, TypeError, ValueError, IndexError):
            count += 1
        else:
            raise AssertionError(f"Accepted altered evidence for {label}")
    return count


def main():
    parser = ArgumentParser(description=__doc__)
    parser.add_argument("comparison", type=Path, nargs="+")
    args = parser.parse_args()
    if not __debug__:
        parser.error("The comparison checks require Python assertions")
    for path in args.comparison:
        report = json.loads(path.read_bytes())
        policy = report["linux_probe_policy"]
        assert policy["schema"] in compare.LOCAL_LIMITS
        compare.check_probe_policy(policy, policy["adapter_sha256"], policy["pattern_sha256"])
        check = partial(verify, schema=policy["schema"])
        server = report["linux_probes"]["server"]["scenarios"]
        second = server["health-reopen"]
        count = 0
        for row in (server["health"], second["first_launch"], second):
            check(row)
            count += check_rejections(check, alterations(row))
        print(f"{path} passed all three launches and rejected {count} altered receipts")

    def observe(rows):
        return state.check_health_trace(rows, SimpleNamespace(pid=123), 44445, 49420)

    with patch.object(state, "listening", return_value=True) as listener:
        assert all(observe(TRACE).values())
        listener.assert_called_once_with(123, 44445, 4)
        count = check_rejections(observe, trace_alterations())
        print(f"Rejected {count} altered Linux socket traces")


if __name__ == "__main__":
    main()
