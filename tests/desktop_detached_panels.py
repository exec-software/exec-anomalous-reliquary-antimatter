#!/usr/bin/env python3
"""Exercise a packaged native detached panel and the delegated renderer bridge."""

import argparse
import json
import os
from pathlib import Path
import subprocess
import tempfile
import time

from desktop_about_window import windows_named, xprop
from desktop_client_chrome import geometry, mouse
from desktop_window_actions import authority, reject, until
from elf_package import DEFAULT_PACKAGE, bridge, launch, private_env, require_port_closed, unused_port

TITLE = "Antimatter — Tool Window"
MINIMUM = (280, 180)
MAIN_MINIMUM = (640, 480)


def drag_below_minimum(window):
    x, y, width, height = geometry(window)
    # Openbox's Alt+right drag resizes from the pointer's quadrant.
    mouse("mousemove", "--sync", x + width - 34, y + height - 34,
          "keydown", "Alt_L", "mousedown", 3, "sleep", .12,
          "mousemove", "--sync", x + width - 95, y + height - 91, "sleep", .15,
          "mousemove", "--sync", x + 76, y + 76, "sleep", .18, "mouseup", 3, "keyup", "Alt_L")


def panel_authority(directory, panel):
    for path in directory.glob(f"antimatter-elf.*/detached-state-{panel}"):
        return json.loads(path.read_text(encoding="utf-8")).get("authority")
    return None


def window_request(port, command, panel, token, *args):
    receipt = bridge(port, f"detached:{command}", panel, *args, token)
    return until(lambda: bridge(port, "detached:poll", panel, receipt, token), f"{command} {panel}", timeout=25)


