#!/usr/bin/env python3
"""Verify native unit-backed inference discovery with two disposable loopback processes."""

from argparse import ArgumentParser
from concurrent.futures import ThreadPoolExecutor
from contextlib import contextmanager
from pathlib import Path
import json
import os
import subprocess
from tempfile import TemporaryDirectory
import time
from uuid import uuid4

from elf_package import HOST, bridge, packaged_server, private_env, request, unused_port
from llama_vulkan import ID as VULKAN
from movie_media import private_dir, put_private
from movie_workbench import OWNER
from remote_desktop_view import chromium
from runtime_profile_capture import MODEL, READ_UNIT, ROOT, SOURCE, UNIT, fake_engine, fixture_bundle

CHANNEL = "inference-servers:"
SERVER = "engine:" + SOURCE
BUNDLED = ["bundled-beholdd", VULKAN]
CLUSTER_FIELDS = ("id", "name", "running", "ready", "ownership", "busy", "startable")


def add_source(app, port, source=SOURCE, kind="llama-cpp", model=MODEL):
    return bridge(app, "providers:add", {
        "id": source, "name": "Synthetic llama-server", "kind": kind, "protocol": "openai-chat",
        "baseUrl": f"http://{HOST}:{port}/v1", "models": [{"id": model}],
    })


@contextmanager
def local_units_fixture(args, scratch):
    env = private_env(scratch)
    profile = scratch / "profile"
    profile.mkdir(mode=0o700)
    env["ANTIMATTER_STATE_DIR"] = str(profile)
    exchange = private_dir(scratch / "exchange")
    put_private(exchange / "window-authority", OWNER.encode())
    env["ANTIMATTER_FOLDER_EXCHANGE"] = str(exchange)
    env["HF_HUB_CACHE"] = str(scratch / "synthetic-cache")
    env["ANTIMATTER_BEHOLDD_PORT"] = str(unused_port())
    unit_dir = Path(env["XDG_CONFIG_HOME"]) / "systemd/user"
    unit_dir.mkdir(parents=True, mode=0o700)
    fragment = unit_dir / UNIT
    drop_in = unit_dir / (UNIT + ".d") / "10-fixture.conf"
    drop_in.parent.mkdir(mode=0o700)
    drop_in.write_text("[Service]\nTimeoutStopSec=10\n")
    drop_in.chmod(0o644)
    weights = scratch / "fixture.gguf"
    weights.write_bytes(b"GGUF synthetic placeholder")
    executable = scratch / "llama-server"
    subprocess.run(["cc", "-Wall", "-Wextra", "-Werror", "-o", executable,
                    ROOT / "tests/fixtures/runtime_profile_llama.c"], check=True, timeout=8)
    manager = READ_UNIT.replace("@ROOT@", str(scratch)).replace("@DROP_IN@", str(drop_in))
    manager = manager.replace('case "$1:$2" in', 'printf "%s\\n" "$*" >> "$root/manager-requests"\ncase "$1:$2" in')
    manager = manager.replace('[ "$3" = synthetic-llama.service ]', '[ -e "$root/http-requests" ]')
    bundle = fixture_bundle(args, scratch, drop_in, manager)

    with (fake_engine(scratch, executable, weights) as (local, endpoint, argv),
          fake_engine(scratch, executable, weights) as (other, other_port, other_argv)):
        fragment.write_text("[Service]\nExecStart=" + " ".join(argv) + "\n")
        fragment.chmod(0o644)

        def unit(*, pid=local.pid, command=argv, reload="no", drops=str(drop_in), state="active"):
            (scratch / "unit-status").write_text("\n".join([
                f"Id={UNIT}", "LoadState=loaded", f"ActiveState={state}", "SubState=running",
                f"MainPID={pid}", f"FragmentPath={fragment}", f"DropInPaths={drops}",
                f"NeedDaemonReload={reload}",
                f"ExecStart={{ path={executable} ; argv[]={' '.join(command)} ; ignore_errors=no ; start_time=[n/a] ; stop_time=[n/a] ; pid={pid} ; code=(null) ; status=0/0 }}",
                "",
            ]))

        unit()
        yield env, bundle, profile, local, endpoint, argv, other, other_port, other_argv, unit, drop_in


def dashboard(app):
    return bridge(app, CHANNEL + "list", timeout=15)


