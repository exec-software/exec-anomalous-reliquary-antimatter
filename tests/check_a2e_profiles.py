#!/usr/bin/env python3
# Copyright (C) MMVIII - MMXXVI Execute Software.  All rights reserved.
# SPDX-License-Identifier: MIT
"""Check A2E scenario scheduling with disposable trees and simulated child processes."""

import json
from pathlib import Path
import tempfile
import threading
from types import SimpleNamespace
import unittest
from unittest.mock import patch

import a2e_state as state


class ServerProfileTests(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name)
        (self.root / "share/antimatter").mkdir(parents=True)
        (self.root / "share/antimatter/server.nil").write_bytes(b"test edition")
        (self.root / "antimatter-next.re").write_bytes(b"test archive")
        self.order = ["shared", "busy", "fresh", "private", "occupied", *state.LOOPBACK]
        self.before = set(self.root.iterdir())

    def batch(self, cpus, failure=None, *, policy=state.HEALTH_SCHEMA):
        workers = min(cpus, 4)
        barrier = threading.Barrier(workers, timeout=15)
        seen, workspaces, launches = set(), set(), {}
        guard = threading.Lock()

        def row(name):
            counts = {"steps": 183, "calls": 12} if name == "catalog-seeded" else {"steps": 100, "calls": 10}
            return dict(scenario=name, before_journal=counts, blocked=state.SETTINGS_STOP,
                        calls=100, steps=1000, linux_relay={}, linux_engine={},
                        linux_movie={}, linux_profile={},
                        linux_health=dict.fromkeys(("status", "response_bytes", "response_sha256",
                                                   "body_bytes", "body_sha256")))

        def simulate(cmd, cwd, env, **kwargs):
            name = cmd[-1]
            with guard:
                self.assertNotIn(cwd, workspaces)
                self.assertNotIn(name, seen)
                self.assertEqual(Path(env["HOME"]), cwd / "home")
                workspaces.add(cwd)
                seen.add(name)
                index = len(seen)
            # Force the first cohort to overlap without depending on elapsed time.
            if index <= workers:
                barrier.wait()
            if failure == "child" and name == "occupied":
                raise ValueError("intentional child failure")
            receipt = row(name)
            if name in state.REOPEN:
                receipt["first_launch"] = row(name.removesuffix("-reopen"))
                if name == "movie-reopen" and failure == "counts":
                    receipt["first_launch"]["before_journal"]["steps"] -= 1
            return SimpleNamespace(returncode=0 if name in ("shared", "busy", "occupied") else 1,
                                   stderr=b"", stdout=json.dumps(receipt))

        def observe(_, work, scenario, receipt, *args, schema):
            self.assertEqual(schema, policy)
            self.assertEqual(receipt["scenario"], scenario)
            with guard:
                launches.setdefault(work, []).append(scenario)

        report = {}
        with (patch.object(state.os, "sched_getaffinity", return_value=set(range(cpus))),
              patch.object(state.subprocess, "run", side_effect=simulate),
              patch.object(state, "compare_launch", side_effect=observe), patch.object(state, "check_relaunch")):
            try:
                state.check(self.root, self.root, self.root, report, schema=policy)
            finally:
                self.assertEqual(set(self.root.iterdir()), self.before)
                if failure:
                    self.assertEqual(report["scenarios"], {})
        self.assertEqual(list(report["scenarios"]), self.order)
        self.assertEqual(set(self.order), seen)
        self.assertEqual(len(launches), len(self.order))
        self.assertEqual({tuple(v) for v in launches.values() if len(v) > 1},
                         {(name.removesuffix("-reopen"), name) for name in state.REOPEN})

    def test_limits_and_order(self):
        for policy in (state.HEALTH_SCHEMA, state.PARTICLE_SCHEMA):
            for cpus in (1, 2, 4, 32):
                with self.subTest(cpus=cpus, policy=policy):
                    self.batch(cpus, policy=policy)

    def test_joins_after_child_failure(self):
        with self.assertRaisesRegex(ValueError, "intentional child failure"):
            self.batch(4, "child")

    def test_restart_must_match_independent_launch(self):
        with self.assertRaises(AssertionError):
            self.batch(4, "counts")


if __name__ == "__main__":
    unittest.main()
