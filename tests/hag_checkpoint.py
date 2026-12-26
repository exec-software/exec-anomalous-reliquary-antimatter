#!/usr/bin/env python3
"""Verify HAG checkpoint preflight with small synthetic private files."""

from argparse import ArgumentParser
from hashlib import sha256
from http.server import BaseHTTPRequestHandler
import json
import os
from pathlib import Path
from shutil import copytree, ignore_patterns
import subprocess
from tempfile import TemporaryDirectory

from desktop_window_actions import until
from elf_package import bridge, packaged_server, private_env
from hag_preview import action_error, scratch_environment
from hag_host_pressure import NO_TELEMETRY, synthetic_hwmon
from hag_service_resources import HELPER, MANAGER, synthetic_service_host
from hag_session import NOT_DELEGATED, UNVERIFIED, synthetic_user_manager
from hag_checkpoint_download import RESOLVE
from hosted_chat import tls_server
from workspace_bridge import create_threads
from local_chat import MODEL
from chat_partial_recovery import prepare
from runtime_profile_capture import OWNER

APP = Path(__file__).resolve().parents[1]
RELATIVE = "hag/models/Qwen3-0.6B-Q8_0.gguf"
REQUIRED = "HAG requires the pinned Qwen3-0.6B Q8_0 checkpoint."
CHANGED = "The HAG checkpoint identity did not match."
DIGEST = "e150ed544dfe6016930c026a93913a5e3184181ebfe6ab2223ae01dd0491784c"
BASE_BYTES = b"AM harmless verification fixture\x00\xfd" * 44000


def exact_config(model, device):
    # This is the pinned v55 configuration template, with JSON string scalars.
    return f"""memory_budget_bytes: 6442450944
runtime_headroom_bytes: 134217728
models:
  - id: qwen3-0.6b-hag-16k
    path: {json.dumps(model, ensure_ascii=False)}
    execution_backend: hag
    hag:
      device: {json.dumps(device, ensure_ascii=False)}
      context_capacity: 16384
      memory_budget_bytes: 4831838208
    weight_mode: streaming
    fit_policy: exact
    allow_unsafe_storage: false
    pinned_cache_bytes: 0
    demand_cache_bytes: 0
    prefetch_bytes: 0
    prefetch_queue_depth: 0
    prefetch_workers: 0
    near_miss_prefetch: false
"""


def checked_bytes(path, value=BASE_BYTES):
    path.write_bytes(value)
    path.chmod(0o600)


def check(args, room, binary):
    program = room / ("verification.nilb" if binary else "verification.nil")
    options = ["--emit-binary-nil"] if binary else []
    subprocess.run([args.compiler, "--quiet", "--no-bundle", *options, "-I", args.stdlib, "-I", APP / "backend",
                    "-o", program, APP / "tests/hag_checkpoint.matrix"], check=True, timeout=90)
    profile = room / 'profile "quoted" λ'
    profile.mkdir(mode=0o700)
    model = profile / RELATIVE
    model.parent.parent.mkdir(mode=0o700)
    model.parent.mkdir(mode=0o700)
    config = profile / "fixture-config.yaml"
    dev = '/dev/dri/fixture "quoted"\\u000a\\render\b\t\n\f\rfixture'
    env = private_env(room / "environment") | {
        "SYNTHETIC_PROFILE": str(profile), "SYNTHETIC_RENDER": dev, "SYNTHETIC_MODEL_BYTES": str(len(BASE_BYTES)),
        "SYNTHETIC_MODEL_SHA": sha256(BASE_BYTES).hexdigest(),
    }
    command = [args.package / "bin/nilinterpreter", "--no-ai", "--memory-mode=safe", program]

    def run(action, expected, overrides=None):
        captured = subprocess.run(command, env=env | {"SYNTHETIC_ACTION": action} | (overrides or {}),
                                  capture_output=True, text=True, timeout=15, check=True)
        assert captured.stdout == expected, (action, captured.stdout, captured.stderr)

    run("release-pins", f"639447744\n{DIGEST}\n")
    run("check", REQUIRED + "\n")
    checked_bytes(model, BASE_BYTES[:-1])
    run("check", REQUIRED + "\n")
    checked_bytes(model, b"X" + BASE_BYTES[1:])
    run("check", CHANGED + "\n")
    checked_bytes(model)
    run("check", REQUIRED + "\n", {"SYNTHETIC_RENDER": "relative-dev"})
    moved = model.with_suffix(".other")
    model.rename(moved)
    model.symlink_to(moved)
    run("check", REQUIRED + "\n")
    model.unlink()
    os.link(moved, model)
    run("check", REQUIRED + "\n")
    model.unlink()
    moved.rename(model)
    model.chmod(0o644)
    run("check", REQUIRED + "\n")
    model.chmod(0o600)
    assert not config.exists()
    run("cancel", "Cancelled without touching the checkpoint.\n")
    assert model.read_bytes() == BASE_BYTES and not config.exists()

    run("check", "")
    expected_config = exact_config(str(model), dev)
    assert config.read_text() == expected_config, (config.read_text(), expected_config)
    assert config.stat().st_mode & 0o777 == 0o600
    config.unlink()

    with subprocess.Popen(command, env=env | {"SYNTHETIC_ACTION": "replace"}, stdout=subprocess.PIPE,
                          stderr=subprocess.PIPE, text=True) as worker:
        try:
            until((profile / "first-window").exists, "first verified checkpoint window")
            model.rename(moved)
            checked_bytes(model)
            checked_bytes(profile / "continue-check", b"")
            out, err = worker.communicate(timeout=15)
        finally:
            if worker.poll() is None:
                worker.kill()
        assert worker.returncode == 0 and out == CHANGED + "\n", (out, err)
    assert model.read_bytes() == moved.read_bytes() == BASE_BYTES and not config.exists()


