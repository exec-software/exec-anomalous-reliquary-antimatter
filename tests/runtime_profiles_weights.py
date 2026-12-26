#!/usr/bin/env python3
"""Verify Engine Profiles' installed GGUF inventory and retained shard witnesses."""

from argparse import ArgumentParser
from hashlib import sha256
import json
from pathlib import Path
import subprocess
from tempfile import TemporaryDirectory
import time
from uuid import uuid4

from catalog_downloads import gguf_fixture
from elf_package import bridge, packaged_server
from runtime_profile_capture import OWNER, ROOT
from runtime_profiles_apply import add_source, apply_fixture, profiles


REPO = "fixture/model"
REVISION = "a" * 40
FIRST = "Q5_K_M/fixture-Q5_K_M-00001-of-00002.gguf"
SECOND = "Q5_K_M/fixture-Q5_K_M-00002-of-00002.gguf"


def install_fixture(scratch, *, third_quant=False):
    catalog = scratch / "catalog"
    catalog.mkdir(mode=0o700)
    baseline = "fixture-Q4_K_M.gguf"
    header = gguf_fixture()
    baseline_id, complete_id = (str(uuid4()) for _ in range(2))
    rows = []

    def add(quant, files, *, identity=None, repo=REPO, revision=REVISION, role="model",
            first_bytes=header, symlink_last=False):
        identity = identity or str(uuid4())
        directory = catalog / identity
        directory.mkdir(mode=0o700)
        entries = []
        for index, name in enumerate(files):
            path = directory / name
            path.parent.mkdir(mode=0o700, parents=True, exist_ok=True)
            payload = first_bytes if index == 0 else header + b"\x01" * (10 * 1024 * 1024)
            if symlink_last and index == len(files) - 1:
                path.symlink_to(catalog / baseline_id / baseline)
            else:
                path.write_bytes(payload)
                path.chmod(0o600)
            entries.append({"path": name, "size": len(payload), "sha256": sha256(payload).hexdigest(), "done": True})
        root = catalog.stat()
        key = files[0]
        marker = {"version": 2, "repoId": repo, "revision": revision, "variantKey": key, "state": "ready",
                  "createdAt": 1, "rootPath": str(catalog), "rootIdentity": f"{root.st_dev}:{root.st_ino}",
                  "variant": {"key": key, "label": quant, "quant": quant, "role": role, "complete": True,
                              "shards": len(files), "files": entries},
                  "doneFiles": len(files), "cacheConsideredFiles": len(files), "currentBytes": 0}
        rows.append((identity, marker))
        return identity

    add("Q4_K_M", [baseline], identity=baseline_id)
    add("Q5_K_M", [FIRST, SECOND], identity=complete_id)
    if third_quant:
        add("Q6_0", ["fixture-Q6_0.gguf"])
    add("Q6_K", ["fixture-Q6_K-00001-of-00003.gguf", "fixture-Q6_K-00003-of-00003.gguf"])
    add("Q3_K", ["fixture-Q3_K-00002-of-00002.gguf", "fixture-Q3_K-00001-of-00002.gguf"])
    add("Q3_0", ["fixture-Q3_0.gguf"], revision="b" * 40)
    add("Q4_0", ["fixture-Q4_0.gguf"], repo="fixture/unrelated")
    add("Q2_K", ["fixture-Q2_K.gguf"], first_bytes=header.replace(b"Verified local fixture", b"Different local model "))
    add("Q8_0", ["mmproj-Q8_0.gguf"], role="projector")
    add("Q8_1", ["mtp-fixture-Q8_1.gguf"])
    add("Q5_0", ["fixture-Q5_0-00001-of-00002.gguf", "fixture-Q5_0-00002-of-00002.gguf"], symlink_last=True)
    return catalog / baseline_id / baseline, catalog / complete_id, rows


def write_journal(profile, rows):
    journal = profile / "model-downloads"
    journal.mkdir(mode=0o700)
    for identity, row in rows:
        path = journal / (identity + ".json")
        path.write_text(json.dumps(row))
        path.chmod(0o600)
    return journal


