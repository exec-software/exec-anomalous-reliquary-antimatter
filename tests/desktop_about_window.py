#!/usr/bin/env python3
"""Exercise the About surface, scoped authorization, and native X11 lifecycle."""

import argparse
from pathlib import Path
import os
import re
import subprocess
import tempfile

from desktop_window_actions import authority, reject, until
from elf_package import DEFAULT_PACKAGE, bridge, launch, private_env, request, require_port_closed, unused_port


def xprop(*args):
    return subprocess.run(["xprop", *args], check=False, capture_output=True, text=True).stdout


def windows_named(title):
    clients = xprop("-root", "_NET_CLIENT_LIST")
    return [window for window in re.findall(r"0x[0-9a-f]+", clients)
            if f'"{title}"' in xprop("-id", window, "_NET_WM_NAME")]


def assert_geometry(window, width, height):
    value = subprocess.check_output(["xwininfo", "-id", window], text=True)
    assert re.search(rf"\bWidth:\s+{width}\b", value) and re.search(rf"\bHeight:\s+{height}\b", value), value


def scoped_authority(tmp):
    for path in tmp.glob("antimatter-elf.*/about-authority"):
        return path.read_text(encoding="ascii")
    return ""


def verify(bundle, root):
    port = unused_port()
    env = private_env(root / "native")
    env.update({name: os.environ[name] for name in ("DISPLAY", "XAUTHORITY", "DBUS_SESSION_BUS_ADDRESS") if name in os.environ})
    env.update({"ANTIMATTER_PORT": str(port), "GDK_BACKEND": "x11"})
    temp = Path(env["TMPDIR"])
    with launch([bundle / "antimatter"], root, env) as (app, _log):
        token = until(lambda: authority(temp), "main window authority")
        main = until(lambda: windows_named("Antimatter"), "main window")[0]
        until(lambda: bridge(port, "desktop:window-state", token).get("windowActions"), "main window ready")
        status, page = request(port, "GET", "/about.html")
        assert status == 200 and b"<title>About Antimatter</title>" in page
        reject(port, "about:open", 403)
        reject(port, "about:open", 403, "a" * 48)
        reject(port, "about:close", 403)
        reject(port, "about:support", 403, "a" * 48)

        assert bridge(port, "about:open", token, timeout=23) is True
        first = until(lambda: windows_named("About Antimatter"), "About window")
        assert len(first) == 1
        assert_geometry(first[0], 600, 500)
        assert "_NET_WM_STATE_MODAL" in xprop("-id", first[0], "_NET_WM_STATE")
        assert main in xprop("-id", first[0], "WM_TRANSIENT_FOR")
        sizes = xprop("-id", first[0], "WM_NORMAL_HINTS")
        assert "minimum size: 600 by 500" in sizes and "maximum size: 600 by 500" in sizes, sizes
        about = scoped_authority(temp)
        assert len(about) == 48 and token != about
        reject(port, "about:open", 403, about)
        reject(port, "desktop:window-action", 403, "close", about)

        assert bridge(port, "about:open", token, timeout=23) is True
        assert windows_named("About Antimatter") == first
        assert first[0] in xprop("-root", "_NET_ACTIVE_WINDOW")
        assert bridge(port, "about:close", about) is True
        until(lambda: not windows_named("About Antimatter"), "About window closed")
        reject(port, "about:close", 403, about)
        reject(port, "about:support", 403, about)

        assert bridge(port, "about:open", token, timeout=23) is True
        second = until(lambda: windows_named("About Antimatter"), "About window reopened")
        assert len(second) == 1 and second != first
        reopened_authority = scoped_authority(temp)
        assert reopened_authority not in ("", about)
        subprocess.run(["xdotool", "windowactivate", "--sync", second[0], "key", "Escape"], check=True, timeout=5)
        until(lambda: not windows_named("About Antimatter"), "About page closed after Escape")
        reject(port, "about:close", 403, reopened_authority)

        assert bridge(port, "about:open", token, timeout=23) is True
        until(lambda: windows_named("About Antimatter"), "About window reopened before parent shutdown")
        assert bridge(port, "desktop:window-action", "close", token)["platform"] == "linux"
        assert app.wait(timeout=12) == 0
        until(lambda: not windows_named("About Antimatter"), "About window cleaned up with main")
    require_port_closed(port)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--package", type=Path, default=DEFAULT_PACKAGE)
    parser.add_argument("--window-manager", type=Path, required=True, help="X11 window manager for the test display")
    options = parser.parse_args()
    if not os.environ.get("DISPLAY"):
        parser.error("Use an isolated X11 display.")
    with tempfile.TemporaryDirectory(prefix="antimatter-desktop-about-") as scratch:
        root = Path(scratch)
        env = private_env(root / "manager")
        for name in ("DISPLAY", "XAUTHORITY", "DBUS_SESSION_BUS_ADDRESS", "LD_LIBRARY_PATH", "XDG_DATA_DIRS"):
            if name in os.environ:
                env[name] = os.environ[name]
        manager = subprocess.Popen([options.window_manager], env=env, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
        try:
            until(lambda: "window id" in xprop("-root", "_NET_SUPPORTING_WM_CHECK"), "X11 window manager")
            verify(options.package.resolve(), root)
        finally:
            manager.terminate()
            manager.wait(timeout=5)
    print("About opened as a 600×500 native modal, refocused, closed on Escape, revoked its authority, and closed with its parent.")


if __name__ == "__main__":
    main()
