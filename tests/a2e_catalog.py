# Copyright (C) MMVIII - MMXXVI Execute Software.  All rights reserved.
# SPDX-License-Identifier: MIT
"""Exercise the signed probe comparison with synthetic policy and service mutations."""

from copy import deepcopy
import unittest

import a2e_compare as compare
import a2e_state as state


class CatalogChecks(unittest.TestCase):
    def test_probe_scope(self):
        for schema in (compare.STARTUP_SCHEMA, compare.CATALOG_SCHEMA):
            policy = deepcopy(compare.expected_probe_policy(schema, "adapter"))
            policy.update(desktop_anpg="desktop", listener_anpg="listener")
            compare.check_probe_policy(policy, "adapter")
            with self.assertRaises(AssertionError):
                compare.check_probe_policy(policy, "wrong")
            with self.assertRaises(AssertionError):
                compare.check_probe_policy(dict(policy, extra=True), "adapter")
            for role in ("server", "desktop"):
                expanded = deepcopy(policy)
                expanded["operations"][role].append("file.read")
                with self.assertRaises(AssertionError):
                    compare.check_probe_policy(expanded, "adapter")
            if schema == compare.STARTUP_SCHEMA:
                with self.assertRaises(AssertionError):
                    compare.check_probe_policy(dict(policy, catalog={}), "adapter")
                continue
            prior = deepcopy(policy)
            prior["catalog"].pop("checksum")
            prior["operations"]["server"].remove("checksum.sha256_hex")
            with self.assertRaises(AssertionError):
                compare.check_probe_policy(prior, "adapter")
            for patch in ({"fixtures": ["catalog"]}, {"path": "/state"}, {"limit": 4097},
                          {"draws": True}, {"snapshot_bytes": 4096.0}, {"journal_bytes": 32},
                          {"missing": []}, {"lock": "other.lock"}, {"checksum": "other"}):
                with self.subTest(patch=patch), self.assertRaises(AssertionError):
                    compare.check_probe_policy(dict(policy, catalog=policy["catalog"] | patch), "adapter")

    def test_health_policy_extends_the_exact_catalog_scope(self):
        policy = deepcopy(compare.expected_probe_policy(compare.HEALTH_SCHEMA, "adapter", "matcher"))
        policy.update(desktop_anpg="desktop", listener_anpg="listener")
        compare.check_probe_policy(policy, "adapter", "matcher")
        prior = compare.expected_probe_policy(compare.CATALOG_SCHEMA, "adapter")
        self.assertEqual(policy["catalog"], prior["catalog"])
        self.assertEqual(policy["operations"]["desktop"], prior["operations"]["desktop"])
        for matcher in (None, "other"):
            with self.subTest(matcher=matcher), self.assertRaises(AssertionError):
                compare.check_probe_policy(policy, "adapter", matcher)
        for family, field, value in (
                ("catalog", "limit", 4096.0), ("settings", "reopen", "rewrite"),
                ("relay", "draws", True), ("engine", "keyring", "auto"),
                ("movie", "clock_limit", 128), ("health", "clients", 2),
                ("health", "request", dict(policy["health"]["request"], path="/")),
                ("health", "wait", dict(policy["health"]["wait"], count=3)),
                ("health", "response", dict(policy["health"]["response"], max_bytes=1025))):
            changed = deepcopy(policy)
            changed[family][field] = value
            with self.subTest(family=family, field=field), self.assertRaises(AssertionError):
                compare.check_probe_policy(changed, "adapter", "matcher")
        for role in ("server", "desktop"):
            changed = deepcopy(policy)
            changed["operations"][role].append("net.accept")
            with self.subTest(role=role), self.assertRaises(AssertionError):
                compare.check_probe_policy(changed, "adapter", "matcher")

    def test_local_limits_bound_to_signed_schema(self):
        old = compare.expected_probe_policy(compare.HEALTH_SCHEMA, "adapter", "matcher")
        for schema, limit, other in ((compare.HEALTH_SCHEMA, 256, 288), (compare.PARTICLE_SCHEMA, 288, 256)):
            policy = deepcopy(old)
            policy.update(schema=schema, desktop_anpg="desktop", listener_anpg="listener")
            for family in ("movie", "health"):
                policy[family]["local_limit"] = limit
            compare.check_probe_policy(policy, "adapter", "matcher")
            for movie, health in ((other, limit), (limit, other), (other, other),
                                  (limit + 1, limit), (limit, float(limit)), (True, limit)):
                bad = deepcopy(policy)
                bad["movie"]["local_limit"] = movie
                bad["health"]["local_limit"] = health
                with self.subTest(schema=schema, movie=movie, health=health), self.assertRaises(AssertionError):
                    compare.check_probe_policy(bad, "adapter", "matcher")

    def test_profile_clocks_are_specific_to_each_schema(self):
        for schema, other, idle, busy, index in (
                (compare.HEALTH_SCHEMA, compare.PARTICLE_SCHEMA, 75, 110, 40),
                (compare.PARTICLE_SCHEMA, compare.HEALTH_SCHEMA, 77, 113, 41)):
            for name in state.WITH_MOVIE:
                values = [1] * index + [101] * (idle - index) if name in state.MOVIE else [1] * busy
                receipt = {"anpg": {"grants": ["edition_read", "clock_read"], "monotonic_ms": values}}
                with self.subTest(schema=schema, name=name):
                    state.check_clock(name, receipt, 1, 101, schema=schema)
                    with self.assertRaises(AssertionError):
                        state.check_clock(name, receipt, 1, 101, schema=other)
                    if name in state.MOVIE:
                        values[index] = 1
                        with self.assertRaisesRegex(AssertionError, "wait returned early"):
                            state.check_clock(name, receipt, 1, 101, schema=schema)

    def test_target_inventory(self):
        rows = [{"namespace": "std_time", "target": "now", "sites": 2},
                {"namespace": "intrinsic", "target": "file.exists", "sites": 1}]
        meta = {"interop_targets": rows, "direct_interop_sites": 3, "unique_direct_interop_targets": 2,
                "service_families": {"std_time": 2, "intrinsic.file": 1}}
        requested = ["std_time.now", "file.exists"]
        compare.check_targets("server", meta, requested)
        with self.assertRaises(AssertionError):
            compare.check_targets("server", meta, requested + ["file.list_verified_rooted_directory"])
        for patch in ({"unique_direct_interop_targets": 3}, {"direct_interop_sites": 4},
                      {"interop_targets": [rows[0], dict(rows[1], sites=True)]},
                      {"interop_targets": [rows[0], rows[0]]},
                      {"service_families": {"std_time": 1, "intrinsic.file": 2}}):
            with self.subTest(patch=patch), self.assertRaises(AssertionError):
                compare.check_targets("server", meta | patch, requested)

    def test_dedicated_server_clock_keeps_literal_interop_counts(self):
        row = {"namespace": "intrinsic", "target": "file.exists", "sites": 1}
        meta = {"interop_targets": [row], "direct_interop_sites": 1,
                "unique_direct_interop_targets": 1, "service_families": {"intrinsic.file": 1},
                "opcodes": {"TIME_NOW": 126, "TIME_SLEEP": 1}}
        requested = ["std_time.now", "file.exists"]
        original = deepcopy(meta)
        compare.check_targets("server", meta, requested)
        self.assertEqual(meta, original)
        for counts in (None, [], {}, {"TIME_SLEEP": 1}, *({"TIME_NOW": n}
                       for n in (0, -1, 1_000_001, True, 1.0, "1", None))):
            with self.subTest(opcodes=counts), self.assertRaises(AssertionError):
                compare.check_targets("server", meta | {"opcodes": counts}, requested)
        for patch in ({"unique_direct_interop_targets": 2}, {"direct_interop_sites": 127},
                      {"service_families": {"std_time": 126, "intrinsic.file": 1}}):
            with self.subTest(patch=patch), self.assertRaises(AssertionError):
                compare.check_targets("server", meta | patch, requested)
        with self.assertRaises(AssertionError):
            compare.check_targets("desktop", meta, requested)
        with self.assertRaises(AssertionError):
            compare.check_targets("server", meta, requested + ["std_time.monotonic_milliseconds"])

    def check_seeded(self, rows):
        state.check_catalog("catalog-seeded", rows, "7:9", "7:10", (1, 3))

    def test_seeded_result_and_entropy(self):
        rows = deepcopy(state.catalog_services("catalog-seeded", "7:9", "7:11", 2))
        self.check_seeded(rows)
        self.assertEqual([entry["name"] for entry in rows[0]["value"]], ["archive", "marker.txt"])
        for bad in (rows[:-1], rows[::-1], rows + [rows[-1]],
                    [dict(rows[0], limit=4097), *rows[1:]],
                    [dict(row, value="unexpected") if row["operation"] == "random.bytes" else row for row in rows]):
            with self.assertRaises(AssertionError):
                self.check_seeded(bad)
        for patch in ({"name": "other"}, {"kind": "directory"}, {"size": 4.0}, {"modified_ms": 0}):
            bad = deepcopy(rows)
            bad[0]["value"][1].update(patch)
            with self.subTest(patch=patch), self.assertRaises(AssertionError):
                self.check_seeded(bad)
        with self.assertRaises(AssertionError):
            state.check_catalog("catalog", rows, "7:9", "7:10", (1, 3))
        with self.assertRaises(AssertionError):
            state.check_catalog("catalog-seeded", rows, "7:12", "7:10", (1, 3))

    def test_settings_identity_lock_and_checksum(self):
        for identity, handle in (("7:9", 2), ("7:10", 2), ("9:11", 2), ("7:11", 1), ("7:11", 3), ("7:11", True)):
            with self.subTest(identity=identity, handle=handle), self.assertRaises(AssertionError):
                self.check_seeded(state.catalog_services("catalog-seeded", "7:9", identity, handle))
        for offset, patch in ((-5, {"value": "7:12"}), (-4, {"value": 0}), (-3, {"error": ""}),
                              (-2, {"path": "/state/.server.lock"}), (-1, {"value": "wrong"}), (-1, {"bytes": 5})):
            rows = state.catalog_services("catalog-seeded", "7:9", "7:11", 2)
            rows[offset].update(patch)
            with self.subTest(offset=offset, patch=patch), self.assertRaises(AssertionError):
                self.check_seeded(rows)

    def test_catalog_declaration_in_split_sdk(self):
        original = {"function": "nil__std__io__write_bytes_durable", "line": 609,
                    "interop": "file.write_bytes_durable"}
        split = original | {"line": 611}
        empty = {"blocked": split, "calls": 55, "steps": 550,
                 "before_journal": {"calls": 50, "steps": 500}}
        seeded = empty | {"before_journal": {"calls": 52, "steps": 510}}
        for stop in (original, split):
            state.check_catalog_pair(empty | {"blocked": stop}, seeded | {"blocked": stop},
                                     schema=state.PARTICLE_SCHEMA)
        with self.assertRaises(AssertionError):
            state.check_catalog_stop(empty, schema=state.HEALTH_SCHEMA)
        with self.assertRaises(AssertionError):
            state.check_catalog_pair(empty, seeded | {"blocked": original}, schema=state.PARTICLE_SCHEMA)
        for patch in ({"line": 610}, {"line": 611.0}, {"line": True}, {"line": 612},
                      {"function": "other"}, {"interop": "file.write"}, {"other": 1}):
            with self.subTest(patch=patch), self.assertRaises(AssertionError):
                state.check_catalog_stop(empty | {"blocked": split | patch}, schema=state.PARTICLE_SCHEMA)

    def test_only_compare_counters_before_journal_entropy(self):
        empty = {"blocked": state.SETTINGS_STOP, "calls": 55, "steps": 550,
                 "before_journal": {"calls": 50, "steps": 500}}
        seeded = {"blocked": state.SETTINGS_STOP, "calls": 54, "steps": 545,
                  "before_journal": {"calls": 52, "steps": 510}}
        state.check_catalog_pair(empty, seeded)
        for patch in ({"calls": 50}, {"calls": 54}, {"steps": 500}, {"steps": 600}, {"steps": 501.0}):
            invalid = dict(seeded, before_journal=seeded["before_journal"] | patch)
            with self.subTest(patch=patch), self.assertRaises(AssertionError):
                state.check_catalog_pair(empty, invalid)
        with self.assertRaises(AssertionError):
            state.check_catalog_stop(dict(empty, blocked=dict(state.SETTINGS_STOP, line=0)))
        with self.assertRaises(AssertionError):
            state.check_catalog_stop(dict(empty, blocked={
                "function": "nil__std__text__to_bytes", "line": 937, "interop": "text.to_bytes"}))

    def test_clock(self):
        receipt = {"anpg": {"grants": ["edition_read", "clock_read"], "monotonic_ms": [1, 2, 3, 4, 5]}}
        state.check_clock("catalog", receipt, 1, 5)
        for samples in ([1, 2, 3, 4], [1, 3, 2, 4, 5], [1, 2, 3, 5, 6], [True, 2, 3, 4, 5]):
            bad = dict(receipt, anpg=dict(receipt["anpg"], monotonic_ms=samples))
            with self.subTest(samples=samples), self.assertRaises(AssertionError):
                state.check_clock("catalog", bad, 1, 5)


if __name__ == "__main__":
    unittest.main()
