#!/usr/bin/env python3
"""Verify both window titles and profile isolation on the same private X11 display."""

import argparse
from contextlib import ExitStack
from hashlib import sha256
import json
import os
from pathlib import Path
import shutil
import subprocess
import sys
import tempfile
import time

from elf_package import bridge, launch, private_env, unused_port


def visible(title):
    return subprocess.run(
        ["xdotool", "search", "--onlyvisible", "--name", f"^{title}$"],
        capture_output=True, timeout=5,
    ).returncode == 0


def check(pair, capture=None):
    titles = {"linux": "Antimatter", "anomalous": "Antimatter — a2e"}
    with tempfile.TemporaryDirectory(prefix="am-pair-") as tmp, ExitStack() as stack:
        root = Path(tmp)
        # Both programs see the same private home. Neither receives an explicit
        # instance name or state directory. Only the ports are randomized.
        env = private_env(root)
        env.update({key: os.environ[key] for key in ("DISPLAY", "DBUS_SESSION_BUS_ADDRESS", "XAUTHORITY")})
        trace = root / "delivery.jsonl"
        env.update(GDK_BACKEND="x11", A2E_TRACE=str(trace))
        if capture:
            from unittest.mock import patch
            from a2e_capture import ComparisonScreen
            stack.enter_context(patch.dict(os.environ, env | {"PATH": os.environ["PATH"]}, clear=True))
            screen = ComparisonScreen()
            stack.callback(screen.background.destroy)
        ports = {}
        for index, (target, title) in enumerate(titles.items()):
            ports[target] = unused_port()
            settings = env | {"ANTIMATTER_PORT": str(ports[target])}
            app, _ = stack.enter_context(launch([pair / target / "antimatter"], root, settings))
            deadline = time.monotonic() + 60
            while not visible(title):
                if app.poll() is not None or time.monotonic() > deadline:
                    raise AssertionError(f"Expected a visible {title} window, exit code {app.poll()}")
                time.sleep(.2)
            if capture:
                screen.position(index, title)
                assert bridge(ports[target], "setup:get")["showOnStartup"] is True
        assert all(visible(title) for title in titles.values())
        data = Path(env["XDG_DATA_HOME"])
        assert all((data / name).is_dir() for name in ("antimatter-next", "antimatter-next-a2e"))
        admitted, server, desktop, address = map(json.loads, trace.read_text().splitlines())
        assert admitted["event"] == "reliquary.admitted"
        assert admitted["sha256"] == sha256((pair / "anomalous/antimatter-next.re").read_bytes()).hexdigest()
        assert [server["role"], desktop["role"]] == ["server", "desktop"]
        assert all(row["event"] == "anpg.delivered" for row in (server, desktop))
        assert address["event"] == "nil.executed" and address["execution"] == "anpg-native-nil"
        assert address["role"] == "desktop" and address["sha256"] == desktop["sha256"]
        assert address["function"] == "antimatter__about_host__trusted_desktop_address"
        if capture:
            screen.capture(capture, admitted["sha256"])
        assert bridge(ports["linux"], "setup:complete")["showOnStartup"] is False
        assert bridge(ports["anomalous"], "setup:get")["showOnStartup"] is True
        print("Both Antimatter and Antimatter — a2e are visible, with separate profiles and settings.")


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("pair", type=Path, nargs="?", default=Path(__file__).resolve().parents[1] / "artifacts/current")
    parser.add_argument("--private-display", action="store_true", help=argparse.SUPPRESS)
    parser.add_argument("--capture", type=Path, help="Save a new side-by-side PNG and pixel comparison JSON")
    args = parser.parse_args()
    if not __debug__:
        parser.error("Python assertions must be enabled")
    if args.capture:
        if args.capture.suffix != ".png" or not args.capture.parent.is_dir():
            parser.error("Choose a .png in an existing directory")
        if any(os.path.lexists(path) for path in (args.capture, args.capture.with_suffix(".json"))):
            parser.error("Choose unused .png and .json output paths")
    if args.private_display:
        check(args.pair.resolve(strict=True), args.capture)
    else:
        for command in ("dbus-run-session", "xvfb-run", "xdotool"):
            if not shutil.which(command):
                parser.error(f"Missing {command}")
        display, options = [], []
        if args.capture:
            from a2e_capture import SCREEN
            display = ["-s", f"-screen 0 {SCREEN[0]}x{SCREEN[1]}x24 -nolisten tcp"]
            options = ["--capture", args.capture.absolute()]
        sys.exit(subprocess.call(["dbus-run-session", "--", "xvfb-run", "-a", *display,
                                  sys.executable, __file__, "--private-display", args.pair, *options]))
