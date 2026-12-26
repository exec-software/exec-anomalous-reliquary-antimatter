#!/usr/bin/env python3
"""Exercise direct installed Engine Profile replacement with a private synthetic user manager."""

from argparse import ArgumentParser
from concurrent.futures import ThreadPoolExecutor
import json
from pathlib import Path
from tempfile import TemporaryDirectory
import time

from elf_package import packaged_server
from runtime_profile_capture import OWNER
from runtime_profiles_apply import add_source, apply_fixture, profiles, receipt_state, wait_for_switch_rejection
from runtime_profiles_lifecycle import manage


def verify(args, scratch):
    with apply_fixture(args, scratch) as (env, bundle, port, fragment, drop, override, config, profile):
        originals = fragment.read_bytes(), drop.read_bytes()
        restarts = scratch / "restarts"

        def records():
            return [json.loads(line) for line in restarts.read_text().splitlines()] if restarts.exists() else []

        def apply(app, selected, plan=None, *, status=200):
            approved = plan or profiles(app, "preview-apply", selected, OWNER)
            assert approved["changeRequired"] and approved["confirmation"]
            return profiles(app, "confirm-apply", selected, approved["confirmation"], OWNER, status=status)

        with packaged_server(bundle, scratch, env, use_fixture_exchange=True) as app:
            add_source(app, port)
            captured = profiles(app, "capture", OWNER)
            straight, first = [row["id"] for row in captured["profiles"]]
            immutable_capture, = (profile / "engine-profile-captures").glob("*.json")
            immutable_bytes = immutable_capture.read_bytes()
            copied = manage(app, first, "copy", captured["profileRevision"])
            second = copied["profiles"][-1]["id"]
            copied = manage(app, second, "update", copied["profileRevision"], {"name": "Three slots", "contextTokens": 24576, "parallel": 3})
            copied = manage(app, first, "copy", copied["profileRevision"])
            third = copied["profiles"][-1]["id"]
            copied = manage(app, third, "update", copied["profileRevision"], {"name": "Four small slots", "contextTokens": 8192, "parallel": 4})
            first_state = apply(app, first)
            first_receipt = receipt_state(profile)
            first_bytes = override.read_bytes()
            first_pid = records()[-1]["pid"]
            assert first_state["activeProfileId"] == first and first_state["actual"] == {"contextTokens": 32768, "parallel": 2}
            assert len(records()) == 1

            old_plan = profiles(app, "preview-apply", second, OWNER)
            assert old_plan["profileName"] == "Three slots" and not old_plan["rollback"]["dropInWasAbsent"]
            assert old_plan["current"] == first_state["actual"] and old_plan["expected"] == {"contextTokens": 24576, "parallel": 3}
            manage(app, second, "update", first_state["profileRevision"], {"name": "Lower latency"})
            apply(app, second, old_plan, status=422)
            assert override.read_bytes() == first_bytes and receipt_state(profile) == first_receipt and len(records()) == 1

            busy = scratch / "busy"
            plan = profiles(app, "preview-apply", second, OWNER)
            busy.touch()
            apply(app, second, plan, status=422)
            busy.unlink()
            assert override.read_bytes() == first_bytes and receipt_state(profile) == first_receipt and len(records()) == 1
            busy_after_reload = scratch / "busy-after-reload"
            busy_after_reload.touch()
            apply(app, second, status=422)
            busy_after_reload.unlink()
            busy.unlink()
            assert len(records()) == 1 and override.read_bytes() == first_bytes
            assert profiles(app, "state", OWNER)["activeProfileId"] == first

            second_state = apply(app, second)
            second_receipt = receipt_state(profile)
            second_bytes = override.read_bytes()
            second_pid = records()[-1]["pid"]
            assert second_state["activeProfileId"] == second and second_state["actual"] == {"contextTokens": 24576, "parallel": 3}
            assert second_receipt["version"] == 4 and second_receipt["profileId"] == second
            assert second_receipt["originalArgvSha"] == first_receipt["originalArgvSha"]
            assert second_receipt["priorAbsence"] == first_receipt["priorAbsence"]
            assert second_receipt["priorOverrideSha"] == first_receipt["overrideSha"]
            assert second_pid != first_pid and len(records()) == 2

            # Simulate stopping after systemctl accepted the restart and before readback recorded readiness.
            journal, = (profile / "engine-profile-switches").glob("*.json")
            journal.write_text(json.dumps(second_receipt | {"phase": "restart-pending"}, separators=(",", ":"), ensure_ascii=False))

        with packaged_server(bundle, scratch, env, use_fixture_exchange=True) as app:
            assert profiles(app, "state", OWNER)["activeProfileId"] == second
            assert receipt_state(profile)["phase"] == "applied" and len(records()) == 2
            wrong = scratch / "wrong-allocation-4"
            wrong.touch()
            apply(app, third, status=422)
            wrong.unlink()
            assert len(records()) == 4 and override.read_bytes() == second_bytes
            assert records()[-1]["argv"] == records()[1]["argv"] and records()[-1]["pid"] != second_pid
            assert receipt_state(profile)["profileId"] == second
            assert profiles(app, "state", OWNER)["activeProfileId"] == second

            third_state = apply(app, third)
            assert third_state["activeProfileId"] == third and third_state["actual"] == {"contextTokens": 8192, "parallel": 4}
            assert len(records()) == 5
            straight_state = apply(app, straight)
            assert straight_state["activeProfileId"] == straight and straight_state["actual"] == {"contextTokens": 65536, "parallel": 1}
            assert len(records()) == 6 and records()[-1]["argv"] == json.loads(config.read_bytes())["original_argv"]
            assert not override.exists() and immutable_capture.read_bytes() == immutable_bytes
            assert (fragment.read_bytes(), drop.read_bytes()) == originals

            # Race the pending owned replacement with an unapproved same-byte inode.
            apply(app, first)
            planned = profiles(app, "preview-apply", second, OWNER)
            pause = scratch / "pause-reload"
            pause.touch()
            with ThreadPoolExecutor(max_workers=1) as calls:
                switching = calls.submit(apply, app, second, planned, status=422)
                try:
                    deadline = time.monotonic() + 10
                    while not (scratch / "reload-waiting").exists() and time.monotonic() < deadline:
                        assert not switching.done(), switching.result()
                        time.sleep(.02)
                    assert (scratch / "reload-waiting").exists() and receipt_state(profile)["phase"] == "published"
                    replacement = override.with_suffix(".competitor")
                    replacement.write_bytes(override.read_bytes())
                    replacement.chmod(0o600)
                    replacement.replace(override)
                    foreign_inode = override.stat().st_ino
                    wait_for_switch_rejection(app, "model-runtime-profiles:preview-apply", ["synthetic-llama", "profile-fixture", third, OWNER],
                                              "Wait for the current engine profile check to finish.")
                finally:
                    pause.unlink(missing_ok=True)
                switching.result(timeout=20)
            blocked = profiles(app, "state", OWNER)
            assert not blocked["supported"] and blocked["activeProfileId"] is None
            assert len(records()) == 7 and override.stat().st_ino == foreign_inode
            assert receipt_state(profile)["phase"] == "published"
            assert (fragment.read_bytes(), drop.read_bytes()) == originals


if __name__ == "__main__":
    parser = ArgumentParser(description=__doc__)
    for name in ("package", "compiler", "stdlib", "web"):
        parser.add_argument(f"--{name}", required=True, type=lambda path: Path(path).resolve())
    with TemporaryDirectory(prefix="am-engine-profile-rotation-") as folder:
        verify(parser.parse_args(), Path(folder))
    print("Verified direct alternate switching, busy refusal, previous-live rollback, stale-generation refusal and exact Straight shot restoration.")
