#!/usr/bin/env python3
"""Exercise read-only Engine Profiles against an isolated direct llama-server fixture."""

from argparse import ArgumentParser
from concurrent.futures import ThreadPoolExecutor
from contextlib import contextmanager
from pathlib import Path
import json
import os
import re
import select
import shutil
import stat
import subprocess
import sys
from tempfile import TemporaryDirectory
import time

from elf_package import HOST, bridge, check_members, packaged_server, private_env, unused_port

ROOT = Path(__file__).resolve().parents[1]
OWNER = "e" * 48
SOURCE = "synthetic-llama"
MODEL = "profile-fixture"
CHANNEL = "model-runtime-profiles:"
UNIT = "synthetic-llama.service"
HEALTH_PATHS = ["/health", "/props", "/v1/models", "/slots"]
READ_UNIT = r"""#!/bin/sh
root='@ROOT@'
drop_in='@DROP_IN@'
case "$1:$2" in
    --user:list-units)
        [ "$#" -eq 7 ] || exit 10
        printf '%s\n' 'synthetic-llama.service loaded active running Synthetic llama-server'
        ;;
    --user:show)
        [ "$#" -eq 4 ] || exit 11
        if [ -f "$root/paused" ]; then
            : > "$root/show-pending"
            while [ -f "$root/paused" ]; do /usr/bin/sleep 0.05; done
        fi
        if [ -f "$root/paused-recheck" ] && [ "$3" = synthetic-llama.service ]; then
            : > "$root/recheck-pending"
            while [ -f "$root/paused-recheck" ]; do /usr/bin/sleep 0.05; done
        fi
        if [ -f "$root/change-on-recheck" ] && [ "$3" = synthetic-llama.service ]; then
            printf '%s\n' '# different bytes' >> "$drop_in"
        fi
        /usr/bin/cat "$root/unit-status"
        ;;
    *)
        printf '%s\n' "$1:$2" >> "$root/forbidden"
        exit 12
        ;;
esac
"""


@contextmanager
def fake_engine(scratch, executable, weights, *, model_option="--model", context=65536, parallel=1):
    port = unused_port()
    argv = [str(executable), "--port", str(port), model_option, str(weights),
            "--ctx-size", str(context * parallel), "--parallel", str(parallel)]
    with subprocess.Popen(argv, cwd=scratch, stdout=subprocess.PIPE, text=True) as server:
        try:
            assert select.select([server.stdout], [], [], 4)[0] and server.stdout.readline().strip() == "ready"
            yield server, port, argv
        finally:
            server.terminate()


def fixture_bundle(args, scratch, drop_in, manager_source=None, *, root_overrides=None, interpreter=None):
    bundle = scratch / "relocated fixture"
    shutil.copytree(args.package, bundle, symlinks=True)
    check_members(bundle)
    if interpreter is not None:
        shutil.copy2(interpreter, bundle / "bin/nilinterpreter")
    fake = scratch / "systemctl"
    fake.write_text(manager_source or READ_UNIT.replace("@ROOT@", str(scratch)).replace("@DROP_IN@", str(drop_in)))
    fake.chmod(0o700)
    backend = ROOT / "backend"
    main = (backend / "main.matrix").read_text()
    marker = '"/usr/bin/systemctl"'
    assert main.count(marker) == 1
    fixture = scratch / "fixture.matrix"
    fixture.write_text(main.replace(marker, json.dumps(str(fake))))
    if root_overrides:
        copied = scratch / "backend"
        shutil.copytree(backend, copied)
        for relative, replacements in root_overrides.items():
            path = copied / relative
            program = path.read_text()
            for original, replacement in replacements.items():
                assert program.count(json.dumps(original)) == 1
                program = program.replace(json.dumps(original), json.dumps(str(replacement)))
            path.write_text(program)
        backend = copied
    subprocess.run([
        args.compiler, "--quiet", "--emit-binary-nil", "--no-bundle",
        "-I", args.stdlib, "-I", args.web / "src", "-I", backend,
        "-o", bundle / "share/antimatter/server.nil", fixture,
    ], check=True, timeout=180)
    return bundle