def check_settings_preflight(args, room):
    requests = []

    class Checkpoint(BaseHTTPRequestHandler):
        def log_message(self, *_):
            pass

        def do_GET(self):
            assert self.path == RESOLVE and self.headers.get("Authorization") is None
            requests.append(self.path)
            self.send_response(200)
            self.send_header("Content-Type", "application/octet-stream")
            self.send_header("Content-Length", str(len(BASE_BYTES)))
            self.end_headers()
            self.wfile.write(BASE_BYTES)

    with tls_server(room, Checkpoint) as (port, _):
        verify_settings_preflight(args, room, port, requests)


def verify_settings_preflight(args, room, tls_port, requests):
    # Compile the actual Settings route with synthetic device evidence, host
    # paths, and checkpoint pins.
    paths = synthetic_service_host(room / "host")
    sysfs = room / "sys"
    paths["FIXTURE_SYSFS"] = str(sysfs)
    paths["FIXTURE_RUNTIME"] = str(room / "runtime")
    source = room / "backend"
    copytree(APP / "backend", source)
    state = source / "antimatter/hag_preview.matrix"
    program = state.read_text()
    gate = program.index("public hag-render-device receives")
    following = program.index("setting-enabled receives", gate)
    program = program[:gate] + """public hag-render-device receives check as Hag-prerequisites returns Result of Hag-render-receipt, text begin paragraph
    give Result.Ok holding (build Hag-render-receipt with path being "/fixture/renderD128", identity being "fixture:1")
end paragraph

""" + program[following:]
    for text, key in (('"/proc"', "FIXTURE_PROC"), ('"/sys/fs/cgroup"', "FIXTURE_CGROUP"),
                      ("check.systemd-run", "FIXTURE_RUN"), ("check.systemctl", "FIXTURE_CTL"),
                      ('"/usr/bin/env"', "FIXTURE_ENV"), ('"/bin/sh"', "FIXTURE_SH"), ('"/sys"', "FIXTURE_SYSFS"),
                      ('"/run/user"', "FIXTURE_RUNTIME"), ('"/usr/lib/systemd/systemd"', "FIXTURE_CTL")):
        assert program.count(text) == 1
        program = program.replace(text, json.dumps(paths[key]))
    live = program.index("public hag-current-render receives")
    after_live = program.index("hag-availability-reason receives", live)
    program = program[:live] + """public hag-current-render receives pinned as Hag-render-receipt returns Hag-render-receipt begin paragraph
    give pinned
end paragraph

""" + program[after_live:]
    settings_advance = ('public advance-hag-enablement receives pending as Hag-enablement, exchange as text, owner as text\n'
                        '    returns Option of Result of boolean, text begin paragraph')
    assert program.count(settings_advance) == 1
    hold = json.dumps(str(room / "hold-checkpoint-verification"))
    program = program.replace(settings_advance, settings_advance + f"\n    when (nil.std.io::exists with {hold}) then give Option.None end when")
    state.write_text(program)
    download = source / "antimatter/hag_checkpoint_download.matrix"
    program = download.read_text()
    assert program.count('make-catalog-origin with "", ""') == 1
    download.write_text(program.replace('make-catalog-origin with "", ""',
                        f'make-catalog-origin with "{tls_port}", {json.dumps(str(room / "root.pem"))}'))
    checkpoint = source / "antimatter/hag_checkpoint.matrix"
    program = checkpoint.read_text()
    assert program.count("is 639447744") == 1 and program.count(DIGEST) == 1
    checkpoint.write_text(program.replace("is 639447744", f"is {len(BASE_BYTES)}").replace(DIGEST, sha256(BASE_BYTES).hexdigest()))
    bundle = room / "bundle"
    # This case installs its own synthetic executable and evidence. Keep the
    # production runtime out even when the archive includes it.
    copytree(args.package, bundle, symlinks=True, ignore=ignore_patterns("beholdd-hag"))
    subprocess.run([args.compiler, "--quiet", "--emit-binary-nil", "--no-bundle", "-I", args.stdlib,
                    "-I", args.web / "src", "-I", source, "-o", bundle / "share/antimatter/server.nil",
                    source / "main.matrix"], check=True, timeout=90)
    profile, exchange = (room / item for item in ("profile", "exchange"))
    profile.mkdir(mode=0o700)
    exchange.mkdir(mode=0o700)
    checked_bytes(exchange / "window-authority", OWNER.encode())
    model = profile / RELATIVE
    model.parent.parent.mkdir(mode=0o700)
    model.parent.mkdir(mode=0o700)
    env = scratch_environment(room / "native") | {
        "ANTIMATTER_STATE_DIR": str(profile), "ANTIMATTER_FOLDER_EXCHANGE": str(exchange), "ANTIMATTER_BUNDLE_DIR": str(bundle),
    }
    with synthetic_user_manager(paths) as (_, endpoint, _, manager), packaged_server(bundle, room, env, use_fixture_exchange=True) as port:
        before = bridge(port, "hag:state")
        assert not before["available"] and not before["enabled"]
        assert before["unavailableReason"] == HELPER
        action_error(port, "enable", ["foreign"], 403, "HAG preferences require the trusted Antimatter window.")
        action_error(port, "enable", [OWNER], 422, HELPER)
        helper = bundle / "share/antimatter/vendor/beholdd-hag/bin/hag-private-launch"
        helper.parent.mkdir(parents=True)
        helper.write_bytes((APP / "scripts/hag-private-launch.sh").read_bytes())
        action_error(port, "enable", [OWNER], 422, MANAGER)
        cgroups = Path(paths["FIXTURE_CGROUP"])
        mounts = Path(paths["FIXTURE_PROC"]) / "self/mountinfo"
        mounts.write_text(f"31 25 0:33 / {cgroups} rw - cgroup2 cgroup rw\n")
        (cgroups / "cgroup.controllers").write_text("cpu memory pids\n")
        retired = endpoint.with_name("retired")
        endpoint.rename(retired)
        until(lambda: bridge(port, "hag:state")["unavailableReason"] == UNVERIFIED, "stale private manager", timeout=12)
        action_error(port, "enable", [OWNER], 422, UNVERIFIED)
        retired.rename(endpoint)
        controllers = manager / "app.slice/cgroup.controllers"
        controllers.write_text("memory pids\n")
        until(lambda: bridge(port, "hag:state")["unavailableReason"] == NOT_DELEGATED, "missing cgroup delegation", timeout=12)
        action_error(port, "enable", [OWNER], 422, NOT_DELEGATED)
        controllers.write_text("cpu memory pids\n")
        action_error(port, "enable", [OWNER], 422, NO_TELEMETRY)
        synthetic_hwmon(sysfs)
        (Path(paths["FIXTURE_PROC"]) / "meminfo").write_text("MemAvailable: 12582912 kB\n")
        until(lambda: bridge(port, "hag:state")["available"], "qualified synthetic HAG support", timeout=12)
        settings = profile / "hag/settings.json"
        hold_file = room / "hold-checkpoint-verification"
        checked_bytes(model)
        hold_file.touch()
        assert bridge(port, "hag:enable", OWNER)["status"] == "starting"
        assert bridge(port, "hag:operation", OWNER)["pending"]
        swapped = "c" * 48
        assert swapped != OWNER
        checked_bytes(exchange / "window-authority", swapped.encode())
        until(lambda: not bridge(port, "hag:operation", swapped)["pending"], "retired enable owner")
        hold_file.unlink()
        assert not settings.exists() and not (profile / "hag/config.yaml").exists() and not requests
        checked_bytes(exchange / "window-authority", OWNER.encode())

        checked_bytes(model, b"X" + BASE_BYTES[1:])
        ordinary = bridge(port, "providers:add", {
            "id": "previous-hag-fixture-source", "name": "Previous fixture source",
            "baseUrl": f"http://127.0.0.1:{tls_port}/v1", "protocol": "openai-chat",
            "kind": "openai-compatible", "apiKey": "", "models": [{"id": MODEL, "name": MODEL}],
        })
        bridge(port, "model:set", ordinary["id"], MODEL)
        bridge(port, "hag:enable", OWNER)
        clean = until(lambda: result if not (result := bridge(port, "hag:operation", OWNER))["pending"] else None,
                      "checkpoint verification and private recovery download", timeout=25)["state"]
        assert clean["enabled"] and clean["status"] == "stopped" and clean["error"] is None and requests == [RESOLVE]
        saved = json.loads(settings.read_bytes())
        restored = Path(saved["modelPath"])
        assert restored != model and restored.parent == model.parent and restored.read_bytes() == BASE_BYTES
        assert model.read_bytes() == b"X" + BASE_BYTES[1:]
        assert saved["enabled"] and saved["welcomeSeen"] and settings.stat().st_mode & 0o777 == 0o600
        available = [item for item in bridge(port, "providers:list") if item["id"] == clean["sourceId"]]
        assert len(available) == 1 and available[0]["models"] == [clean["model"] | {
            "architecture": "qwen3", "quantization": "Q8_0", "contextWindow": 16384, "deployment": "local",
        }]
        assert bridge(port, "providers:readiness", clean["sourceId"])["state"] == "startable"
        assert bridge(port, "model:get") == {"providerId": ordinary["id"], "modelId": MODEL}
        bridge(port, "model:set", clean["sourceId"], clean["model"]["id"])
        assert bridge(port, "model:get")["providerId"] == clean["sourceId"]
        assert not (profile / "hag/config.yaml").exists()

        create_threads(port, "primary")
        page = "fixture-hag-page"
        assert bridge(port, "chat:renderer-ready", OWNER, page)
        source = {"id": clean["sourceId"], "models": [clean["model"]]}
        unprepared = {"providerId": clean["sourceId"], "model": clean["model"]["id"], "requestId": "invalid",
                      "threadId": "primary", "useTools": False, "messages": [{"id": "missing", "role": "user", "content": "A fixture"}]}
        bridge(port, "chat:stream", unprepared, OWNER, page, status=422)
        assert not (profile / "hag/config.yaml").exists()
        payload = prepare(port, source, "fixture HAG Chat", "hag-cancelled-start")
        payload.update(model=clean["model"]["id"], useTools=False)
        payload["messages"] = [{key: value for key, value in item.items() if key != "meta"} for item in payload["messages"]]
        turn = bridge(port, "chat:stream", payload, OWNER, page)
        assert bridge(port, "chat:drain", turn["id"], turn["receipt"], 0)["phase"] == "running"
        assert bridge(port, "chat:renderer-close", OWNER, page)
        cancelled = until(lambda: (row if (row := bridge(port, "chat:drain", turn["id"], turn["receipt"], 0))["phase"] == "cancelled" else None),
                          "retire cold Chat when its page closes")
        assert not cancelled["events"] and not (profile / "hag/config.yaml").exists()
        bridge(port, "hag:disable", OWNER)
        state = until(lambda: result if not (result := bridge(port, "hag:operation", OWNER))["pending"] else None,
                      "disable the experimental source")["state"]
        assert not state["enabled"] and all(item["id"] != clean["sourceId"] for item in bridge(port, "providers:list"))
        assert bridge(port, "model:get") == {"providerId": ordinary["id"], "modelId": MODEL}
        assert restored.read_bytes() == BASE_BYTES and not (room / "host/unexpected-launch").exists()


if __name__ == "__main__":
    parser = ArgumentParser(description=__doc__)
    for key in ("compiler", "stdlib", "web", "package"):
        parser.add_argument(f"--{key}", required=True, type=lambda value: Path(value).resolve(strict=True))
    args = parser.parse_args()
    with TemporaryDirectory(prefix="am-hag-checkpoint-") as folder:
        for binary in (False, True):
            room = Path(folder) / ("binary" if binary else "text")
            room.mkdir(mode=0o700)
            check(args, room, binary)
        room = Path(folder) / "settings"
        room.mkdir(mode=0o700)
        check_settings_preflight(args, room)
    print("HAG Settings verified native opt-in, pinned recovery, owner cancellation, cold Chat and model restoration.")
