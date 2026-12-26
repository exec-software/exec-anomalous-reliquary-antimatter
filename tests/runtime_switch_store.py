#!/usr/bin/env python3
"""Check Engine Profiles drop-in preparation and recovery in isolated roots."""

from argparse import ArgumentParser
from hashlib import sha256
import json
from pathlib import Path
import select
import stat
import subprocess
import tempfile

from runtime_profile_capture import ROOT, UNIT, fake_engine

OVERRIDE = "zz-antimatter-runtime-profile.conf"


def check_fixture(interpreter, artifact, scratch, child, port, argv):
    fixture_number = 0

    def setup(existing_drop_ins=True):
        nonlocal fixture_number
        fixture_number += 1
        directory = scratch / f"switch-{fixture_number}"
        profile, units = directory / "profile", directory / "units"
        profile.mkdir(mode=0o700, parents=True)
        units.mkdir(mode=0o755)
        fragment = units / UNIT
        fragment.write_text("[Service]\nExecStart=" + " ".join(argv) + "\n")
        fragment.chmod(0o644)
        drop_directory = units / (UNIT + ".d")
        original = drop_directory / "10-fixture.conf"
        if existing_drop_ins:
            drop_directory.mkdir(mode=0o755)
            original.write_text("[Service]\nTimeoutStopSec=10\n")
            original.chmod(0o644)
        return profile, units, fragment, original, drop_directory / OVERRIDE

    def run(action, fixture, *, status=0, pid=child.pid):
        profile, units, _, original, _ = fixture
        command = [interpreter, "--no-ai", str(artifact), "--", action, str(profile), str(units),
                   argv[0], " ".join(argv), str(pid), str(port), str(original) if original.exists() else ""]
        result = subprocess.run(command, capture_output=True, text=True, timeout=10)
        assert result.returncode == status and not result.stderr, (action, result)
        return result.stdout

    def journal(fixture):
        record, = (fixture[0] / "engine-profile-switches").glob("*.json")
        assert stat.S_IMODE(record.stat().st_mode) == 0o600
        assert stat.S_IMODE(record.parent.stat().st_mode) == 0o700
        return record

    def prepare(fixture):
        assert run("capture", fixture).strip() == "captured"
        before = fixture[2].read_bytes()
        expected = run("prepare", fixture).removesuffix("\n").encode()
        receipt = json.loads(journal(fixture).read_bytes())
        assert receipt["phase"] == "prepared"
        assert receipt["overrideRevision"] == "" and not fixture[4].exists()
        assert receipt["overrideSha"] == sha256(expected).hexdigest(), (receipt, expected)
        assert receipt["processId"] == child.pid and len(receipt["processGeneration"]) > 0, receipt
        assert b'\"--ctx-size\" \"65536\" \"--parallel\" \"2\"' in expected, expected
        assert b"ExecStart=:" in expected and b"# Transaction: " + receipt["id"].encode() in expected
        escaped = argv[4].replace("\\", "\\\\").replace('"', '\\"').replace("%", "%%").encode()
        assert escaped in expected and argv[4].encode() not in journal(fixture).read_bytes(), (escaped, expected)
        assert fixture[2].read_bytes() == before and run("observe", fixture).strip() == "prepared"
        return expected

    fixture = setup()
    expected = prepare(fixture)
    untouched_journal = journal(fixture).read_bytes()
    run("prepare", fixture, status=1)
    assert journal(fixture).read_bytes() == untouched_journal
    original = fixture[3].read_bytes()
    assert run("publish", fixture).strip() == "published"
    assert fixture[4].read_bytes() == expected and stat.S_IMODE(fixture[4].stat().st_mode) == 0o600
    receipt = json.loads(journal(fixture).read_bytes())
    assert len(receipt["overrideRevision"]) == 64 and receipt["phase"] == "published"
    assert run("observe", fixture).strip() == "published"
    assert run("restore", fixture).strip() == "drop-in-absent"
    assert not fixture[4].exists() and fixture[3].read_bytes() == original and child.poll() is None
    assert run("observe", fixture).strip() == "drop-in-absent"
    assert len(json.loads(journal(fixture).read_bytes())["confirmedAbsence"]) == 64
    next_version = run("prepare", fixture).removesuffix("\n").encode()
    assert next_version != expected and not fixture[4].exists()
    assert run("cancel", fixture).strip() == "cancelled"
    assert run("observe", fixture).strip() == "cancelled"

    missing = setup(existing_drop_ins=False)
    expected = prepare(missing)
    assert not missing[4].parent.exists()
    assert run("publish", missing).strip() == "published"
    assert missing[4].read_bytes() == expected and stat.S_IMODE(missing[4].parent.stat().st_mode) == 0o700
    assert run("restore", missing).strip() == "drop-in-absent" and not missing[4].exists()

    interrupted = setup()
    expected = prepare(interrupted)
    interrupted[4].write_bytes(expected)
    interrupted[4].chmod(0o600)
    assert run("observe", interrupted).strip() == "publication-unconfirmed"
    run("restore", interrupted, status=1)
    run("cancel", interrupted, status=1)
    assert interrupted[4].read_bytes() == expected and json.loads(journal(interrupted).read_bytes())["phase"] == "prepared"

    replaced = setup()
    expected = prepare(replaced)
    assert run("publish", replaced).strip() == "published"
    original = replaced[4].with_name("held-receipt-file")
    replaced[4].rename(original)
    replaced[4].write_bytes(expected)
    replaced[4].chmod(0o600)
    assert run("observe", replaced).strip() == "path-changed"
    run("restore", replaced, status=1)
    assert replaced[4].read_bytes() == original.read_bytes() == expected

    interrupted_rollback = setup()
    prepare(interrupted_rollback)
    assert run("publish", interrupted_rollback).strip() == "published"
    record = journal(interrupted_rollback)
    record.write_bytes(record.read_bytes().replace(b'"phase":"published"', b'"phase":"rollback-pending"'))
    assert run("observe", interrupted_rollback).strip() == "rollback-pending"
    interrupted_rollback[4].unlink()
    assert run("observe", interrupted_rollback).strip() == "absence-unconfirmed"
    run("restore", interrupted_rollback, status=1)
    assert json.loads(record.read_bytes())["phase"] == "rollback-pending"

    stale = setup()
    prepare(stale)
    saved, = (stale[0] / "engine-profile-captures").glob("*.json")
    original = saved.read_bytes()
    saved.write_bytes(original + b"\n")
    run("publish", stale, status=1)
    assert not stale[4].exists()
    saved.write_bytes(original)
    stale[3].write_bytes(b"[Service]\nTimeoutStopSec=30\n")
    run("publish", stale, status=1)
    assert not stale[4].exists()
    stale[3].write_bytes(b"[Service]\nTimeoutStopSec=10\n")

    child.terminate()
    child.wait(timeout=4)
    with subprocess.Popen(argv, cwd=scratch, stdout=subprocess.PIPE, text=True) as replacement:
        try:
            assert select.select([replacement.stdout], [], [], 4)[0] and replacement.stdout.readline().strip() == "ready"
            run("publish", stale, status=1, pid=replacement.pid)
            assert not stale[4].exists() and run("observe", stale).strip() == "prepared"
            assert replacement.poll() is None
        finally:
            replacement.terminate()


