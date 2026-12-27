#!/usr/bin/env python3
"""Exercise the WebView title bars with native pointer input."""

import argparse
import os
import re
import subprocess
import tempfile
import time
from pathlib import Path

from desktop_about_window import scoped_authority, windows_named, xprop
from desktop_window_actions import authority, until
from dimension_settings import SELECT
from elf_package import DEFAULT_PACKAGE, bridge, launch, private_env, require_port_closed, unused_port
from movie_media import private_dir, put_private


def geometry(window):
    result = subprocess.check_output(["xwininfo", "-id", window], text=True)
    return tuple(int(re.search(pattern, result)[1]) for pattern in (
        r"Absolute upper-left X:\s+(-?\d+)", r"Absolute upper-left Y:\s+(-?\d+)",
        r"Width:\s+(\d+)", r"Height:\s+(\d+)",
    ))


def mouse(*arguments):
    subprocess.run(["xdotool", *map(str, arguments)], check=True, timeout=5)


def drag(origin, delta):
    x, y = origin
    dx, dy = delta
    mouse("mousemove", "--sync", x, y, "mousedown", 1, "sleep", .08,
          "mousemove", "--sync", x + dx // 3, y + dy // 3, "sleep", .16,
          "mousemove", "--sync", x + dx, y + dy, "sleep", .10, "mouseup", 1)


def double_click(x, y):
    mouse("mousemove", "--sync", x, y, "click", "--repeat", 2, "--delay", 95, 1)


def check_changed(window, previous, fields, label):
    def changed():
        current = geometry(window)
        return current if all(abs(current[field] - previous[field]) >= 20 for field in fields) else None

    return until(changed, label, timeout=4)


def native_environment(root, port):
    env = private_env(root / "native")
    env.update({key: os.environ[key] for key in ("DISPLAY", "XAUTHORITY", "DBUS_SESSION_BUS_ADDRESS") if key in os.environ})
    return env | {"ANTIMATTER_PORT": str(port), "GDK_BACKEND": "x11", "ANTIMATTER_STATE_DIR": str(root / "profile")}


def verify_system_chrome(bundle, root):
    port = unused_port()
    env = native_environment(root, port)
    with launch([bundle / "antimatter"], root, env) as (app, _):
        token = until(lambda: authority(Path(env["TMPDIR"])), "native window authority", timeout=90)
        until(lambda: bridge(port, "desktop:window-state", token).get("windowActions"), "system window state", timeout=30)
        assert bridge(port, "desktop:get")["windowStyle"] == "native"
        main = until(lambda: windows_named("Antimatter"), "system-decorated main window")[0]
        def system_frame():
            extents = xprop("-id", main, "_NET_FRAME_EXTENTS").partition("=")[2]
            return bool(extents) and any(int(inset) > 0 for inset in extents.split(","))
        until(system_frame, "the window manager supplied the system frame")
        assert not bridge(port, "desktop:window-state", token)["customChrome"]
        assert not bridge(port, "setup:complete")["showOnStartup"]
        assert bridge(port, "desktop:update", {"windowStyle": "custom"}, token)["windowStyle"] == "custom"
        assert not bridge(port, "desktop:window-state", token)["customChrome"]
        bridge(port, "desktop:window-action", "close", token)
        assert app.wait(timeout=12) == 0
    require_port_closed(port)


