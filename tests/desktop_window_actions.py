#!/usr/bin/env python3
"""Exercise an ELF app and its real window manager from the loopback bridge."""

import argparse
import json
import os
from pathlib import Path
import subprocess
import tempfile
import time

from elf_package import DEFAULT_PACKAGE, bridge, launch, private_env, request, require_port_closed, unused_port


def until(condition, description, timeout=12):
    deadline = time.monotonic() + timeout
    while time.monotonic() < deadline:
        try:
            result = condition()
            if result:
                return result
        except OSError:
            pass
        time.sleep(0.075)
    raise AssertionError(description)


def reject(port, channel, expected, *args):
    status, body = request(port, "POST", "/api/bridge",
                           headers={"Origin": f"http://127.0.0.1:{port}", "Content-Type": "application/json"},
                           body=json.dumps({"channel": channel, "args": args}))
    assert status == expected and not json.loads(body)["ok"], (status, body)


def authority(tmp):
    for path in tmp.glob("antimatter-elf.*/window-authority"):
        return path.read_text(encoding="ascii")
    return None


def verify(bundle, root, require_top):
    port = unused_port()
    env = private_env(root / "native")
    env.update({name: os.environ[name] for name in ("DISPLAY", "XAUTHORITY", "DBUS_SESSION_BUS_ADDRESS") if name in os.environ})
    env.update({"ANTIMATTER_PORT": str(port), "GDK_BACKEND": "x11"})
    with launch([bundle / "antimatter"], root, env) as (app, log):
        token = until(lambda: authority(Path(env["TMPDIR"])), "native window authority")
        assert len(token) == 48
        state = bridge(port, "desktop:window-state")
        assert not state["customChrome"] and "windowActions" not in state, state
        reject(port, "desktop:window-action", 403, "close")
        reject(port, "desktop:window-action", 403, "close", "a" * 48)
        reject(port, "desktop:window-action", 400, "unavailable", token)
        reject(port, "desktop:update", 403, {"alwaysOnTop": True}, "a" * 48)

        observe = lambda: bridge(port, "desktop:window-state", token)
        perform = lambda action: bridge(port, "desktop:window-action", action, token)
        def supported_window():
            state = observe()
            return state if state.get("windowActions") else None

        observed = until(supported_window, "observed window controls")
        actions = observed["windowActions"]
        assert {"minimize", "toggle-maximize", "toggle-fullscreen", "close"} <= set(actions)
        assert observed["platform"] == "linux" and isinstance(observed["customChrome"], bool)
        assert perform("toggle-maximize")["maximized"] and observe()["maximized"]
        assert not perform("toggle-maximize")["maximized"]
        assert perform("toggle-fullscreen")["fullscreen"] and observe()["fullscreen"]
        assert not perform("toggle-fullscreen")["fullscreen"]

        if "toggle-always-on-top" in actions:
            prefs = bridge(port, "desktop:update", {"alwaysOnTop": True}, token)
            assert prefs["alwaysOnTop"]
            until(lambda: observe()["alwaysOnTop"], "desktop preference applied by window manager")
            assert not perform("toggle-always-on-top")["alwaysOnTop"]
            assert not bridge(port, "desktop:get")["alwaysOnTop"]
        else:
            assert not require_top, actions
            reject(port, "desktop:window-action", 422, "toggle-always-on-top", token)

        assert perform("minimize")["minimized"]
        assert perform("close")["minimized"]
        result = app.wait(timeout=12)
        assert result == 0, (result, log.read().decode(errors="replace"))
    require_port_closed(port)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--package", type=Path, default=DEFAULT_PACKAGE)
    parser.add_argument("--window-manager", type=Path, help="Start this X11 window manager inside the test display")
    parser.add_argument("--require-always-on-top", action="store_true")
    options = parser.parse_args()
    if not os.environ.get("DISPLAY"):
        parser.error("Run on an X11 display with a window manager.")
    bundle = options.package.resolve()
    with tempfile.TemporaryDirectory(prefix="antimatter-desktop-window-") as scratch:
        root = Path(scratch)
        manager = None
        if options.window_manager:
            manager_env = private_env(root / "manager")
            for name in ("DISPLAY", "XAUTHORITY", "DBUS_SESSION_BUS_ADDRESS", "LD_LIBRARY_PATH", "XDG_DATA_DIRS"):
                if name in os.environ:
                    manager_env[name] = os.environ[name]
            manager = subprocess.Popen([options.window_manager], env=manager_env,
                                       stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
        try:
            if manager:
                until(lambda: subprocess.run(["xprop", "-root", "_NET_SUPPORTING_WM_CHECK"],
                      check=False, capture_output=True, text=True).stdout.find("window id") >= 0, "X11 window manager")
            verify(bundle, root, options.require_always_on_top)
        finally:
            if manager:
                manager.terminate()
                manager.wait(timeout=5)
    print("Native window state and controls passed on the packaged ELF app.")


if __name__ == "__main__":
    main()
