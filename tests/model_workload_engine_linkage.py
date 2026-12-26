#!/usr/bin/env python3
"""Verify named Model Profile activation waits for its confirmed Engine Profile."""

from argparse import ArgumentParser
from concurrent.futures import ThreadPoolExecutor
import json
from pathlib import Path
from tempfile import TemporaryDirectory
import time

from elf_package import bridge, packaged_server
from runtime_profile_capture import MODEL, OWNER, SOURCE
from runtime_profiles_apply import add_source, apply_fixture, profiles, receipt_state

PREVIEW = "model-workloads:preview-engine-activation"
CONFIRM = "model-workloads:confirm-engine-activation"


def new_workload(app, name, runtime=None, *, status=200, owner=OWNER):
    patch = {"name": name, "settings": {"instructions": "A synthetic saved prompt.", "contextTokens": 4096}}
    separate = []
    if runtime is not None:
        patch["runtimeProfileId"] = runtime
        if owner is not None:
            separate.append(owner)
    view = bridge(app, "model-workloads:create", SOURCE, MODEL, patch, *separate, status=status)
    if status == 200:
        return next(row["id"] for row in view["workloads"] if row["name"] == name)
    return None


def set_link(app, workload, runtime, owner=OWNER, status=200):
    return bridge(app, "model-workloads:update", SOURCE, MODEL, workload, {"runtimeProfileId": runtime}, owner, status=status)


def preview(app, workload, *, status=200, owner=OWNER):
    return bridge(app, PREVIEW, SOURCE, MODEL, workload, owner, status=status, timeout=30)


def confirm(app, workload, plan, *, status=200, owner=OWNER):
    return bridge(app, CONFIRM, SOURCE, MODEL, workload, plan["confirmation"], owner, status=status, timeout=40)


def current(app):
    return bridge(app, "model:get")


def pick(app, workload):
    return bridge(app, "model:set", SOURCE, MODEL, workload)


def count_restarts(scratch):
    path = scratch / "restarts"
    return len(path.read_text().splitlines()) if path.exists() else 0


def wait_for_marker(job, marker):
    deadline = time.monotonic() + 10
    while not marker.exists() and time.monotonic() < deadline:
        assert not job.done(), job.result()
        time.sleep(0.02)
    assert marker.exists()