def cluster_rows(app):
    snapshot = bridge(app, "cluster:snapshot", OWNER, timeout=18)
    assert snapshot["localEngineControlsAvailable"] and not snapshot["engineControlsAvailable"]
    [local] = snapshot["nodes"]
    assert local["key"] == "local" and local["local"]
    return local["engines"]


def cluster_projection(row):
    return {key: row[key] for key in CLUSTER_FIELDS}


def find_unit(rows):
    assert rows[0]["id"] == "bundled-beholdd"
    return next((row for row in rows if row["id"] == SERVER), None)


def action_error(app, operation, *arguments):
    status, raw = request(app, "POST", "/api/bridge", body=json.dumps({"channel": CHANNEL + operation, "args": arguments}), headers={
        "Origin": f"http://{HOST}:{app}", "Content-Type": "application/json",
    })
    reply = json.loads(raw)
    assert status == 422 and reply["ok"] is False, (status, reply)
    return reply["error"]


def verify(args, scratch):
    trace = scratch / "http-requests"
    manager_trace = scratch / "manager-requests"
    with local_units_fixture(args, scratch) as (env, bundle, profile, local, target, argv, other, other_port, other_argv, unit, drop_in):
        with packaged_server(bundle, scratch, env, use_fixture_exchange=True) as app:
            assert bridge(app, "cluster:snapshot", "a" * 48, status=403) is None
            assert find_unit(cluster_rows(app)) is None
            assert find_unit(dashboard(app)) is None
            assert not manager_trace.exists(), "No process discovery before a matching source is configured"
            add_source(app, target, "other-kind", "openai-compatible")
            add_source(app, other_port, "unrelated-llama")
            before = dashboard(app)
            assert [row["id"] for row in before] == BUNDLED and find_unit(before) is None
            assert not trace.exists(), "An arbitrary listener is not a registered user unit"

            add_source(app, target)
            for invalid in ({"pid": other.pid}, {"command": other_argv}, {"reload": "yes"}, {"drops": ""}, {"state": "inactive"}):
                unit(**invalid)
                rows = cluster_rows(app)
                assert [row["id"] for row in rows] == BUNDLED and find_unit(rows) is None, (invalid, rows)
                assert find_unit(dashboard(app)) is None, invalid
                assert not trace.exists(), "No requests are made to an unverified listener"

            unit()
            transient = scratch / "foreign-model"
            transient.touch()
            serving_other_model = find_unit(dashboard(app))
            assert serving_other_model["running"] and not serving_other_model["ready"], serving_other_model
            transient.unlink()
            assert trace.read_text().splitlines() == ["/health", "/v1/models"]
            trace.unlink()

            # Cluster can discover the registered unit first, without opening Settings.
            first_row = find_unit(cluster_rows(app))
            row = find_unit(dashboard(app))
            assert row == {
                "id": SERVER, "name": "Synthetic llama-server",
                "endpoint": f"http://{HOST}:{target}", "detail": UNIT, "sourceId": SOURCE,
                "sourceName": "Synthetic llama-server", "busy": False,
                "role": "A local llama.cpp server started outside Antimatter. Used, but not managed from here.",
                "running": True, "ready": True, "ownership": "external", "pid": local.pid, "startedAt": None,
                "startable": False, "lastExit": None, "logs": [], "statusError": None,
            }, row
            assert first_row == cluster_projection(row), first_row
            add_source(app, target, "alias-llama")
            assert [entry["id"] for entry in dashboard(app)] == [*BUNDLED, SERVER]
            assert bridge(app, "providers:delete", "alias-llama")
            for verb in ("start", "stop", "restart"):
                arguments = [SERVER] if verb == "start" else [SERVER, {"force": True}]
                error = action_error(app, verb, *arguments)
                assert "outside Antimatter" in error, error
                action = {"requestId": str(uuid4()), "serverId": SERVER, "action": verb, "force": verb != "start"}
                assert bridge(app, "cluster:action", OWNER, "local", action, status=422) is None
            assert "not available" in action_error(app, "stop", "engine:unrelated-llama", {"force": True})
            assert local.poll() is None and other.poll() is None

            # An override installed by Engine Profiles changes the config evidence,
            # never where the existing process came from.
            override = drop_in.parent / "zz-antimatter-runtime-profile.conf"
            override.write_text("[Service]\nTimeoutStopSec=15\n")
            override.chmod(0o644)
            unit(drops=f"{drop_in} {override}")
            registered = find_unit(dashboard(app))
            assert registered["ready"] and registered["ownership"] == "external", registered

            # Settings and Cluster share one manager scan while the normal bridge stays responsive.
            original_count = len(manager_trace.read_text().splitlines())
            paused = scratch / "paused"
            show_pending = scratch / "show-pending"
            paused.touch()
            with ThreadPoolExecutor(max_workers=2) as tasks:
                first = tasks.submit(dashboard, app)
                try:
                    deadline = time.monotonic() + 4
                    while not show_pending.exists() and time.monotonic() < deadline:
                        time.sleep(0.02)
                    assert show_pending.is_file()
                    second = tasks.submit(cluster_rows, app)
                    assert bridge(app, "providers:list")
                    time.sleep(0.15)
                    assert not first.done() and not second.done()
                finally:
                    paused.unlink()
                assert find_unit(first.result(timeout=10)) == registered
                assert find_unit(second.result(timeout=12)) == cluster_projection(registered)
            assert len(manager_trace.read_text().splitlines()) == original_count + 3

            # Revoking the window authority while its scan is active blocks delivery.
            show_pending.unlink()
            paused.touch()
            with ThreadPoolExecutor(max_workers=1) as tasks:
                first = tasks.submit(bridge, app, "cluster:snapshot", OWNER, timeout=18, status=403)
                try:
                    deadline = time.monotonic() + 4
                    while not show_pending.exists() and time.monotonic() < deadline:
                        time.sleep(0.02)
                    assert show_pending.is_file()
                    authority = Path(env["ANTIMATTER_FOLDER_EXCHANGE"]) / "window-authority"
                    put_private(authority, b"b" * 48)
                finally:
                    paused.unlink()
                assert first.result(timeout=12) is None
                put_private(authority, OWNER.encode())

            # Changes while data is in flight invalidate even an otherwise healthy unit.
            trace.unlink()
            held = scratch / "paused-recheck"
            waiting = scratch / "recheck-pending"
            held.touch()
            with ThreadPoolExecutor(max_workers=1) as tasks:
                first = tasks.submit(cluster_rows, app)
                try:
                    deadline = time.monotonic() + 4
                    while not waiting.exists() and time.monotonic() < deadline:
                        time.sleep(0.02)
                    assert waiting.is_file(), manager_trace.read_text()
                    assert bridge(app, "providers:delete", SOURCE), "Other bridge actions remain responsive"
                finally:
                    held.unlink()
                assert find_unit(first.result(timeout=10)) is None
            assert action_error(app, "stop", SERVER, {"force": True}) == "That inference server is not available."

            unit(state="inactive", pid=0)
            add_source(app, target)
            assert find_unit(cluster_rows(app)) is None
            assert all(command.split()[1] in {"list-units", "show"} for command in manager_trace.read_text().splitlines())
            assert not (scratch / "forbidden").exists() and not (profile / "engine-profile-captures").exists()
            assert local.poll() is None and other.poll() is None

            if args.browser:
                unit(drops=f"{drop_in} {override}")
                bridge(app, "setup:complete")
                ready = find_unit(cluster_rows(app))
                assert ready and ready["ready"], ready
                with chromium(scratch, args.browser) as debugger:
                    subprocess.run([
                        "node", Path(__file__).with_name("paired_engine_cluster_renderer.mjs"),
                        debugger, f"http://{HOST}:{app}/", "registered-local",
                    ], env=env | {"PATH": os.environ["PATH"], "FIXTURE_OWNER": OWNER}, timeout=45, check=True)


if __name__ == "__main__":
    parser = ArgumentParser(description=__doc__)
    for name in ("package", "compiler", "stdlib", "web"):
        parser.add_argument(f"--{name}", required=True, type=lambda path: Path(path).resolve())
    parser.add_argument("--browser", help="Optional Chromium binary to verify the real Cluster renderer.")
    with TemporaryDirectory(prefix="am-local-inference-units-") as directory:
        verify(parser.parse_args(), Path(directory))
    print("Verified registered llama.cpp inventory for Settings and Cluster, coalesced reads, revocation and guarded actions.")
