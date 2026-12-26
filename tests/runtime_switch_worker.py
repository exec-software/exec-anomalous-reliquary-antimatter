#!/usr/bin/env python3
"""Exercise the Engine Profiles worker against an isolated fake user manager."""

from argparse import ArgumentParser
import json
import os
from pathlib import Path
import select
import shlex
import signal
import subprocess
import tempfile
import time

from runtime_profile_capture import ROOT, UNIT, fake_engine
from runtime_switch_store import OVERRIDE

FIXTURE_MANAGER = """#!/usr/bin/python3
from pathlib import Path
import sys
from runtime_switch_worker import fixture_manager
sys.exit(fixture_manager(Path(__file__).resolve().parent, sys.argv[1:]))
"""


def stop_owned(pid, argv):
    """Only signal the live fixture process whose argv and born PID we recorded."""
    try:
        descriptor = os.pidfd_open(pid)
    except ProcessLookupError:
        return
    try:
        command = Path(f"/proc/{pid}/cmdline").read_bytes()
        if command != b"\0".join(os.fsencode(word) for word in argv) + b"\0":
            return
        signal.pidfd_send_signal(descriptor, signal.SIGTERM)
        ended = select.poll()
        ended.register(descriptor, select.POLLIN)
        assert ended.poll(3000), "The owned synthetic process did not exit"
    except (FileNotFoundError, ProcessLookupError):
        return
    finally:
        os.close(descriptor)


def receipt_state(profile):
    receipt, = (profile / "engine-profile-switches").glob("*.json")
    return json.loads(receipt.read_bytes())


def fixture_manager(scratch, args):
    assert args and args[0] == "--user", args
    current = scratch / "manager.json"
    state = json.loads(current.read_bytes())
    fragment, override, profile = [Path(state[key]) for key in ("fragment", "override", "profile")]
    base_drop = override.parent / "10-fixture.conf"
    stage = args[1:]
    if stage == ["list-units", "--type=service", "--state=running", "--no-legend", "--no-pager", "--plain"]:
        print(f"{UNIT} loaded active running Synthetic llama-server")
        return 0

    if len(stage) == 3 and stage[0] == "show":
        unit, properties = stage[1:] if stage[1] == UNIT else stage[1:][::-1]
        assert unit == UNIT and properties.startswith("--property="), args
        listed = [str(base_drop)] + ([str(override)] if state["loaded_override"] else [])
        argv = state["configured_argv"]
        reload = "yes" if override.exists() != state["loaded_override"] else "no"
        print(f"Id={UNIT}\nLoadState=loaded\nActiveState=active\nSubState=running\nMainPID={state['pid']}")
        print(f"FragmentPath={fragment}\nDropInPaths={' '.join(listed)}\nNeedDaemonReload={reload}")
        print(f"ExecStart={{ path={argv[0]} ; argv[]={' '.join(argv)} ; ignore_errors=no ; }}")
        return 0

    if stage == ["daemon-reload"]:
        paused = scratch / "pause-reload"
        if paused.exists():
            (scratch / "reload-waiting").touch()
            deadline = time.monotonic() + 3
            while paused.exists() and time.monotonic() < deadline:
                time.sleep(0.02)
            assert not paused.exists()
        loaded = override.exists()
        if loaded:
            receipt = receipt_state(profile)
            assert receipt["phase"] in {"published", "restart-pending"}
            if receipt["phase"] == "restart-pending":
                assert state["loaded_override"] and state["configured_argv"]
            if (scratch / "reload-fails").exists():
                return 1
            body = override.read_text()
            start = body.splitlines()[-1]
            assert start.startswith("ExecStart=:") and start.count("ExecStart=:") == 1
            configured = [value.replace("%%", "%") for value in shlex.split(start.removeprefix("ExecStart=:"))]
            assert len(configured) == len(state["original_argv"])
            slots = receipt.get("parallel", 2)
            total = receipt.get("contextTokens", 32768) * slots
            original = state["original_argv"].copy()
            key = receipt.get("weightAfter")
            if key:
                targets = json.loads((scratch / "weight-targets.json").read_text())
                position = next(i for i, item in enumerate(original) if item in ("-m", "--model")) + 1
                original[position] = targets[key]
            assert configured[:-3] == original[:-3] and configured[-2] == "--parallel"
            assert configured[-3] == str(total) and configured[-1] == str(slots)
            state["configured_argv"] = configured
            if (scratch / "busy-after-reload").exists():
                (scratch / "busy").touch()
        else:
            assert receipt_state(profile)["phase"] == "drop-in-absent"
            state["configured_argv"] = state["original_argv"]
        state["loaded_override"] = loaded
    elif stage == ["--no-block", "restart", UNIT]:
        expected = "restart-pending" if state["loaded_override"] else "drop-in-absent"
        assert receipt_state(profile)["phase"] == expected
        assert state["loaded_override"] == override.exists()
        stop_owned(state["pid"], state["live_argv"])
        process = subprocess.Popen(state["configured_argv"], cwd=scratch, stdin=subprocess.DEVNULL,
                                   stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL, start_new_session=True)
        state["pid"] = process.pid
        state["live_argv"] = state["configured_argv"]
        with (scratch / "restarts").open("a") as log:
            log.write(json.dumps({"pid": process.pid, "receipt": expected, "argv": state["live_argv"]}) + "\n")
        pause = scratch / "pause-restart"
        if pause.exists():
            (scratch / "restart-waiting").touch()
            cutoff = time.monotonic() + 3
            while pause.exists() and time.monotonic() < cutoff:
                time.sleep(0.02)
            assert not pause.exists()
    else:
        (scratch / "unexpected-command").write_text(repr(args))
        return 2
    current.write_text(json.dumps(state))
    return 0


