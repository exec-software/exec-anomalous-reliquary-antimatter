#!/usr/bin/env python3
"""Exercise confirmed Engine Profiles Apply and Restore through the relocated ELF bridge."""

from argparse import ArgumentParser
from concurrent.futures import ThreadPoolExecutor
from contextlib import contextmanager
import json
from pathlib import Path
import re
import subprocess
from tempfile import TemporaryDirectory
import time

from elf_package import HOST, bridge, packaged_server, private_env, request
from runtime_profile_capture import CHANNEL, MODEL, OWNER, ROOT, SOURCE, UNIT, fake_engine, fixture_bundle
from runtime_switch_store import OVERRIDE
from runtime_switch_worker import receipt_state, stop_owned


@contextmanager
def apply_fixture(args, scratch, *, weights=None, model_option="--model"):
    environment = private_env(scratch)
    profile, exchange = scratch / "profile", scratch / "exchange"
    for directory in (profile, exchange):
        directory.mkdir(mode=0o700)
    environment |= {
        "ANTIMATTER_STATE_DIR": str(profile), "ANTIMATTER_FOLDER_EXCHANGE": str(exchange),
        "PYTHONDONTWRITEBYTECODE": "1",
    }
    authority = exchange / "window-authority"
    authority.write_text(OWNER)
    authority.chmod(0o600)
    units = Path(environment["XDG_CONFIG_HOME"]) / "systemd/user"
    units.mkdir(parents=True, mode=0o700)
    fragment = units / UNIT
    drop_in = units / (UNIT + ".d") / "10-fixture.conf"
    drop_in.parent.mkdir(parents=True, mode=0o700)
    drop_in.write_text("[Service]\nTimeoutStopSec=10\n")
    drop_in.chmod(0o644)
    override = drop_in.parent / OVERRIDE
    if weights is None:
        weights = scratch / "weights.gguf"
        weights.write_bytes(b"GGUF synthetic placeholder")
    executable = scratch / "llama-server"
    subprocess.run(["cc", "-Wall", "-Wextra", "-Werror", "-o", executable,
                    ROOT / "tests/fixtures/runtime_profile_llama.c"], check=True, timeout=8)
    manager_source = f"""#!/usr/bin/python3
from pathlib import Path
import sys
sys.path.insert(0, {str(ROOT / "tests")!r})
from runtime_switch_worker import fixture_manager
sys.exit(fixture_manager(Path({str(scratch)!r}), sys.argv[1:]))
"""
    bundle = fixture_bundle(args, scratch, drop_in, manager_source)
    config = scratch / "manager.json"
    with fake_engine(scratch, executable, weights, model_option=model_option) as (process, port, argv):
        fragment.write_text("[Service]\nExecStart=" + " ".join(argv) + "\n")
        fragment.chmod(0o644)
        config.write_text(json.dumps({
            "pid": process.pid, "fragment": str(fragment), "override": str(override), "profile": str(profile),
            "original_argv": argv, "live_argv": argv, "configured_argv": argv, "loaded_override": False,
        }))
        try:
            yield environment, bundle, port, fragment, drop_in, override, config, profile
        finally:
            manager = json.loads(config.read_bytes())
            stop_owned(manager["pid"], manager["live_argv"])


def add_source(app, port, *additional_models):
    bridge(app, "providers:add", {
        "id": SOURCE, "name": "Synthetic llama-server", "kind": "llama-cpp", "protocol": "openai-chat",
        "baseUrl": f"http://{HOST}:{port}/v1", "models": [{"id": model} for model in (MODEL, *additional_models)],
    })


def profiles(app, action, *args, **options):
    return bridge(app, CHANNEL + action, SOURCE, MODEL, *args, timeout=40, **options)


def wait_for_switch_rejection(app, channel, args, error):
    status, raw = request(app, "POST", "/api/bridge", body=json.dumps({"channel": channel, "args": args}), headers={
        "Origin": f"http://{HOST}:{app}",
        "Content-Type": "application/json",
    })
    assert status == 422 and json.loads(raw) == {"ok": False, "error": error}, (channel, status, raw)


