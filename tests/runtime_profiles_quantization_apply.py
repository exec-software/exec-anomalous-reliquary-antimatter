#!/usr/bin/env python3
"""Exercise quantified live -m changes against a private fixture-owned user service."""

from argparse import ArgumentParser
from concurrent.futures import ThreadPoolExecutor
import json
from pathlib import Path
from tempfile import TemporaryDirectory
import time

from elf_package import bridge, packaged_server
from runtime_profile_capture import OWNER
from runtime_profiles_apply import add_source, apply_fixture, profiles, receipt_state
from runtime_profiles_lifecycle import manage
from runtime_profiles_weights import FIRST, SECOND, install_fixture, wait_for_metadata, write_journal


def read_restarts(scratch):
    log = scratch / "restarts"
    return [json.loads(line) for line in log.read_text().splitlines()] if log.exists() else []


def weights_argument(manager):
    words = json.loads(manager.read_bytes())["live_argv"]
    return Path(words[words.index("-m") + 1])


def confirm(app, profile_id, plan=None, *, status=200):
    proposed = plan or profiles(app, "preview-apply", profile_id, OWNER)
    assert proposed["confirmation"] and proposed["changeRequired"], proposed
    return profiles(app, "confirm-apply", profile_id, proposed["confirmation"], OWNER, status=status)


def ready_fixture(scratch, rows, app, port, variant):
    add_source(app, port)
    wait_for_metadata(app, variant.name)
    for identity, row in rows:
        if row["variant"]["quant"] == "Q6_0":
            wait_for_metadata(app, identity)
    captured = profiles(app, "capture", OWNER)
    available = {item["quant"]: item for item in captured["quantizations"]}
    assert set(available) == {"Q4_K_M", "Q5_K_M", "Q6_0"}, captured
    keys = {label: item["weightKey"] for label, item in available.items()}
    paths = {label: Path(item["path"]) for label, item in available.items()}
    (scratch / "weight-targets.json").write_text(json.dumps({keys[label]: str(path) for label, path in paths.items()}))
    return captured, keys, paths