def verify(interpreter, rendered, executable, scratch, scenario):
    root = scratch / scenario
    root.mkdir(mode=0o700)
    profile, units = root / "profile", root / "units"
    profile.mkdir(mode=0o700)
    units.mkdir(mode=0o755)
    fragment = units / UNIT
    drop = units / (UNIT + ".d") / "10-fixture.conf"
    drop.parent.mkdir(mode=0o755)
    drop.write_text("[Service]\nTimeoutStopSec=10\n")
    drop.chmod(0o644)
    override = drop.parent / OVERRIDE
    weights = root / "weights.gguf"
    weights.write_bytes(b"GGUF synthetic placeholder")
    manager = root / "systemctl"
    manager.write_text(FIXTURE_MANAGER)
    manager.chmod(0o700)
    config = root / "manager.json"
    environment = {
        "PATH": "/usr/bin:/bin", "LANG": "C.UTF-8", "PYTHONPATH": str(Path(__file__).resolve().parent),
        "PYTHONDONTWRITEBYTECODE": "1", "HOME": str(root),
    }

    if scenario == "rollback":
        (root / "wrong-allocation").touch()
    if scenario == "busy-before-restart":
        (root / "busy-after-reload").touch()
    if scenario == "reload-failure":
        (root / "reload-fails").touch()
    if scenario == "busy-replacement":
        (root / "wrong-allocation").touch()
        (root / "busy-replacement").touch()

    with fake_engine(root, executable, weights) as (engine, endpoint, argv):
        fragment_bytes = ("[Service]\nExecStart=" + " ".join(argv) + "\n").encode()
        fragment.write_bytes(fragment_bytes)
        fragment.chmod(0o644)
        config.write_text(json.dumps({
            "pid": engine.pid, "original_argv": argv, "configured_argv": argv, "live_argv": argv,
            "fragment": str(fragment), "profile": str(profile), "override": str(override), "loaded_override": False,
        }))
        capture_command = [interpreter, "--no-ai", rendered, "--", "capture", profile, units,
                           executable, " ".join(argv), str(engine.pid), str(endpoint), drop, manager]
        try:
            seeded = subprocess.run(capture_command, env=environment, capture_output=True, text=True, timeout=12)
            assert seeded.returncode == 0 and seeded.stdout.strip() == "captured", seeded
            expected_code = 1 if scenario in ("busy-replacement", "revoke", "reconcile", "reconcile-v2") else 0
            capture_command[4] = {"revoke": "worker-revoked", "reconcile": "worker-disconnect", "reconcile-v2": "worker-disconnect"}.get(scenario, "worker")
            result = subprocess.run(capture_command, env=environment, capture_output=True, text=True, timeout=26)
            assert result.returncode == expected_code and not result.stderr, (scenario, result)
            manager_state = json.loads(config.read_text())
            restart_log = root / "restarts"
            restarts = [json.loads(line) for line in restart_log.read_text().splitlines()] if restart_log.exists() else []
            row = receipt_state(profile)
            assert fragment.read_bytes() == fragment_bytes and drop.read_text() == "[Service]\nTimeoutStopSec=10\n"
            assert not (root / "unexpected-command").exists()
            assert row["processId"] == engine.pid and row["unit"] == UNIT
            if scenario == "apply":
                assert result.stdout.strip() == "applied" and row["phase"] == "applied", result
                assert len(restarts) == 1 and restarts[0]["receipt"] == "restart-pending"
                assert manager_state["pid"] != engine.pid and manager_state["loaded_override"]
                assert manager_state["live_argv"][-1] == "2" and override.is_file()
            elif scenario == "rollback":
                assert result.stdout.strip() == "rolled-back" and row["phase"] == "restored", result
                assert [restart["receipt"] for restart in restarts] == ["restart-pending", "drop-in-absent"]
                assert len({engine.pid, *[restart["pid"] for restart in restarts]}) == 3
                assert manager_state["live_argv"] == argv and not manager_state["loaded_override"] and not override.exists()
            elif scenario == "busy-replacement":
                assert "durable receipt" in result.stdout and row["phase"] == "restart-pending", result
                assert len(restarts) == 1 and override.is_file() and manager_state["live_argv"][-1] == "2"
            elif scenario == "revoke":
                assert "durable receipt" in result.stdout and row["phase"] == "published", result
                assert not restarts and override.exists() and manager_state["pid"] == engine.pid
            elif scenario in ("reconcile", "reconcile-v2"):
                assert "durable receipt" in result.stdout and row["phase"] == "restart-pending", result
                assert len(restarts) == 1 and manager_state["pid"] != engine.pid and override.is_file()
            else:
                assert result.stdout.strip() == "rolled-back" and row["phase"] == "restored", result
                assert not restarts and not override.exists() and manager_state["pid"] == engine.pid
            assert Path(f"/proc/{manager_state['pid']}/exe").resolve() == executable
            if manager_state["pid"] != engine.pid:
                assert engine.poll() is not None
            if scenario in ("reconcile", "reconcile-v2", "rollback", "busy-replacement"):
                capture_command[4] = "worker-recover"
                commands = restart_log.read_bytes()
                (root / "busy-replacement").unlink(missing_ok=True)
                if scenario in ("reconcile", "reconcile-v2"):
                    # Older receipts predate multiple named profiles. V1 also inferred the default allocation.
                    legacy = receipt_state(profile)
                    legacy["version"] = 1 if scenario == "reconcile" else 2
                    del legacy["profileName"], legacy["profileCreatedAt"]
                    if legacy["version"] == 1:
                        for field in ("allocationRevision", "contextTokens", "parallel", "allocationUpdatedAt"):
                            del legacy[field]
                    receipt, = (profile / "engine-profile-switches").glob("*.json")
                    receipt.write_text(json.dumps(legacy, separators=(",", ":"), ensure_ascii=False))
                readback = subprocess.run(capture_command, env=environment, capture_output=True, text=True, timeout=18)
                assert not readback.stderr and restart_log.read_bytes() == commands, (scenario, readback)
                if scenario == "busy-replacement":
                    assert readback.returncode == 1 and override.is_file() and receipt_state(profile)["phase"] == "restart-pending", readback
                elif scenario in ("reconcile", "reconcile-v2"):
                    assert readback.returncode == 0 and readback.stdout.strip() == "applied" and receipt_state(profile)["phase"] == "applied", readback
                else:
                    assert readback.returncode == 0 and readback.stdout.strip() == "rolled-back" and receipt_state(profile)["phase"] == "restored", readback
            if scenario == "apply":
                restore = [interpreter, "--no-ai", rendered, "--", "worker-restore", profile, units, executable,
                           " ".join(manager_state["live_argv"]), str(manager_state["pid"]), str(endpoint), f"{drop} {override}", manager]
                completed = subprocess.run(restore, env=environment, capture_output=True, text=True, timeout=26)
                assert (completed.returncode, completed.stdout.strip(), completed.stderr) == (0, "rolled-back", ""), completed
                prior = manager_state
                after = json.loads(config.read_text())
                tracked = [json.loads(line) for line in restart_log.read_text().splitlines()]
                assert [restart["receipt"] for restart in tracked] == ["restart-pending", "drop-in-absent"]
                assert after["pid"] != prior["pid"] and after["live_argv"] == argv and not override.exists()
                assert receipt_state(profile)["phase"] == "restored"
        finally:
            if config.is_file():
                current = json.loads(config.read_bytes())
                stop_owned(current["pid"], current["live_argv"])