def verify(bundle, root, with_manager, surface="lambda"):
    port = unused_port()
    env = native_environment(root, port)
    temporary = Path(env["TMPDIR"])
    with launch([bundle / "antimatter"], root, env) as (app, log):
        token = until(lambda: authority(temporary), "native window authority", timeout=90)
        observe = lambda: bridge(port, "desktop:window-state", token)
        perform = lambda action: bridge(port, "desktop:window-action", action, token)
        def observed_controls():
            state = observe()
            return state if state.get("windowActions") and state["customChrome"] == with_manager else None

        state = until(observed_controls, f"{surface} native window state", timeout=30)
        assert state["customChrome"] == with_manager, state
        assert bridge(port, "surface:get") == surface
        if with_manager:
            assert not bridge(port, "setup:get")["showOnStartup"]
            # The default Desk has a bar card. Its window grip sits immediately
            # left of four 24px buttons in the top right. Classic has a title strip.
            def grip(width):
                return width - 118 if surface == "lambda" else 70
            maximize_inset = 40 if surface == "lambda" else 56
            main = until(lambda: windows_named("Antimatter"), "native frameless main window")[0]
            subprocess.run(["wmctrl", "-ir", main, "-e", "0,140,100,-1,-1"], check=True, timeout=5)
            until(lambda: geometry(main)[:2] == (140, 100), "controlled starting position")
            x, y, width, height = before = geometry(main)
            drag((x + grip(width), y + 17), (95, 65))
            moved = check_changed(main, before, (0, 1), f"{surface} title grip did not move the window")
            assert moved[2:] == before[2:], (before, moved)

            x, y, width, height = moved
            drag((x + width - 2, y + height // 2), (100, 0))
            resized = check_changed(main, moved, (2,), "side edge did not resize the window")
            assert resized[3] == height, resized
            x, y, width, height = resized
            drag((x + width - 2, y + height - 2), (85, 75))
            normal = check_changed(main, resized, (2, 3), "corner did not resize both axes")
            assert normal[0:2] == resized[0:2], (resized, normal)

            # Geometry settles in X11 before WebKit paints its resized viewport.
            time.sleep(1)
            x, y, width, height = normal
            drag((x + width - maximize_inset, y + 17), (-95, 65))
            assert geometry(main) == normal and not observe()["maximized"], "a no-drag control moved the window"
            mouse("mousemove", "--sync", x + width - maximize_inset, y + 17, "click", 1)
            until(lambda: observe()["maximized"], "the no-drag maximize button did not receive the click")
            xmax, ymax, maxwidth, maxheight = maximized = geometry(main)
            drag((xmax + maxwidth - 2, ymax + maxheight // 2), (-80, 0))
            assert geometry(main) == maximized and observe()["maximized"], "maximized window resized at its edge"
            time.sleep(1)
            double_click(xmax + grip(maxwidth), ymax + 17)
            until(lambda: not observe()["maximized"], "double-click did not restore the window")
            x, y, width, height = until(lambda: geometry(main) if geometry(main)[2:] == normal[2:] else None,
                                       "restored geometry")
            time.sleep(1)
            double_click(x + grip(width), y + 17)
            until(lambda: observe()["maximized"], "double-click did not maximize the window")
            assert not perform("toggle-maximize")["maximized"]

            assert perform("toggle-fullscreen")["fullscreen"]
            time.sleep(.25)
            x, y, width, _ = fullscreen = geometry(main)
            drag((x + grip(width), y + 17), (95, 65))
            assert observe()["fullscreen"] and geometry(main) == fullscreen, "fullscreen title bar received a native drag"
            assert not perform("toggle-fullscreen")["fullscreen"]

            assert bridge(port, "about:open", token, timeout=23) is True
            about = until(lambda: windows_named("About Antimatter"), "About modal")[0]
            until(lambda: "0, 0, 0, 0" in xprop("-id", about, "_NET_FRAME_EXTENTS"), "About client frame")
            x, y, width, height = modal = geometry(about)
            time.sleep(.25)
            drag((x + 70, y + 17), (95, 65))
            moved = check_changed(about, modal, (0, 1), "About title bar did not move its modal")
            assert moved[2:] == (600, 500)
            x, y, width, height = moved
            drag((x + width - 2, y + height - 2), (85, 75))
            assert geometry(about) == moved, "fixed About modal could resize"
            double_click(x + 70, y + 17)
            assert "_NET_WM_STATE_MAXIMIZED" not in xprop("-id", about, "_NET_WM_STATE")
            assert bridge(port, "about:open", token) is True
            assert windows_named("About Antimatter") == [about]
            assert scoped_authority(temporary) and about in xprop("-root", "_NET_ACTIVE_WINDOW")
            mouse("mousemove", "--sync", x + width - 21, y + 17, "click", 1)
            until(lambda: not windows_named("About Antimatter"), "About title strip close button did not receive the click")
            if surface == "lambda":
                assert bridge(port, SELECT, token, {"surface": "legacy"}) == "legacy"

        assert perform("close")["platform"] == "linux"
        result = app.wait(timeout=12)
        assert result == 0, (result, log.read().decode(errors="replace"))
    require_port_closed(port)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--package", type=Path, default=DEFAULT_PACKAGE)
    surface = parser.add_mutually_exclusive_group(required=True)
    surface.add_argument("--window-manager", type=Path, help="Run this X11 window manager on the isolated test display")
    surface.add_argument("--fallback", action="store_true", help="Use an isolated X11 display without a window manager")
    options = parser.parse_args()
    if not os.environ.get("DISPLAY"):
        parser.error("Run on an isolated X11 display.")
    with tempfile.TemporaryDirectory(prefix="antimatter-desktop-chrome-") as directory:
        root = Path(directory)
        if options.fallback:
            assert "window id" not in xprop("-root", "_NET_SUPPORTING_WM_CHECK")
            put_private(private_dir(root / "profile") / "desktop.json", b'{"version":1,"windowStyle":"custom"}')
            verify(options.package.resolve(), root, False)
        else:
            env = private_env(root / "manager")
            for key in ("DISPLAY", "XAUTHORITY", "DBUS_SESSION_BUS_ADDRESS", "LD_LIBRARY_PATH", "XDG_DATA_DIRS"):
                if key in os.environ:
                    env[key] = os.environ[key]
            manager = subprocess.Popen([options.window_manager], env=env, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
            try:
                until(lambda: "_NET_WM_MOVERESIZE" in xprop("-root", "_NET_SUPPORTED"), "native move/resize window manager")
                verify_system_chrome(options.package.resolve(), root)
                verify(options.package.resolve(), root, True)
                verify(options.package.resolve(), root, True, "legacy")
            finally:
                manager.terminate()
                manager.wait(timeout=5)
    print("Passed the X11 fallback check." if options.fallback else
          "Passed Lambda grip, classic and About drag, full-screen state, edge/corner resize, double-click and no-drag controls.")


if __name__ == "__main__":
    main()
