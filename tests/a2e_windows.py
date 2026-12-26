#!/usr/bin/env python3
"""Verify both window titles and profile isolation on the same private X11 display."""

import argparse
from contextlib import ExitStack
from hashlib import sha256
import json
import os
from pathlib import Path
import secrets
import shutil
import subprocess
import sys
import tempfile
import time

from a2e_desktop import (PAIRED_TIMEOUT, check_guest_window, check_paired_server, check_smoke_server,
                         paired_available, reference_bridge)
from elf_package import bridge, launch, private_env, request, unused_port


def visible(title):
    return subprocess.run(
        ["xdotool", "search", "--onlyvisible", "--name", f"^{title}$"],
        capture_output=True, timeout=5,
    ).returncode == 0


def capture_guest(pair, root, env, screen, output, scenario):
    # Use a named Linux reference so the smoke window can keep its real title.
    paired = scenario == "paired"
    bundle = pair / "anomalous"
    if paired and not paired_available(bundle):
        raise AssertionError("Paired capture requires the Linux interpreter and A2E delivery loader")
    port = unused_port()
    settings = env | {"ANTIMATTER_PORT": str(port), "ANTIMATTER_INSTANCE": "reference"}
    if paired:
        settings["ANTIMATTER_READY_TOKEN"] = secrets.token_hex(16)
    with launch([pair / "linux/antimatter"], root, settings) as (linux, _):
        deadline = time.monotonic() + 105
        if paired:
            # Read the defaults while the Linux desktop is starting. Once it
            # mounts, it can persist a new layout with generated IDs and times.
            while True:
                assert linux.poll() is None and time.monotonic() < deadline, "Linux server unavailable"
                try:
                    answer = request(port, "GET", "/healthz")
                    break
                except ConnectionRefusedError:
                    time.sleep(.05)
            assert answer == (200, settings["ANTIMATTER_READY_TOKEN"].encode()), answer
            replies = reference_bridge(port)
        while not visible("Antimatter — reference"):
            assert linux.poll() is None and time.monotonic() < deadline, "Linux window unavailable"
            time.sleep(.1)
        screen.position(0, "Antimatter — reference")
        setup = replies["setup:get"]["value"] if paired else bridge(port, "setup:get")
        assert setup["showOnStartup"] is True
        screen.settle(3)
        image = bundle / "antimatter-next.re"
        start_ms = time.monotonic_ns() // 1_000_000
        capture_env = env | {"A2E_CAPTURE_FRAME": "1"}
        with launch([bundle / "a2e", "probe", image, "desktop", scenario], root, capture_env) as (guest, log):
            deadline = time.monotonic() + (PAIRED_TIMEOUT if paired else 35)
            while not visible("Antimatter"):
                assert guest.poll() is None and time.monotonic() < deadline, "Guest closed before capture"
                time.sleep(.015)
            screen.position(1, "Antimatter")
            # During capture the provider pumps pending paints on close. Keep
            # the last complete live frame without modifying either page.
            frame = None
            while guest.poll() is None and time.monotonic() < deadline:
                candidate = screen.frame()
                if not visible("Antimatter"):
                    break
                frame = candidate
                time.sleep(.025)
            assert guest.wait(timeout=15) == 0 and frame is not None, "Missing guest desktop frame"
            end_ms = time.monotonic_ns() // 1_000_000
            log.seek(0)
            event = json.loads(log.read())
            assert event["execution"] == "anpg-native-nil" and event["role"] == "desktop"
            assert event["event"] == "linux.probe" and event["scenario"] == scenario
            assert event["reliquary_sha256"] == sha256(image.read_bytes()).hexdigest()
            assert event["sha256"] == sha256((pair / "linux/share/antimatter/desktop.nil").read_bytes()).hexdigest()
            if paired:
                address = check_paired_server(event, pair / "linux", replies)
            else:
                address = check_smoke_server(event, pair / "linux", {"setup": setup})
            check_guest_window(event, address, start_ms, end_ms)
            assert linux.poll() is None and visible("Antimatter — reference")
            screen.capture(output, event["reliquary_sha256"], frame)
            with output.with_suffix(".receipt.json").open("x", encoding="utf-8") as stream:
                json.dump(event, stream, indent=2)
                stream.write("\n")


def check(pair, capture=None, *, guest=None):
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
            screen = ComparisonScreen(guest=guest)
            stack.callback(screen.background.destroy)
            if guest:
                return capture_guest(pair, root, env, screen, capture, guest)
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
    mode = parser.add_mutually_exclusive_group()
    mode.add_argument("--guest-smoke", dest="guest", action="store_const", const="smoke",
                      help="Capture the guest desktop with its setup-only controller beside Linux")
    mode.add_argument("--guest-paired", dest="guest", action="store_const", const="paired",
                      help="Capture the guest desktop using the signed server edition on the Linux interpreter")
    args = parser.parse_args()
    if not __debug__:
        parser.error("Python assertions must be enabled")
    if args.guest and not args.capture:
        parser.error(f"--guest-{args.guest} requires --capture")
    if args.capture:
        if args.capture.suffix != ".png" or not args.capture.parent.is_dir():
            parser.error("Choose a .png in an existing directory")
        targets = [args.capture, args.capture.with_suffix(".json")]
        if args.guest:
            targets.append(args.capture.with_suffix(".receipt.json"))
        if any(os.path.lexists(path) for path in targets):
            parser.error("Choose unused capture and receipt paths")
    if args.private_display:
        check(args.pair.resolve(strict=True), args.capture, guest=args.guest)
    else:
        if os.environ.get("X11_TEST_BIN"):
            os.environ["PATH"] = os.environ["X11_TEST_BIN"] + ":" + os.environ["PATH"]
        for command in ("dbus-run-session", "xvfb-run", "xdotool"):
            if not shutil.which(command):
                parser.error(f"Missing {command}")
        display, options = [], []
        if args.capture:
            from a2e_capture import SCREEN
            display = ["-s", f"-screen 0 {SCREEN[0]}x{SCREEN[1]}x24 -nolisten tcp"]
            options = ["--capture", args.capture.absolute()]
            if args.guest:
                options.append(f"--guest-{args.guest}")
        sys.exit(subprocess.call(["dbus-run-session", "--", "xvfb-run", "-a", *display,
                                  sys.executable, __file__, "--private-display", args.pair, *options]))