def verify(args, scratch):
    with apply_fixture(args, scratch) as (env, bundle, port, fragment, drop_in, override, config, profile):
        unit_bytes = fragment.read_bytes()
        drop_bytes = drop_in.read_bytes()
        first_pid = json.loads(config.read_bytes())["pid"]
        restarts = scratch / "restarts"
        with packaged_server(bundle, scratch, env, use_fixture_exchange=True) as app:
            add_source(app, port, "different")
            bridge(app, "providers:add", {
                "id": "same-engine", "name": "Synthetic llama-server alias", "kind": "llama-cpp", "protocol": "openai-chat",
                "baseUrl": f"http://{HOST}:{port}/v1", "models": [{"id": MODEL}],
            })
            foreign_model = scratch / "foreign-model"
            foreign_model.touch()
            other = bridge(app, CHANNEL + "capture", SOURCE, "different", OWNER, timeout=20)
            other_baseline = other["activeProfileId"]
            foreign_model.unlink()
            captured = profiles(app, "capture", OWNER)
            straight, orchestration = [row["id"] for row in captured["profiles"]]
            preview = profiles(app, "preview-apply", orchestration, OWNER)
            confirmation = preview["confirmation"]
            assert preview["mode"] == "apply" and re.fullmatch(r"[a-f0-9]{48}", confirmation), preview
            profiles(app, "confirm-apply", orchestration, confirmation, "x" * 48, status=403)
            authority = Path(env["ANTIMATTER_FOLDER_EXCHANGE"]) / "window-authority"
            successor = "f" * 48
            authority.write_text(successor)
            profiles(app, "confirm-apply", orchestration, confirmation, successor, status=422)
            authority.write_text(OWNER)
            profiles(app, "confirm-apply", straight, confirmation, OWNER, status=422)
            profiles(app, "confirm-apply", orchestration, "0" * 48, OWNER, status=422)
            profiles(app, "apply", orchestration, OWNER, status=501)
            assert not restarts.exists() and not override.exists()
            settings_revision = captured["allocationRevision"]
            engine_capture, = (path for path in (profile / "engine-profile-captures").glob("*.json")
                               if json.loads(path.read_text())["modelId"] == MODEL)
            capture_bytes = engine_capture.read_bytes()
            custom = {"contextTokens": 24576, "parallel": 3}
            update = "update-allocation"
            profiles(app, update, orchestration, custom, settings_revision, "x" * 48, status=403)
            profiles(app, update, straight, custom, settings_revision, OWNER, status=422)
            profiles(app, update, orchestration, {"contextTokens": 2097152, "parallel": 5}, settings_revision, OWNER, status=422)
            profiles(app, update, orchestration, custom | {"modelPath": "/tmp/unowned.gguf"}, settings_revision, OWNER, status=422)
            assert not (profile / "engine-profile-settings").exists()
            edited = profiles(app, update, orchestration, custom, settings_revision, OWNER)
            assert edited["allocationRevision"] != settings_revision, edited
            assert edited["actual"] == {"contextTokens": 65536, "parallel": 1}
            assert engine_capture.read_bytes() == capture_bytes
            assert not restarts.exists() and not override.exists()
            assert edited["profiles"][1]["contextTokens"] == custom["contextTokens"]
            assert edited["profiles"][1]["parallel"] == custom["parallel"]
            profiles(app, update, orchestration, custom, settings_revision, OWNER, status=422)
            profiles(app, "confirm-apply", orchestration, confirmation, OWNER, status=422)
            preview = profiles(app, "preview-apply", orchestration, OWNER)
            assert preview["expected"] == custom, preview
            confirmation = preview["confirmation"]

            # Mutating the reviewed unit invalidates this confirmation, even after its bytes are restored.
            fragment.write_bytes(unit_bytes + b"# Synthetic edit after preview\n")
            profiles(app, "confirm-apply", orchestration, confirmation, OWNER, status=422)
            fragment.write_bytes(unit_bytes)
            profiles(app, "confirm-apply", orchestration, confirmation, OWNER, status=422)
            assert not restarts.exists() and not override.exists()
            preview = profiles(app, "preview-apply", orchestration, OWNER)
            confirmation = preview["confirmation"]
            pause = scratch / "pause-reload"
            pause.touch()
            with ThreadPoolExecutor(max_workers=1) as calls:
                apply = calls.submit(profiles, app, "confirm-apply", orchestration, confirmation, OWNER)
                try:
                    deadline = time.monotonic() + 10
                    waiting = scratch / "reload-waiting"
                    while not waiting.exists() and time.monotonic() < deadline:
                        assert not apply.done(), apply.result()
                        time.sleep(0.02)
                    assert waiting.exists() and not restarts.exists()
                    wait_for_switch_rejection(app, "prompt-library:reinterpret", [{"providerId": "same-engine"}],
                                              "Wait for the engine profile switch before starting model work.")
                    wait_for_switch_rejection(app, "residency:unload", ["same-engine", MODEL],
                                              "Wait for the engine profile switch before unloading a model.")
                finally:
                    pause.unlink(missing_ok=True)
                active = apply.result(timeout=30)
            assert active["activeProfileId"] == orchestration and active["actual"] == custom, active
            assert "allocationRevision" not in active
            profiles(app, update, orchestration, custom, edited["allocationRevision"], OWNER, status=422)
            profiles(app, "confirm-apply", orchestration, confirmation, OWNER, status=422)
            receipt = receipt_state(profile)
            assert override.is_file() and receipt["phase"] == "applied"
            assert receipt["version"] == 3 and receipt["allocationRevision"] == edited["allocationRevision"]
            assert (receipt["contextTokens"], receipt["parallel"]) == (24576, 3)
            other_state = bridge(app, CHANNEL + "state", SOURCE, "different", OWNER, timeout=20)
            assert other_state["captured"] and not other_state["supported"] and other_state["actual"] is None, other_state
            bridge(app, CHANNEL + "preview-apply", SOURCE, "different", other_baseline, OWNER, status=422)
            applied, = [json.loads(line) for line in restarts.read_text().splitlines()]
            assert applied["pid"] != first_pid and applied["receipt"] == "restart-pending"

        with packaged_server(bundle, scratch, env, use_fixture_exchange=True) as app:
            active = profiles(app, "state", OWNER)
            assert active["activeProfileId"] == orchestration and active["actual"] == custom, active
            unchanged = profiles(app, "preview-apply", orchestration, OWNER)
            assert unchanged["mode"] == "none" and not unchanged["confirmation"], unchanged
            preview = profiles(app, "preview-apply", straight, OWNER)
            assert preview["mode"] == "restore" and not preview["rollback"]["dropInWasAbsent"], preview

            busy = scratch / "busy"
            busy.touch()
            profiles(app, "confirm-apply", straight, preview["confirmation"], OWNER, status=422)
            busy.unlink()
            assert override.is_file() and receipt_state(profile)["phase"] == "applied"
            assert len(restarts.read_text().splitlines()) == 1

            preview = profiles(app, "preview-apply", straight, OWNER)
            baseline = profiles(app, "confirm-apply", straight, preview["confirmation"], OWNER)
            assert baseline["activeProfileId"] == straight and baseline["actual"] == {
                "contextTokens": 65536, "parallel": 1,
            }, baseline
            assert not override.exists() and receipt_state(profile)["phase"] == "restored"
            assert baseline["allocationRevision"] == edited["allocationRevision"]
            assert baseline["profiles"][1]["parallel"] == custom["parallel"] and engine_capture.read_bytes() == capture_bytes
            _, restored = [json.loads(line) for line in restarts.read_text().splitlines()]
            assert restored["pid"] not in {first_pid, applied["pid"]} and restored["receipt"] == "drop-in-absent"
            assert fragment.read_bytes() == unit_bytes and drop_in.read_bytes() == drop_bytes
            assert not (scratch / "unexpected-command").exists()


if __name__ == "__main__":
    parser = ArgumentParser(description=__doc__)
    for name in ("package", "compiler", "stdlib", "web"):
        parser.add_argument(f"--{name}", required=True, type=lambda path: Path(path).resolve())
    with TemporaryDirectory(prefix="am-native-engine-apply-") as folder:
        verify(parser.parse_args(), Path(folder))
    print("Verified protected allocation editing, stale and reused approvals, live custom Apply/Restore, idle refusal and cold readback on relocated ELF.")