def verify(bundle, root):
    port = unused_port()
    env = private_env(root / "native")
    env.update({key: os.environ[key] for key in ("DISPLAY", "XAUTHORITY", "DBUS_SESSION_BUS_ADDRESS") if key in os.environ})
    env.update({"ANTIMATTER_PORT": str(port), "GDK_BACKEND": "x11"})
    temporary = Path(env["TMPDIR"])
    bounds = {"x": 120, "y": 140, "width": 520, "height": 420}
    vitals = "vitals.monitor"
    sources = "core.sources"
    with launch([bundle / "antimatter"], root, env) as (app, log):
        token = until(lambda: authority(temporary), "primary window authority")
        primary = until(lambda: windows_named("Antimatter"), "primary window")[0]
        reject(port, "detached:create", 403, vitals, bounds)
        reject(port, "detached:list", 403, "a" * 48)
        reject(port, "detached:create", 422, "unregistered.panel", bounds, token)
        assert bridge(port, "detached:list", token) == []

        assert window_request(port, "create", vitals, token, bounds) == {"toolWindowId": vitals, "bounds": bounds}
        first = until(lambda: windows_named(TITLE), "native Vitals panel")[0]
        assert geometry(first)[2:] == (520, 420)
        until(lambda: geometry(first)[:2] == (120, 140), "desktop placed the panel at its saved coordinates")
        assert "_NET_WM_STATE_MODAL" not in xprop("-id", first, "_NET_WM_STATE")
        assert primary not in xprop("-id", first, "WM_TRANSIENT_FOR")
        child = until(lambda: panel_authority(temporary, vitals), "Vitals panel authority")
        assert len(child) == 48 and child != token
        reject(port, "detached:ready", 403, token)
        reject(port, "detached:create", 403, sources, bounds, child)
        reject(port, "detached:list", 403, child)
        reject(port, "detached:publish-shell", 403, {}, child)
        assert bridge(port, "detached:ready", child)["toolWindowId"] == vitals
        until(lambda: bridge(port, "detached:ready", child)["shell"], "scoped shell reached Vitals")

        subprocess.run(["xdotool", "windowactivate", "--sync", primary], check=True, timeout=5)
        assert first in windows_named(TITLE)
        assert window_request(port, "create", vitals, token, bounds)["toolWindowId"] == vitals
        assert windows_named(TITLE) == [first]
        until(lambda: first in xprop("-root", "_NET_ACTIVE_WINDOW"), "the existing panel was refocused")

        assert window_request(port, "create", sources, token, bounds)["toolWindowId"] == sources
        second = next(window for window in windows_named(TITLE) if window != first)
        source_token = until(lambda: panel_authority(temporary, sources), "Sources panel authority")
        reject(port, "detached:close", 403, sources, child)
        reject(port, "detached:focus", 403, vitals, source_token)
        reject(port, "detached:action", 422, {"type": "openPage", "page": "settings"}, source_token)
        request = {"type": "openModelLibrary", "request": {"title": "Native detached fixture"}}
        action_id = bridge(port, "detached:action", request, source_token)
        assert {"requestId": action_id, "action": request} in bridge(port, "detached:main-state", token)["actions"]
        assert bridge(port, "detached:action-result", action_id, child) == {"done": True, "choice": None}
        choice = {"providerId": "fixture-provider", "modelId": "fixture-model"}
        assert bridge(port, "detached:resolve-action", action_id, choice, token) is None
        assert bridge(port, "detached:action-result", action_id, source_token) == {"done": True, "choice": choice}
        assert window_request(port, "close", sources, token)["toolWindowId"] == sources
        until(lambda: second not in windows_named(TITLE), "Sources closed")
        reject(port, "detached:ready", 403, source_token)

        # Exercise the stock detached React window's Dock button via native pointer input.
        assert window_request(port, "focus", vitals, token)["toolWindowId"] == vitals
        drag_below_minimum(first)
        until(lambda: geometry(first)[2:] == MINIMUM, "the native panel reached its 280 × 180 resize floor")
        subprocess.run(["wmctrl", "-ir", first, "-e", "0,320,205,580,430"], check=True, timeout=5)
        until(lambda: geometry(first)[2:] == (580, 430), "window manager moved and resized the panel")
        moved = dict(zip(("x", "y", "width", "height"), geometry(first)))
        until(lambda: {"toolWindowId": vitals, "bounds": moved, "kind": "opened"} in bridge(port, "detached:main-state", token)["windows"],
              "new native bounds reached the primary renderer")
        time.sleep(.5)
        x, y, width, _ = geometry(first)
        subprocess.run(["xdotool", "mousemove", "--sync", str(x + width - 46), str(y + 15), "click", "1"], check=True, timeout=5)
        until(lambda: first not in windows_named(TITLE), "Dock closed the native panel")
        assert {"toolWindowId": vitals, "bounds": moved, "kind": "docked"} in bridge(port, "detached:main-state", token)["windows"]
        reject(port, "detached:ready", 403, child)
        assert window_request(port, "create", vitals, token, moved)["bounds"] == moved
        reopened = until(lambda: windows_named(TITLE), "Vitals reopened")[0]
        assert reopened != first
        until(lambda: geometry(reopened) == tuple(moved.values()), "native panel restored its moved position and size")
        assert panel_authority(temporary, vitals) != child
        subprocess.run(["xdotool", "windowactivate", "--sync", reopened, "key", "alt+F4"], check=True, timeout=5)
        until(lambda: not windows_named(TITLE), "native OS close")
        assert bridge(port, "detached:list", token) == []

        tiny = {"x": 99000, "y": 99000, "width": 1, "height": 1}
        restored = window_request(port, "create", vitals, token, tiny)
        assert restored["toolWindowId"] == vitals
        assert (restored["bounds"]["width"], restored["bounds"]["height"]) == MINIMUM
        restored_window = until(lambda: windows_named(TITLE), "native panel opened with its clamped dimensions")[0]
        area_x, area_y, area_width, area_height = map(int, xprop("-root", "_NET_WORKAREA").split("=", 1)[1].split(",")[:4])

        def reachable_panel():
            x, y, width, height = geometry(restored_window)
            return ((width, height) == MINIMUM and area_x <= x <= area_x + area_width - width
                    and area_y <= y <= area_y + area_height - height)

        until(reachable_panel, "a tiny rectangle from an old display was restored inside the current screen")
        mouse("windowactivate", "--sync", primary)
        drag_below_minimum(primary)
        until(lambda: geometry(primary)[2:] == MAIN_MINIMUM, "the main window reached its 640 × 480 resize floor")
        assert bridge(port, "desktop:window-action", "close", token)["platform"] == "linux"
        result = app.wait(timeout=15)
        assert result == 0, (result, log.read().decode(errors="replace"))
        until(lambda: not windows_named(TITLE), "primary shutdown cleaned detached windows")
    require_port_closed(port)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--package", type=Path, default=DEFAULT_PACKAGE)
    parser.add_argument("--window-manager", type=Path, required=True)
    args = parser.parse_args()
    if not os.environ.get("DISPLAY") or not os.environ.get("DBUS_SESSION_BUS_ADDRESS"):
        parser.error("Run on an isolated X11 display with a private D-Bus session.")
    with tempfile.TemporaryDirectory(prefix="antimatter-detached-") as directory:
        root = Path(directory)
        env = private_env(root / "manager")
        for key in ("DISPLAY", "XAUTHORITY", "DBUS_SESSION_BUS_ADDRESS", "LD_LIBRARY_PATH", "XDG_DATA_DIRS"):
            if key in os.environ:
                env[key] = os.environ[key]
        manager = subprocess.Popen([args.window_manager], env=env, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
        try:
            until(lambda: "window id" in xprop("-root", "_NET_SUPPORTING_WM_CHECK"), "X11 window manager")
            verify(args.package.resolve(), root)
        finally:
            manager.terminate()
            manager.wait(timeout=5)
    print("Native detached Vitals/Sources, private shell and model action, refocus, Dock, OS close, and shutdown passed.")


if __name__ == "__main__":
    main()
