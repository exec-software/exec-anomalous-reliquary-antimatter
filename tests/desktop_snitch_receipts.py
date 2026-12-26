#!/usr/bin/env python3
"""Verify native display of synthetic Snitch receipts from a private profile."""

import argparse
import os
from pathlib import Path
import shutil
import subprocess
from tempfile import TemporaryDirectory

from desktop_about_window import xprop
from desktop_snitch_queue import click, dismiss, open_detail, quit_app
from desktop_snitch_records import copy_contains
from desktop_snitch_writes import document
from desktop_window_actions import authority, reject, until
from elf_package import bridge, launch, packaged_server, private_env, unused_port
from snitch_pipeline_receipts import Fixture


def verify(bundle, root, interpreter, program):
    port = unused_port()
    env = private_env(root / "native")
    env.update({key: os.environ[key] for key in ("DISPLAY", "XAUTHORITY", "DBUS_SESSION_BUS_ADDRESS") if key in os.environ})
    env.update({"ANTIMATTER_PORT": str(port), "GDK_BACKEND": "x11"})
    exchange = Path(env["TMPDIR"])
    profile = Path(env["XDG_DATA_HOME"]) / "antimatter-next"
    workspace = root / "workspace"
    workspace.mkdir()
    fixture = Fixture(interpreter, program, profile, workspace)
    with packaged_server(bundle, root, env) as setup_port:
        assert not bridge(setup_port, "setup:complete")["showOnStartup"]
    fixture.invoke("admit", workspace)
    item = fixture.add()
    fixture.invoke("queue", "issue", item)

    def observe(port, main, label):
        window, child, _, _ = open_detail(port, main, exchange)
        until(lambda: copy_contains(label), f"native detail shows {label}")
        dismiss(port, main, child, window)

    with launch([bundle / "antimatter"], root, env) as (app, _):
        main = until(lambda: authority(exchange), "trusted desktop authority")
        observe(port, main, "Queued locally.")
        revision = document(port, main)["revision"]
        reject(port, "snitch:local-update", 422, "issue", item, revision, {"pipeline_next_receipt": "a" * 64}, main)
        reject(port, "snitch:local-update", 422, "issue", item, revision, {"pipeline_next_fix": "forged"}, main)
        reject(port, "snitch:local-pipeline", 422, "issue", item, revision, "fix-completed", main)
        assert document(port, main)["revision"] == revision
        worker = document(port, main)["workerGeneration"]
        run = fixture.begin(item, worker=worker)
        observe(port, main, "Waiting for the fix result.")
        active = document(port, main)
        reject(port, "snitch:local-pipeline", 422, "issue", item, active["revision"], "stop", main)
        assert bridge(port, "orchestrator:snapshot")["running"] == []
        quit_app(app, port, main)

    def stop_interrupted(port, main, previous, outcome):
        current = document(port, main)
        worker = current["workerGeneration"]
        assert previous.worker != worker
        assert fixture.settle(item, previous, outcome, worker=worker, status=1).endswith("interrupted worker.")
        assert document(port, main)["revision"] == current["revision"]
        window, child, x, y = open_detail(port, main, exchange)
        until(lambda: copy_contains("The previous run was interrupted."), "native detail identifies the interrupted worker")
        reject(port, "snitch:local-pipeline", 403, "issue", item, current["revision"], "stop", "f" * 48)
        click(x + 34, y + (176 if previous.stage == "qa" else 149))
        until(lambda: copy_contains("Interrupted run stopped."), "native Stop retires the stale claim")
        stopped = document(port, main)
        assert "status: open" in stopped["source"] and "pipeline: idle" in stopped["source"]
        assert "pipeline_next_receipt" not in stopped["source"] and "pipeline_next_worker" not in stopped["source"]
        assert stopped["source"].split("\n---\n", 1)[1] == current["source"].split("\n---\n", 1)[1]
        assert bridge(port, "orchestrator:snapshot")["running"] == []
        dismiss(port, main, child, window)
        bridge(port, "snitch:local-pipeline", "issue", item, stopped["revision"], "queue", main)
        return worker

    with launch([bundle / "antimatter"], root, env) as (app, _):
        main = until(lambda: authority(exchange), "trusted desktop authority after restart")
        worker = stop_interrupted(port, main, run, "fix-completed")
        replacement = fixture.begin(item, worker=worker)
        fixture.fix(item, replacement)
        observe(port, main, "Waiting for a QA run.")
        assert 'pipeline_next_fix: {"path":"approved.txt"' in document(port, main)["source"]
        qa = fixture.begin(item, worker=worker)
        observe(port, main, "Waiting for the QA result.")
        quit_app(app, port, main)

    with launch([bundle / "antimatter"], root, env) as (app, _):
        main = until(lambda: authority(exchange), "trusted desktop authority after QA restart")
        worker = stop_interrupted(port, main, qa, "qa-passed")
        replacement = fixture.begin(item, worker=worker)
        fixture.fix(item, replacement)
        review = fixture.begin(item, worker=worker)
        fixture.settle(item, review, "qa-passed")
        assert "pipeline: verified" in document(port, main)["source"]
        window, child, _, _ = open_detail(port, main, exchange, only_open=False)
        until(lambda: copy_contains("QA passed."), "native detail shows the current synthetic QA result")
        dismiss(port, main, child, window)
        quit_app(app, port, main)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--package", type=Path, required=True)
    parser.add_argument("--interpreter", type=Path, required=True)
    parser.add_argument("--program", type=Path, required=True)
    parser.add_argument("--window-manager", type=Path, required=True)
    args = parser.parse_args()
    if not os.environ.get("DISPLAY") or not os.environ.get("DBUS_SESSION_BUS_ADDRESS"):
        parser.error("Run on an isolated X11 display with a private D-Bus session.")
    with TemporaryDirectory(prefix="antimatter-snitch-receipts-") as temp:
        root = Path(temp)
        env = private_env(root / "manager")
        for key in ("DISPLAY", "XAUTHORITY", "DBUS_SESSION_BUS_ADDRESS", "LD_LIBRARY_PATH", "XDG_DATA_DIRS"):
            if key in os.environ:
                env[key] = os.environ[key]
        manager = subprocess.Popen([args.window_manager], env=env, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
        try:
            until(lambda: "window id" in xprop("-root", "_NET_SUPPORTING_WM_CHECK"), "X11 window manager")
            bundle = root / "Relocated Antimatter"
            shutil.copytree(args.package.resolve(), bundle, symlinks=True)
            verify(bundle, root, args.interpreter.resolve(), args.program.resolve())
        finally:
            manager.terminate()
            manager.wait(timeout=5)
    print("Native Snitch stopped interrupted Fix and QA claims across restarts and accepted only a current synthetic result.")


if __name__ == "__main__":
    main()