def main():
    parser = ArgumentParser(description=__doc__)
    for name in ("compiler", "interpreter", "stdlib", "web"):
        parser.add_argument(f"--{name}", required=True, type=lambda path: Path(path).resolve())
    args = parser.parse_args()
    with tempfile.TemporaryDirectory(prefix="antimatter-engine-switch-worker-") as folder:
        scratch = Path(folder)
        executable = scratch / "llama-server"
        subprocess.run(["cc", "-Wall", "-Wextra", "-Werror", "-o", executable, ROOT / "tests/fixtures/runtime_profile_llama.c"],
                       check=True, timeout=8)
        for label, flags in (("textual", []), ("binary", ["--emit-binary-nil"])):
            rendered = scratch / (label + ".nil")
            subprocess.run([args.compiler, "--quiet", "--no-bundle", *flags, "-I", args.stdlib, "-I", args.web / "src",
                            "-I", ROOT / "backend", "-o", rendered, ROOT / "tests/runtime_switch_store.matrix"],
                           check=True, timeout=60)
            trial = scratch / label
            trial.mkdir()
            for scenario in ("apply", "rollback", "busy-before-restart", "reload-failure", "busy-replacement", "revoke", "reconcile", "reconcile-v2"):
                verify(args.interpreter, rendered, executable, trial, scenario)
    print("Verified exact worker restart, live readiness, idle rollback and partial recovery with synthetic user services in text and binary NIL.")


if __name__ == "__main__":
    main()
