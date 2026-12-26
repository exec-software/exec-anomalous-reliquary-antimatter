#!/usr/bin/env python3
"""Verify manually configured GGUF weights using a disposable user-manager fixture."""

from argparse import ArgumentParser
from hashlib import sha256
import json
from pathlib import Path
import struct
from tempfile import TemporaryDirectory

from elf_package import packaged_server
from runtime_profile_capture import OWNER
from runtime_profiles_apply import add_source, apply_fixture, profiles, receipt_state
from runtime_profiles_lifecycle import manage
from runtime_profiles_quantization_apply import confirm, read_restarts, weights_argument


def local_gguf(name="Manual fixture model", shard=None):
    def text(content):
        body = content.encode("utf-8")
        return struct.pack("<Q", len(body)) + body

    fields = {
        "general.architecture": (8, text("qwen3")),
        "general.name": (8, text(name)),
        "qwen3.context_length": (4, struct.pack("<I", 32768)),
        "general.file_type": (4, struct.pack("<I", 15)),
    }
    if shard:
        fields["split.no"] = (2, struct.pack("<H", shard[0]))
        fields["split.count"] = (2, struct.pack("<H", shard[1]))
    return b"GGUF" + struct.pack("<IQQ", 3, 1, len(fields)) + b"".join(text(key) + struct.pack("<I", kind) + value
                                                                   for key, (kind, value) in fields.items())


def fixture_weights(scratch):
    root = scratch / "captured-model"
    root.mkdir(mode=0o755)

    def write(relative, data):
        path = root / relative
        path.parent.mkdir(mode=0o755, parents=True, exist_ok=True)
        parent = path.parent
        while parent != root:
            parent.chmod(0o755)
            parent = parent.parent
        path.write_bytes(data)
        path.chmod(0o644)
        return path

    baseline = write("Fixture-Q4_K_M/fixture-Q4_K_M.gguf", local_gguf())
    first = write("Fixture-Q5_K_M/split/fixture-Q5_K_M-00001-of-00002.gguf", local_gguf(shard=(0, 2)))
    second = write("Fixture-Q5_K_M/split/fixture-Q5_K_M-00002-of-00002.gguf", local_gguf(shard=(1, 2)) + b"\x8f" * (2 * 1024 * 1024))
    third = write("Q6_K/model.gguf", local_gguf())
    write("fixture-Q3_K-00001-of-00002.gguf", local_gguf(shard=(0, 2)))
    write("fixture-Q2_K-00001-of-00002.gguf", local_gguf(shard=(0, 2)))
    write("fixture-Q2_K-00002-of-00002.gguf", local_gguf(shard=(0, 2)))
    write("fixture-Q4_0.gguf", local_gguf(shard=(0, 2)))
    write("different-Q8_0.gguf", local_gguf("Different local model"))
    write("mtp-Q8_1.gguf", local_gguf())
    insecure = write("insecure-Q5_0.gguf", local_gguf())
    insecure.chmod(0o664)
    outside = scratch / "external-Q8_0.gguf"
    outside.write_bytes(local_gguf())
    outside.chmod(0o644)
    (root / "linked-Q8_0.gguf").symlink_to(outside)
    (root / "borrowed-Q8_0.gguf").hardlink_to(outside)
    (root / "linked-weights").symlink_to(scratch, target_is_directory=True)
    write("deeper/inside/excluded/fixture-Q8_0.gguf", local_gguf())
    return root, baseline, first, second, third


def capture_choices(state):
    choices = {row["quant"]: Path(row["path"]) for row in state["quantizations"]}
    keys = {row["quant"]: row["weightKey"] for row in state["quantizations"]}
    assert set(choices) == {"Q4_K_M", "Q5_K_M", "Q6_K"}, state
    assert all(key.startswith("local:") and len(key) == 70 for key in keys.values()), keys
    assert next(row for row in state["quantizations"] if row["quant"] == "Q5_K_M")["shards"] == 2
    return choices, keys