def verify(args, scratch):
    with apply_fixture(args, scratch) as (env, bundle, port, unit, drop, override, manager, profile):
        protected = unit.read_bytes(), drop.read_bytes()
        before = json.loads(manager.read_bytes())
        with packaged_server(bundle, scratch, env, use_fixture_exchange=True) as app:
            add_source(app, port)
            captured = profiles(app, "capture", OWNER)
            straight, alternate = [row["id"] for row in captured["profiles"]]
            first = new_workload(app, "Original conversation settings")
            linked = new_workload(app, "Synthetic linked discussion")
            other = new_workload(app, "Another manual choice")
            prior = bridge(app, "model-workloads:activate", SOURCE, MODEL, first)
            assert prior == current(app) and prior["workloadId"] == first

            new_workload(app, "Without window", alternate, owner=None, status=403)
            new_workload(app, "Unknown runtime", "a" * 32, status=422)
            set_link(app, linked, alternate, owner="0" * 48, status=403)
            set_link(app, linked, "/tmp/untrusted.conf", status=422)
            set_link(app, linked, alternate)
            review = preview(app, linked)
            assert review["workloadId"] == linked and review["profileId"] == alternate and review["mode"] == "apply"
            assert review["confirmation"] and current(app) == prior and not override.exists()
            preview(app, linked, status=403, owner="0" * 48)
            bridge(app, "model-workloads:activate", SOURCE, MODEL, linked, status=422)

            # Ordinary model selection remains metadata-only for the registered profiles.
            assert pick(app, linked)["workloadId"] == linked and not override.exists()
            assert pick(app, first) == prior
            review = preview(app, linked)
            profiles(app, "confirm-apply", alternate, review["confirmation"], OWNER, status=422)
            confirm(app, other, review, status=422)
            confirm(app, linked, review, owner="0" * 48, status=403)
            assert not override.exists() and count_restarts(scratch) == 0

            # A changed workload invalidates the approval, even with the same link.
            bridge(app, "model-workloads:update", SOURCE, MODEL, linked, {"name": "Revised discussion"})
            confirm(app, linked, review, status=422)
            assert current(app) == prior and not override.exists()

            wrong = scratch / "wrong-allocation-2"
            wrong.touch()
            try:
                confirm(app, linked, preview(app, linked), status=422)
            finally:
                wrong.unlink()
            assert count_restarts(scratch) == 2 and current(app) == prior and not override.exists()
            assert receipt_state(profile)["phase"] == "restored"

            # A different valid Chat selection must survive a late in-flight replacement.
            approval = preview(app, linked)
            pause = scratch / "pause-restart"
            pause.touch()
            with ThreadPoolExecutor(max_workers=1) as executor:
                applying = executor.submit(confirm, app, linked, approval, status=422)
                try:
                    wait_for_marker(applying, scratch / "restart-waiting")
                    assert receipt_state(profile)["phase"] == "restart-pending"
                    newer = pick(app, other)
                finally:
                    pause.unlink(missing_ok=True)
                applying.result(timeout=25)
            assert count_restarts(scratch) == 4 and current(app) == newer and not override.exists()
            assert receipt_state(profile)["phase"] == "restored"

            # A fresh review can now apply and only then select the named chat workload.
            approval = preview(app, linked)
            assert current(app) == newer
            selected = confirm(app, linked, approval)
            assert current(app) == selected and selected["workloadId"] == linked and count_restarts(scratch) == 5
            assert receipt_state(profile)["profileId"] == alternate
            confirm(app, linked, approval, status=422)

            same_engine = new_workload(app, "Same verified runtime", alternate)
            busy = scratch / "busy"
            busy.touch()
            try:
                unchanged = preview(app, same_engine)
            finally:
                busy.unlink()
            assert unchanged["mode"] == "none" and unchanged["choice"]["workloadId"] == same_engine
            assert current(app) == unchanged["choice"] and count_restarts(scratch) == 5

            original = new_workload(app, "Original service allocation", straight)
            restore = preview(app, original)
            assert restore["mode"] == "restore" and current(app)["workloadId"] == same_engine
            assert confirm(app, original, restore)["workloadId"] == original
            assert not override.exists() and count_restarts(scratch) == 6
            assert json.loads(manager.read_bytes())["live_argv"] == before["original_argv"]
            view = set_link(app, original, None)
            assert "runtimeProfileId" not in next(row["settings"] for row in view["workloads"] if row["id"] == original)
            assert bridge(app, "model-workloads:activate", SOURCE, MODEL, original)["workloadId"] == original

            bridge(app, "model-workloads:setDefault", SOURCE, MODEL, linked)
            bridge(app, "model-workloads:activate", SOURCE, MODEL, status=422)
            implicit = preview(app, None)
            assert implicit["workloadId"] == linked
            bridge(app, "model-workloads:setDefault", SOURCE, MODEL, original)
            confirm(app, linked, implicit, status=422)
            assert current(app)["workloadId"] == original and count_restarts(scratch) == 6 and not override.exists()
            assert (unit.read_bytes(), drop.read_bytes()) == protected
            assert not (scratch / "unexpected-command").exists()


if __name__ == "__main__":
    parser = ArgumentParser(description=__doc__)
    for name in ("package", "compiler", "stdlib", "web"):
        parser.add_argument(f"--{name}", required=True, type=lambda path: Path(path).resolve())
    with TemporaryDirectory(prefix="am-model-workload-engine-") as directory:
        verify(parser.parse_args(), Path(directory))
    print("Verified owned workload linkage, native review, real apply and rollback, stale choice refusal and unlinked model selection.")