def wait_for_metadata(app, variant_id):
    deadline = time.monotonic() + 15
    while time.monotonic() < deadline:
        rows = bridge(app, "hub:downloads")
        if next((row for row in rows if row["id"] == variant_id and row["architecture"] == "qwen3"), None):
            return
        time.sleep(0.05)
    raise AssertionError(f"Synthetic shipped catalog did not finish GGUF inspection: {rows}")


def verify_witness(args, scratch, journal, directory):
    second = directory / SECOND
    original = second.read_bytes()
    for label, flags in (("textual", []), ("binary", ["--emit-binary-nil"])):
        artifact = scratch / f"witness-{label}.nil"
        subprocess.run([args.compiler, "--quiet", "--no-bundle", *flags, "-I", args.stdlib, "-I", args.web / "src",
                        "-I", ROOT / "backend", "-o", artifact, ROOT / "tests/runtime_profile_weight_witness.matrix"],
                       check=True, timeout=90)
        command = [args.package / "bin/nilinterpreter", "--no-ai", artifact, "--", journal, directory.name]
        subprocess.run(command + ["exact"], check=True, timeout=15)
        second.with_suffix(".gguf.moved").rename(second)
        second.write_bytes(b"\x00" + original[1:])
        try:
            subprocess.run(command + ["wrong-digest"], check=True, timeout=15)
        finally:
            second.write_bytes(original)


def verify(args, scratch):
    baseline, variant, rows = install_fixture(scratch)
    with apply_fixture(args, scratch, weights=baseline) as (environment, bundle, port, _, _, override, manager, profile):
        environment["HF_HUB_CACHE"] = str(scratch / "private-fixture-cache")
        journal = write_journal(profile, rows)
        verify_witness(args, scratch, journal, variant)
        owner = json.loads(manager.read_bytes())
        path = variant / FIRST
        second = variant / SECOND
        expected = [{"quant": "Q4_K_M", "path": str(baseline), "bytes": baseline.stat().st_size, "shards": 1},
                    {"quant": "Q5_K_M", "path": str(path), "bytes": path.stat().st_size + second.stat().st_size, "shards": 2}]
        def without_keys(variants):
            return [{key: value for key, value in variant.items() if key != "weightKey"} for variant in variants]

        with packaged_server(bundle, scratch, environment, use_fixture_exchange=True) as app:
            add_source(app, port)
            wait_for_metadata(app, variant.name)
            profiles(app, "state", "x" * 48, status=403)
            captured = profiles(app, "capture", OWNER)
            installed = captured["quantizations"]
            assert all(len(row["weightKey"]) == 101 for row in installed), installed
            assert without_keys(installed) == expected and captured["actual"]["modelPath"] == str(baseline), captured
            alternate = captured["profiles"][1]["id"]
            requested = {"contextTokens": 24576, "parallel": 3, "modelPath": str(path)}
            profiles(app, "update-allocation", alternate, requested, captured["allocationRevision"], OWNER, status=422)
            assert without_keys(profiles(app, "state", OWNER)["quantizations"]) == expected
            moved = second.with_suffix(".gguf.moved")
            second.rename(moved)
            second.symlink_to(moved)
            hidden = profiles(app, "state", OWNER)
            assert hidden["quantizations"] == [] and "modelPath" not in hidden["actual"], hidden
            second.unlink()
            moved.rename(second)
            assert without_keys(profiles(app, "state", OWNER)["quantizations"]) == expected
        with packaged_server(bundle, scratch, environment, use_fixture_exchange=True) as app:
            wait_for_metadata(app, variant.name)
            assert without_keys(profiles(app, "state", OWNER)["quantizations"]) == expected
        assert not override.exists() and not (scratch / "restarts").exists()
        assert json.loads(manager.read_bytes()) == owner


if __name__ == "__main__":
    parser = ArgumentParser(description=__doc__)
    for name in ("package", "compiler", "stdlib", "web"):
        parser.add_argument(f"--{name}", required=True, type=lambda path: Path(path).resolve())
    with TemporaryDirectory(prefix="am-engine-weights-") as folder:
        verify(parser.parse_args(), Path(folder))
    print("Verified installed Engine Profiles quantizations, complete shard witnesses and stale path refusal on relocated ELF.")