def verify(args, scratch):
    root, original, first_shard, second_shard, third = fixture_weights(scratch)
    with apply_fixture(args, scratch, weights=original, model_option="-m") as (env, bundle, port, unit, drop, override, manager, profile):
        env["HF_HUB_CACHE"] = str(scratch / "fixture-cache")
        contents = unit.read_bytes(), drop.read_bytes()
        original_argv = json.loads(manager.read_bytes())["original_argv"]
        targets = scratch / "weight-targets.json"

        def expected_target(keys):
            targets.write_text(json.dumps({keys["Q4_K_M"]: str(original), keys["Q5_K_M"]: str(first_shard), keys["Q6_K"]: str(third)}))

        with packaged_server(bundle, scratch, env, use_fixture_exchange=True) as app:
            add_source(app, port)
            capture = profiles(app, "capture", OWNER)
            paths, keys = capture_choices(capture)
            assert paths == {"Q4_K_M": original, "Q5_K_M": first_shard, "Q6_K": third}
            assert capture["actual"]["modelPath"] == str(original)
            straight, alternate = [row["id"] for row in capture["profiles"]]
            expected_target(keys)
            patch = {"weightKey": keys["Q5_K_M"]}
            edited = manage(app, alternate, "update", capture["profileRevision"], patch)
            plan = profiles(app, "preview-apply", alternate, OWNER)
            assert plan["expected"]["modelPath"] == str(first_shard) and not override.exists()
            assert not (profile / "engine-profile-local-weights").exists()

            # A same-content namespace replacement invalidates the preview generation.
            replacement = second_shard.with_suffix(".replacement")
            original_bytes = second_shard.read_bytes()
            replacement.write_bytes(original_bytes)
            replacement.chmod(0o644)
            replacement.replace(second_shard)
            confirm(app, alternate, plan, status=422)
            assert not override.exists() and not read_restarts(scratch)

            refreshed = profiles(app, "state", OWNER)
            _, fresh_keys = capture_choices(refreshed)
            assert fresh_keys["Q5_K_M"] != keys["Q5_K_M"]
            assert fresh_keys["Q4_K_M"] == keys["Q4_K_M"] and fresh_keys["Q6_K"] == keys["Q6_K"]
            keys = fresh_keys
            expected_target(keys)
            manage(app, alternate, "update", edited["profileRevision"], {"weightKey": keys["Q5_K_M"]})
            selected = confirm(app, alternate)
            assert selected["actual"]["modelPath"] == str(first_shard) and weights_argument(manager) == first_shard
            assert not (profile / "model-downloads").joinpath("weights.json").exists()
            store = profile / "engine-profile-local-weights"
            evidence = store / (keys["Q5_K_M"].removeprefix("local:") + ".json")
            manifest = json.loads(evidence.read_text())
            assert manifest["root"] == str(root)
            entries = manifest["files"]
            assert [item["path"] for item in entries] == [str(path.relative_to(root)) for path in (first_shard, second_shard)]
            assert [item["sha256"] for item in entries] == [sha256(path.read_bytes()).hexdigest() for path in (first_shard, second_shard)]
            assert evidence.stat().st_mode & 0o777 == 0o600 and store.stat().st_mode & 0o777 == 0o700
            assert receipt_state(profile)["weightOriginal"] == keys["Q4_K_M"]
            assert receipt_state(profile)["weightAfter"] == keys["Q5_K_M"]

            copy = manage(app, alternate, "copy", selected["profileRevision"])
            rotation = copy["profiles"][-1]["id"]
            manage(app, rotation, "update", copy["profileRevision"], {"weightKey": keys["Q6_K"], "contextTokens": 24576, "parallel": 3})
            broken = scratch / "wrong-allocation-3"
            broken.touch()
            try:
                confirm(app, rotation, status=422)
            finally:
                broken.unlink()
            assert weights_argument(manager) == first_shard and receipt_state(profile)["profileId"] == alternate
            assert [row["argv"] for row in read_restarts(scratch)][0] == read_restarts(scratch)[-1]["argv"]
            selected = confirm(app, rotation)
            assert selected["actual"]["modelPath"] == str(third) and weights_argument(manager) == third
            intent = receipt_state(profile)
            assert intent["weightOriginal"] == keys["Q4_K_M"] and intent["weightBefore"] == keys["Q5_K_M"]
            assert len(read_restarts(scratch)) == 4

        with packaged_server(bundle, scratch, env, use_fixture_exchange=True) as app:
            selected = profiles(app, "state", OWNER)
            assert selected["activeProfileId"] == rotation and selected["actual"]["modelPath"] == str(third)
            assert capture_choices(selected)[0] == paths
            copy = manage(app, rotation, "copy", selected["profileRevision"])
            service = copy["profiles"][-1]["id"]
            manage(app, service, "update", copy["profileRevision"], {"weightKey": ""})
            plan = profiles(app, "preview-apply", service, OWNER)
            assert plan["current"]["modelPath"] == str(third) and plan["expected"]["modelPath"] == str(original)
            confirm(app, service, plan)
            assert weights_argument(manager) == original
            confirm(app, straight)
            assert weights_argument(manager) == original and not override.exists()
            assert receipt_state(profile)["phase"] == "restored" and read_restarts(scratch)[-1]["argv"] == original_argv
            assert (unit.read_bytes(), drop.read_bytes()) == contents


if __name__ == "__main__":
    parser = ArgumentParser(description=__doc__)
    for name in ("package", "compiler", "stdlib", "web"):
        parser.add_argument(f"--{name}", required=True, type=lambda path: Path(path).resolve())
    with TemporaryDirectory(prefix="am-manual-engine-weight-") as scratch:
        verify(parser.parse_args(), Path(scratch))
    print("Verified manual GGUF sibling discovery, rooted shard evidence, stale refusal, live selection, rollback, cold readback and Service default.")