def verify(args, scratch):
    baseline, variant, rows = install_fixture(scratch, third_quant=True)
    second_shard = variant / SECOND
    second_bytes = second_shard.read_bytes()
    with apply_fixture(args, scratch, weights=baseline, model_option="-m") as (env, bundle, port, fragment, initial_drop, override, manager, profile):
        env["HF_HUB_CACHE"] = str(scratch / "fixture-cache")
        write_journal(profile, rows)
        initial_files = fragment.read_bytes(), initial_drop.read_bytes()
        original_argv = json.loads(manager.read_bytes())["original_argv"]
        assert weights_argument(manager) == baseline

        with packaged_server(bundle, scratch, env, use_fixture_exchange=True) as app:
            captured, keys, paths = ready_fixture(scratch, rows, app, port, variant)
            assert paths["Q5_K_M"] == variant / FIRST
            original, first = (row["id"] for row in captured["profiles"])
            immutable, = (profile / "engine-profile-captures").glob("*.json")
            original_capture = immutable.read_bytes()
            bad_key = f"{variant.name}:" + "a" * 64
            manage(app, first, "update", captured["profileRevision"], {"weightKey": bad_key}, status=422)
            manage(app, first, "update", captured["profileRevision"], {"modelPath": str(variant / FIRST)}, status=422)
            manage(app, original, "update", captured["profileRevision"], {"weightKey": keys["Q5_K_M"]}, status=422)
            chosen = manage(app, first, "update", captured["profileRevision"], {"weightKey": keys["Q5_K_M"]})
            assert chosen["profiles"][1]["weightKey"] == keys["Q5_K_M"] and not override.exists()
            stale = profiles(app, "preview-apply", first, OWNER)
            assert stale["current"]["modelPath"] == str(baseline) and stale["expected"]["modelPath"] == str(variant / FIRST), stale
            chosen = manage(app, first, "update", chosen["profileRevision"], {"name": "Q5 verified"})
            confirm(app, first, stale, status=422)

            # The second shard was never read by first-shard metadata inspection.
            # Changing only those bytes must refuse Apply before creating a drop-in.
            second_shard.write_bytes(b"?" + second_bytes[1:])
            try:
                confirm(app, first, status=422)
            finally:
                second_shard.write_bytes(second_bytes)
            assert not read_restarts(scratch) and not override.exists()

            busy = scratch / "busy"
            approved = profiles(app, "preview-apply", first, OWNER)
            busy.touch()
            try:
                confirm(app, first, approved, status=422)
            finally:
                busy.unlink()
            assert not read_restarts(scratch) and not override.exists()
            active = confirm(app, first)
            initial = receipt_state(profile)
            exact_first_override = override.read_bytes()
            assert active["activeProfileId"] == first and active["actual"]["modelPath"] == str(paths["Q5_K_M"])
            assert weights_argument(manager) == paths["Q5_K_M"] and len(read_restarts(scratch)) == 1
            assert initial["version"] == 5 and initial["weightOriginal"] == initial["weightBefore"] == keys["Q4_K_M"]
            assert initial["weightAfter"] == initial["profileWeightKey"] == keys["Q5_K_M"]

            copied = manage(app, first, "copy", active["profileRevision"])
            second = copied["profiles"][-1]["id"]
            assert copied["profiles"][-1]["weightKey"] == keys["Q5_K_M"]
            manage(app, second, "update", copied["profileRevision"], {"name": "Q6 verified", "contextTokens": 24576,
                                                                    "parallel": 3, "weightKey": keys["Q6_0"]})
            wrong = scratch / "wrong-allocation-3"
            wrong.touch()
            try:
                confirm(app, second, status=422)
            finally:
                wrong.unlink()
            assert weights_argument(manager) == paths["Q5_K_M"] and override.read_bytes() == exact_first_override
            assert receipt_state(profile)["profileId"] == first and len(read_restarts(scratch)) == 3

            approval = profiles(app, "preview-apply", second, OWNER)
            pause = scratch / "pause-reload"
            waiting = scratch / "reload-waiting"
            pause.touch()
            with ThreadPoolExecutor(max_workers=1) as executor:
                applying = executor.submit(confirm, app, second, approval, status=422)
                try:
                    deadline = time.monotonic() + 10
                    while not waiting.exists() and time.monotonic() < deadline:
                        assert not applying.done(), applying.result()
                        time.sleep(0.02)
                    assert waiting.exists() and receipt_state(profile)["phase"] == "published"
                    after = paths["Q6_0"]
                    duplicate = after.with_suffix(".replacement")
                    duplicate.write_bytes(after.read_bytes())
                    duplicate.chmod(0o600)
                    duplicate.replace(after)
                finally:
                    pause.unlink(missing_ok=True)
                applying.result(timeout=25)
            assert weights_argument(manager) == paths["Q5_K_M"] and override.read_bytes() == exact_first_override
            assert receipt_state(profile)["profileId"] == first and len(read_restarts(scratch)) == 3

            waiting.unlink()
            approval = profiles(app, "preview-apply", second, OWNER)
            pause.touch()
            with ThreadPoolExecutor(max_workers=1) as executor:
                applying = executor.submit(confirm, app, second, approval)
                try:
                    waiting = scratch / "reload-waiting"
                    deadline = time.monotonic() + 10
                    while not waiting.exists() and time.monotonic() < deadline:
                        assert not applying.done(), applying.result()
                        time.sleep(0.02)
                    assert waiting.exists()
                    bridge(app, "hub:remove", variant.name, False, status=422)
                    bridge(app, "hub:remove", baseline.parent.name, True, status=422)
                finally:
                    pause.unlink(missing_ok=True)
                switched = applying.result(timeout=25)
            rotated = receipt_state(profile)
            assert switched["actual"]["modelPath"] == str(paths["Q6_0"])
            assert weights_argument(manager) == paths["Q6_0"] and len(read_restarts(scratch)) == 4
            assert rotated["version"] == 6 and rotated["weightOriginal"] == keys["Q4_K_M"]
            assert rotated["weightBefore"] == keys["Q5_K_M"] and rotated["weightAfter"] == keys["Q6_0"]
            assert rotated["originalArgvSha"] == initial["originalArgvSha"] and rotated["priorAbsence"] == initial["priorAbsence"]

            # An interrupted transaction may be settled only after cold readback verifies its shards.
            receipt, = (profile / "engine-profile-switches").glob("*.json")
            receipt.write_text(json.dumps(rotated | {"phase": "restart-pending"}, ensure_ascii=False, separators=(",", ":")))

        with packaged_server(bundle, scratch, env, use_fixture_exchange=True) as app:
            wait_for_metadata(app, variant.name)
            weight_id = keys["Q6_0"].split(":", 1)[0]
            wait_for_metadata(app, weight_id)
            second_shard.write_bytes(b"?" + second_bytes[1:])
            try:
                unverified = profiles(app, "state", OWNER)
                assert not unverified["supported"] and receipt_state(profile)["phase"] == "restart-pending", unverified
            finally:
                second_shard.write_bytes(second_bytes)
            observed = profiles(app, "state", OWNER)
            assert observed["activeProfileId"] == second and receipt_state(profile)["phase"] == "applied"
            assert len(read_restarts(scratch)) == 4
            copy = manage(app, second, "copy", observed["profileRevision"])
            default_profile = copy["profiles"][-1]["id"]
            manage(app, default_profile, "update", copy["profileRevision"], {"name": "Service weights", "weightKey": ""})
            default_plan = profiles(app, "preview-apply", default_profile, OWNER)
            assert default_plan["current"]["modelPath"] == str(paths["Q6_0"])
            assert default_plan["expected"]["modelPath"] == str(baseline)
            default_state = confirm(app, default_profile, default_plan)
            assert default_state["actual"]["modelPath"] == str(baseline) and weights_argument(manager) == baseline
            assert receipt_state(profile)["weightAfter"] == keys["Q4_K_M"] and len(read_restarts(scratch)) == 5
            confirm(app, first)
            final = confirm(app, original)
            assert final["activeProfileId"] == original and final["actual"]["modelPath"] == str(baseline)
            assert receipt_state(profile)["phase"] == "restored" and not override.exists()
            records = read_restarts(scratch)
            assert len(records) == 7 and records[-1]["argv"] == original_argv
            assert immutable.read_bytes() == original_capture and (fragment.read_bytes(), initial_drop.read_bytes()) == initial_files
            assert not (scratch / "unexpected-command").exists()


if __name__ == "__main__":
    parser = ArgumentParser(description=__doc__)
    for name in ("package", "compiler", "stdlib", "web"):
        parser.add_argument(f"--{name}", required=True, type=lambda path: Path(path).resolve())
    with TemporaryDirectory(prefix="am-engine-quantization-apply-") as folder:
        verify(parser.parse_args(), Path(folder))
    print("Verified native-authority GGUF weights Apply, rollback, cold digest checks, Service default and exact original restore.")