def main():
    parser = ArgumentParser(description=__doc__)
    for arg in ("compiler", "interpreter", "stdlib", "web"):
        parser.add_argument(f"--{arg}", required=True, type=lambda value: Path(value).resolve())
    args = parser.parse_args()
    with tempfile.TemporaryDirectory(prefix="antimatter-runtime-switch-") as folder:
        scratch = Path(folder)
        executable = scratch / "llama-server"
        weights = scratch / ('weights%$' + chr(92) + '".gguf')
        weights.write_bytes(b"GGUF synthetic placeholder")
        subprocess.run(["cc", "-Wall", "-Wextra", "-Werror", "-o", executable, ROOT / "tests/fixtures/runtime_profile_llama.c"],
                       check=True, timeout=8)
        for label, flags in (("textual", []), ("binary", ["--emit-binary-nil"])):
            artifact = scratch / f"{label}.nil"
            subprocess.run([args.compiler, "--quiet", "--no-bundle", *flags, "-I", args.stdlib, "-I", args.web / "src",
                            "-I", ROOT / "backend", "-o", artifact, ROOT / "tests/runtime_switch_store.matrix"], check=True, timeout=60)
            trial = scratch / label
            trial.mkdir()
            with fake_engine(trial, executable, weights) as (child, port, argv):
                check_fixture(args.interpreter, artifact, trial, child, port, argv)
    print("Verified durable Engine Profiles prepare, versioned publication, interrupted recovery, and exact drop-in rollback in text and binary NIL.")


if __name__ == "__main__":
    main()