def verify(args, scratch):
    env = private_env(scratch)
    profile, exchange = scratch / "profile", scratch / "exchange"
    for directory in (profile, exchange):
        directory.mkdir(mode=0o700)
    env |= {"ANTIMATTER_STATE_DIR": str(profile), "ANTIMATTER_FOLDER_EXCHANGE": str(exchange)}
    authority = exchange / "window-authority"

    def owner(value=OWNER):
        authority.write_text(value)
        authority.chmod(0o600)

    owner()
    unit_dir = Path(env["XDG_CONFIG_HOME"]) / "systemd/user"
    unit_dir.mkdir(parents=True, mode=0o700)
    fragment = unit_dir / UNIT
    drop_in = unit_dir / (UNIT + ".d") / "10-synthetic.conf"
    drop_in.parent.mkdir(mode=0o700)
    drop_in.write_text("[Service]\nTimeoutStopSec=10\n")
    drop_in.chmod(0o644)
    weights = scratch / "fixture.gguf"
    weights.write_bytes(b"GGUF synthetic placeholder")
    executable = scratch / "llama-server"
    subprocess.run(["cc", "-Wall", "-Wextra", "-Werror", "-o", executable, ROOT / "tests/fixtures/runtime_profile_llama.c"], check=True, timeout=8)
    bundle = fixture_bundle(args, scratch, drop_in)
    trace = scratch / "http-requests"

    with fake_engine(scratch, executable, weights) as (local, endpoint, argv), fake_engine(scratch, executable, weights) as (other, other_port, other_argv):
        fragment.write_text("[Service]\nExecStart=" + " ".join(argv) + "\n")
        fragment.chmod(0o644)
        unit_status = scratch / "unit-status"

        def unit(*, pid=local.pid, command=argv, reload="no", drop=drop_in):
            unit_status.write_text("\n".join([
                f"Id={UNIT}", "LoadState=loaded", "ActiveState=active", "SubState=running",
                f"MainPID={pid}", f"FragmentPath={fragment}", f"DropInPaths={drop}",
                f"NeedDaemonReload={reload}",
                f"ExecStart={{ path={executable} ; argv[]={' '.join(command)} ; ignore_errors=no ; start_time=[n/a] ; stop_time=[n/a] ; pid={pid} ; code=(null) ; status=0/0 }}",
                "",
            ]))

        def state(port, **options):
            return bridge(port, CHANNEL + "state", SOURCE, MODEL, OWNER, timeout=15, **options)

        def capture(port, **options):
            return bridge(port, CHANNEL + "capture", SOURCE, MODEL, OWNER, timeout=15, **options)

        def preview(port, profile_id, owner_token=OWNER, **options):
            return bridge(port, CHANNEL + "preview-apply", SOURCE, MODEL, profile_id, owner_token, timeout=15, **options)

        def advance_to_recheck(operation, change):
            paused = scratch / "paused-recheck"
            pending = scratch / "recheck-pending"
            paused.touch()
            with ThreadPoolExecutor(max_workers=1) as task:
                answer = task.submit(operation)
                try:
                    deadline = time.monotonic() + 4
                    while not pending.exists() and time.monotonic() < deadline:
                        time.sleep(0.05)
                    assert pending.is_file()
                    change()
                finally:
                    paused.unlink()
                    pending.unlink(missing_ok=True)
                answer.result(timeout=8)

        unit()
        with packaged_server(bundle, scratch, env, use_fixture_exchange=True) as app:
            bridge(app, "providers:add", {
                "id": SOURCE, "name": "Synthetic llama-server", "kind": "llama-cpp", "protocol": "openai-chat",
                "baseUrl": f"http://{HOST}:{endpoint}/v1", "models": [{"id": MODEL}],
            })
            bridge(app, CHANNEL + "capture", SOURCE, MODEL, "wrong", status=403)
            bridge(app, CHANNEL + "state", SOURCE, "other-model", OWNER, status=422)
            preview(app, "f" * 32, status=422)
            for mismatch in ({"pid": other.pid}, {"command": other_argv}, {"reload": "yes"}, {"drop": ""}):
                unit(**mismatch)
                unavailable = state(app)
                assert unavailable["supported"] is False and unavailable["profiles"] == [], unavailable
                assert not trace.exists(), "Unverified endpoints must not be probed"
            unit()
            drop_in.chmod(0o666)
            refused = state(app)
            assert refused["supported"] is False and not trace.exists(), refused
            drop_in.chmod(0o644)
            (scratch / "foreign-model").touch()
            different = state(app)
            assert different["reason"] == "The local engine is serving a different model.", different
            (scratch / "foreign-model").unlink()
            assert trace.read_text().splitlines() == ["/health", "/props"]
            trace.unlink()
            initial = state(app)
            assert initial["supported"] and initial["readOnly"] and not initial["captured"] and not initial["busy"], initial
            assert initial["actual"] == {"contextTokens": 65536, "parallel": 1}, initial
            assert trace.read_text().splitlines() == HEALTH_PATHS

            (scratch / "busy").touch()
            assert state(app)["busy"]
            capture(app, status=422)
            (scratch / "busy").unlink()
            assert not (profile / "engine-profile-captures").exists()

            (scratch / "change-on-recheck").touch()
            denied = state(app)
            assert not denied["supported"] and not denied["captured"] and "changed" in denied["reason"], denied
            (scratch / "change-on-recheck").unlink()
            assert not (profile / "engine-profile-captures").exists()
            drop_in.write_text("[Service]\nTimeoutStopSec=10\n")

            (scratch / "paused").touch()
            with ThreadPoolExecutor(max_workers=1) as task:
                pending = task.submit(capture, app, status=422)
                try:
                    deadline = time.monotonic() + 4
                    while not (scratch / "show-pending").exists() and time.monotonic() < deadline:
                        time.sleep(0.05)
                    assert (scratch / "show-pending").exists()
                    owner("f" * 48)
                    pending.result(timeout=6)
                finally:
                    (scratch / "paused").unlink()
                    owner()

            (scratch / "no-slots").touch()
            # A revoked request may still have a stopped child result to reap.
            time.sleep(0.2)
            captured = capture(app)
            (scratch / "no-slots").unlink()
            assert captured["supported"] and captured["captured"] and captured["readOnly"], captured
            assert [(p["name"], p["contextTokens"], p["parallel"], p["baseline"]) for p in captured["profiles"]] == [
                ("Straight shot", 65536, 1, True), ("Orchestration", 32768, 2, False),
            ], captured
            assert captured["activeProfileId"] == captured["profiles"][0]["id"]
            assert capture(app) == captured
            (stored,) = (profile / "engine-profile-captures").iterdir()
            first = stored.read_bytes()
            assert stat.S_IMODE(stored.stat().st_mode) == 0o600
            assert stat.S_IMODE(stored.parent.stat().st_mode) == 0o700
            assert os.fsencode(weights) not in first and os.fsencode(executable) not in first
            straight, orchestration = [row["id"] for row in captured["profiles"]]
            override = drop_in.parent / "zz-antimatter-runtime-profile.conf"
            requests = trace.read_bytes()
            preview(app, orchestration, "wrong", status=403)
            preview(app, "f" * 32, status=422)
            bridge(app, CHANNEL + "apply", SOURCE, MODEL, orchestration, OWNER, status=501)
            assert trace.read_bytes() == requests
            for marker in ("busy", "no-slots", "malformed-slots"):
                (scratch / marker).touch()
                preview(app, orchestration, status=422)
                (scratch / marker).unlink()

            manifest = json.loads(first)
            staged = preview(app, orchestration)
            assert re.fullmatch(r"[a-f0-9]{48}", staged["confirmation"]), staged
            assert staged == {
                "sourceId": SOURCE, "modelId": MODEL, "profileId": orchestration, "profileName": "Orchestration",
                "endpoint": f"http://{HOST}:{endpoint}", "unit": UNIT, "fragment": str(fragment), "dropIn": str(override),
                "processId": local.pid, "current": {"contextTokens": 65536, "parallel": 1},
                "expected": {"contextTokens": 32768, "parallel": 2}, "changeRequired": True,
                "mode": "apply", "confirmation": staged["confirmation"],
                "rollback": {"dropInWasAbsent": True, "unitFingerprint": manifest["unitFingerprint"],
                             "commandFingerprint": manifest["commandFingerprint"]},
            }, staged
            unchanged = preview(app, straight)
            assert unchanged["mode"] == "none" and not unchanged["confirmation"]
            assert not unchanged["changeRequired"] and unchanged["expected"] == staged["current"]
            assert os.fsencode(weights) not in json.dumps(staged).encode() and stored.read_bytes() == first
            assert not override.exists() and state(app)["activeProfileId"] == straight

            requests = trace.read_bytes()
            override.symlink_to(drop_in)
            preview(app, orchestration, status=422)
            assert override.is_symlink() and trace.read_bytes() == requests
            override.unlink()

            previous_parent = drop_in.parent.with_suffix(".previous")

            def swap_drop_in_parent():
                drop_in.parent.rename(previous_parent)
                drop_in.parent.mkdir(mode=0o700)
                shutil.copy2(previous_parent / drop_in.name, drop_in)

            advance_to_recheck(lambda: preview(app, orchestration, status=422), swap_drop_in_parent)
            assert drop_in.read_bytes() == (previous_parent / drop_in.name).read_bytes()
            drop_in.unlink()
            drop_in.parent.rmdir()
            previous_parent.rename(drop_in.parent)

            advance_to_recheck(lambda: preview(app, orchestration, status=422),
                               lambda: stored.write_bytes(first + b"\n"))
            assert stored.read_bytes() == first + b"\n"
            stored.write_bytes(first)
            advance_to_recheck(lambda: preview(app, orchestration, status=422), lambda: owner("b" * 48))
            owner()
            assert not override.exists() and stored.read_bytes() == first
            assert not (scratch / "forbidden").exists()
        provider_store = profile / "local-providers.json"
        saved_provider_store = provider_store.read_bytes()
        moved = json.loads(saved_provider_store)
        moved["sources"][0]["baseUrl"] = f"http://{HOST}:{other_port}/v1"
        provider_store.write_text(json.dumps(moved))
        unchanged_trace = trace.read_bytes()
        with packaged_server(bundle, scratch, env, use_fixture_exchange=True) as app:
            stale = state(app)
            assert stale["captured"] and not stale["supported"] and stale["activeProfileId"] is None, stale
            capture(app, status=422)
            preview(app, orchestration, status=422)
            assert trace.read_bytes() == unchanged_trace and stored.read_bytes() == first
        provider_store.write_bytes(saved_provider_store)
        with packaged_server(bundle, scratch, env, use_fixture_exchange=True) as app:
            assert state(app) == captured
            drop_in.write_text("[Service]\nTimeoutStopSec=30\n")
            stale = state(app)
            assert stale["captured"] and not stale["supported"] and stale["activeProfileId"] is None, stale
            assert stale["profiles"] == captured["profiles"]
            capture(app, status=422)
            preview(app, orchestration, status=422)
            assert stored.read_bytes() == first
            assert local.poll() is None and other.poll() is None
            assert fragment.read_text() == "[Service]\nExecStart=" + " ".join(argv) + "\n"
            assert not (scratch / "forbidden").exists()


        with fake_engine(scratch, executable, weights, context=1048576, parallel=4) as (multi, port, multi_argv):
            fragment.write_text("[Service]\nExecStart=" + " ".join(multi_argv) + "\n")
            unit(pid=multi.pid, command=multi_argv)
            new_source = "multislot-llama"
            with packaged_server(bundle, scratch, env, use_fixture_exchange=True) as app:
                bridge(app, "providers:add", {
                    "id": new_source, "name": "Multislot synthetic llama-server", "kind": "llama-cpp",
                    "protocol": "openai-chat", "baseUrl": f"http://{HOST}:{port}/v1", "models": [{"id": MODEL}],
                })
                multi_state = bridge(app, CHANNEL + "capture", new_source, MODEL, OWNER, timeout=15)
                assert multi_state["actual"] == {"contextTokens": 1048576, "parallel": 4}, multi_state
                rows = multi_state["profiles"]
                assert [(row["name"], row["contextTokens"], row["parallel"], row["baseline"]) for row in rows] == [
                    ("1M, 4 slots", 1048576, 4, True),
                    ("1M, 2 slots", 1048576, 2, False),
                    ("1M, 1 slot", 1048576, 1, False),
                ], rows
                assert len({row["id"] for row in rows}) == 3
                planned = bridge(app, CHANNEL + "preview-apply", new_source, MODEL, rows[-1]["id"], OWNER, timeout=15)
                assert planned["profileName"] == "1M, 1 slot"
                assert planned["expected"] == {"contextTokens": 1048576, "parallel": 1}
            with packaged_server(bundle, scratch, env, use_fixture_exchange=True) as app:
                reopened = bridge(app, CHANNEL + "state", new_source, MODEL, OWNER, timeout=15)
                assert reopened["profiles"] == multi_state["profiles"]
                assert reopened["activeProfileId"] == multi_state["activeProfileId"]
            assert multi.poll() is None and not (scratch / "forbidden").exists()


def main():
    parser = ArgumentParser(description=__doc__)
    for option in ("--package", "--compiler", "--stdlib", "--web"):
        parser.add_argument(option, required=True, type=lambda path: Path(path).resolve())
    args = parser.parse_args()
    with TemporaryDirectory(prefix="antimatter-runtime-profiles-") as folder:
        verify(args, Path(folder))
    print("Verified native-authority Engine Profiles capture, Apply preview, revocation, and restart.")
    return 0


if __name__ == "__main__":
    sys.exit(main())
