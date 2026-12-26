#!/usr/bin/env python3
"""Exercise the packaged desktop avatar on a disposable X11 display and profile."""

import argparse
from contextlib import ExitStack
import json
import os
from pathlib import Path
import signal
import subprocess
import tempfile
import time

from desktop_about_window import windows_named, xprop
from desktop_client_chrome import drag, geometry, mouse
from desktop_window_actions import authority, reject, until
from elf_package import DEFAULT_PACKAGE, bridge, launch, private_env, require_port_closed, request, unused_port
from local_chat import MODEL, add_source
from memory_tools import Turn, call, names, provider


def window(title):
    matches = windows_named(title)
    assert len(matches) <= 1, matches
    return matches[0] if matches else None


def click(window_id, x, y):
    origin_x, origin_y, _, _ = geometry(window_id)
    mouse("mousemove", origin_x + x, origin_y + y, "click", 1)


def mapped(window_id):
    info = subprocess.run(["xwininfo", "-id", window_id], capture_output=True, text=True, timeout=5)
    return info.returncode == 0 and "Map State: IsViewable" in info.stdout


def verify(bundle, root, supported, transparent):
    port = unused_port()
    profile = root / "profile"
    env = private_env(root / "native")
    env.update({name: os.environ[name] for name in ("DISPLAY", "XAUTHORITY", "DBUS_SESSION_BUS_ADDRESS") if name in os.environ})
    env.update({"ANTIMATTER_PORT": str(port), "ANTIMATTER_STATE_DIR": str(profile), "GDK_BACKEND": "x11"})
    tmp = Path(env["TMPDIR"])
    profile_file = profile / "desktop-avatar.json"

    def read_profile():
        return json.loads(profile_file.read_text(encoding="utf-8"))

    with launch([bundle / "antimatter"], root, env) as (app, _log):
        token = until(lambda: authority(tmp), "main window authority")
        state = lambda: bridge(port, "avatar:get", token)
        change = lambda **patch: bridge(port, "avatar:update", patch, token)
        observed = until(lambda: (current if (current := state())["available"] or current["error"] else None),
                         "native avatar capabilities")
        assert observed["available"] == supported, observed
        assert not observed["enabled"] and observed["kind"] == "atom"
        assert "voice" not in observed and not window("Antimatter avatar")
        assert bridge(port, "avatar:get")["available"] is False
        assert bridge(port, "avatar:get", "f" * 48)["running"] == 0
        reject(port, "avatar:update", 403, {"enabled": True})
        reject(port, "avatar:update", 403, {"enabled": True}, "f" * 48)
        reject(port, "avatar:update", 422, {"kind": "other"}, token)
        reject(port, "avatar:update", 422, {"voice": True}, token)
        reject(port, "avatar:update", 422, {"x": 123}, token)
        for channel in ("avatar:openApp", "avatar:menu", "avatar:voice-control"):
            reject(port, channel, 501, token)
        assert not profile_file.exists()

        if not supported:
            reject(port, "avatar:update", 422, {"enabled": True}, token)
            assert not profile_file.exists()
            bridge(port, "desktop:window-action", "close", token)
            assert app.wait(timeout=12) == 0
            return

        main = until(lambda: window("Antimatter"), "main native window")
        until(lambda: main in xprop("-root", "_NET_ACTIVE_WINDOW"), "active main window")
        assert change(enabled=True)["enabled"]
        visible = until(lambda: (current if (current := state())["visible"] else None), "visible desktop avatar")
        assert visible["transparent"] == transparent, visible
        assert main in xprop("-root", "_NET_ACTIVE_WINDOW"), "The avatar changed the focused window during presentation."
        avatar = until(lambda: window("Antimatter avatar"), "native desktop avatar")
        until(lambda: all(hint in xprop("-id", avatar, "_NET_WM_STATE")
                          for hint in ("_NET_WM_STATE_ABOVE", "_NET_WM_STATE_SKIP_TASKBAR")), "floating taskbar-free window")
        assert "0, 0, 0, 0" in xprop("-id", avatar, "_NET_FRAME_EXTENTS")
        dimensions = xprop("-id", avatar, "WM_NORMAL_HINTS")
        assert "minimum size: 180 by 208" in dimensions and "maximum size: 180 by 208" in dimensions, dimensions
        x, y, width, height = geometry(avatar)
        assert (width, height) == (180, 208)
        assert (x, y) == (1080, 784)
        status, page = request(port, "GET", "/avatar.html")
        assert status == 200 and b"frame-src 'none'" in page
        assert b'id="voice-controls"' in page and all(label in page for label in (b"Open Antimatter", b"Hide avatar", b"Robot", b"Cat"))

        exchange = next(tmp.glob("antimatter-elf.*/window-authority")).parent
        assert not any("authority" in name.name for name in exchange.glob("*avatar*"))
        assert (exchange / "avatar-settings").stat().st_mode & 0o077 == 0
        assert (exchange / "avatar-native").stat().st_mode & 0o077 == 0

        # The running renderer owns its blank conversation and may discard
        # an injected empty row when it publishes its initial checkpoint.
        thread = until(lambda: bridge(port, "conversations:load")["activeThreadId"], "saved native conversation")
        with provider({"avatar-approval": [[call("note", "remember", scope="user", name="Example", content="An avatar fixture note.")]]}) as (url, requests):
            model = add_source(port, url, MODEL)
            turn = Turn(port, model, "avatar-approval", thread=thread, owner=token)
            sent = until(lambda: requests.get("avatar-approval"), "synthetic provider request")
            assert "remember" in names(sent[0]), "The model was not offered the Memory write tool."
            approval = turn.approval("remember")
            until(lambda: state()["running"] == 1 and state()["approvals"] == 1, "active work and pending approval")
            assert bridge(port, "avatar:get")["approvals"] == 0
            assert turn.invoke("tools:approve", approval["approvalId"], False)
            turn.finish()
            until(lambda: state()["running"] == 0 and state()["approvals"] == 0, "cleared work and approval")

        drag((x + 90, y + 90), (-248, -166))
        moved = until(lambda: (current if (current := geometry(avatar))[:2] != (x, y) else None), "native avatar drag")
        assert moved[2:] == (180, 208)
        saved = until(lambda: (state if (state := read_profile())["x"] == moved[0] and state["y"] == moved[1] else None),
                      "observed position saved to the private profile")
        assert saved["enabled"]

        click(avatar, 118, 173)
        mouse("sleep", .2, "key", "Down", "Return")
        until(lambda: state()["kind"] == "robot", "Avatar menu selected Robot")
        assert change(kind="cat")["kind"] == "cat"
        bridge(port, "desktop:window-action", "minimize", token)
        until(lambda: bridge(port, "desktop:window-state", token)["minimized"], "minimized main window")
        click(avatar, 90, 173)
        until(lambda: not bridge(port, "desktop:window-state", token)["minimized"] and main in xprop("-root", "_NET_ACTIVE_WINDOW"),
              "Avatar Open Antimatter restored the main window")
        bridge(port, "desktop:window-action", "close", token)
        until(lambda: not mapped(main), "renderer Close hid the main window while the Avatar was visible")
        assert app.poll() is None and mapped(avatar)
        assert request(port, "GET", "/healthz")[0] == 200

        click(avatar, 118, 173)
        mouse("sleep", .2, "key", "Home", "Return")
        until(lambda: (mapped(main) and main in xprop("-root", "_NET_ACTIVE_WINDOW")),
              "Avatar menu Open Antimatter restored and focused the original window")
        assert window("Antimatter") == main
        assert bridge(port, "avatar:get", token)["visible"]
        assert not bridge(port, "desktop:window-state", token)["customChrome"]
        mouse("windowactivate", "--sync", main, "key", "alt+F4")
        until(lambda: not mapped(main), "the desktop title bar Close backgrounded the main window")
        click(avatar, 90, 173)
        until(lambda: mapped(main) and main in xprop("-root", "_NET_ACTIVE_WINDOW"),
              "the Avatar toolbar restored the main window after a title bar Close")
        app.terminate()
        assert app.wait(timeout=12) in (-signal.SIGTERM, 128 + signal.SIGTERM)
    require_port_closed(port)
    assert read_profile() == {"enabled": True, "kind": "cat", "x": moved[0], "y": moved[1]}

    with launch([bundle / "antimatter"], root, env) as (app, _log):
        token = until(lambda: authority(tmp), "main window authority after restart")
        until(lambda: state()["kind"] == "cat" and state()["visible"], "saved face and visibility restored")
        avatar = until(lambda: window("Antimatter avatar"), "restored native avatar")
        main = until(lambda: window("Antimatter"), "restored main window")
        assert geometry(avatar) == moved
        subprocess.run(["wmctrl", "-ic", main], check=True, timeout=5)
        until(lambda: not mapped(main), "X11 Close hid the main window while the Avatar was visible")
        assert app.poll() is None and mapped(avatar)
        click(avatar, 118, 173)
        mouse("sleep", .2, "key", "End", "Return")
        until(lambda: not state()["enabled"] and not window("Antimatter avatar"), "native menu hid the saved avatar")
        until(lambda: mapped(main) and main in xprop("-root", "_NET_ACTIVE_WINDOW"),
              "Antimatter restored the main window after the last restore control was hidden")
        assert window("Antimatter") == main and app.poll() is None
        assert not read_profile()["enabled"]
        bridge(port, "desktop:window-action", "close", token)
        assert app.wait(timeout=12) == 0
    require_port_closed(port)


def main():
    args = argparse.ArgumentParser(description=__doc__)
    args.add_argument("--package", type=Path, default=DEFAULT_PACKAGE)
    display = args.add_mutually_exclusive_group(required=True)
    display.add_argument("--window-manager", type=Path, help="Start this X11 window manager on the test display")
    display.add_argument("--no-window-manager", action="store_true", help="Check unsupported behavior without a window manager")
    args.add_argument("--compositor", type=Path, help="Start this X11 compositor and require native transparency")
    options = args.parse_args()
    if not os.environ.get("DISPLAY"):
        args.error("Run on an isolated 1280×1024 X11 display.")
    if options.compositor and not options.window_manager:
        args.error("Composited avatar testing needs an X11 window manager.")
    with tempfile.TemporaryDirectory(prefix="antimatter-avatar-") as directory, ExitStack() as stack:
        root = Path(directory)
        if options.window_manager:
            env = private_env(root / "manager")
            env.update({name: os.environ[name] for name in ("DISPLAY", "XAUTHORITY") if name in os.environ})
            for program in filter(None, (options.window_manager, options.compositor)):
                process = subprocess.Popen([program], env=env, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
                def stop(child):
                    child.terminate()
                    child.wait(timeout=5)
                stack.callback(stop, process)
            until(lambda: "_NET_WM_STATE_SKIP_TASKBAR" in xprop("-root", "_NET_SUPPORTED"), "supporting X11 window manager")
        else:
            assert "window id" not in xprop("-root", "_NET_SUPPORTING_WM_CHECK")
        verify(options.package.resolve(), root, bool(options.window_manager), bool(options.compositor))
    print("Passed the packaged desktop avatar checks.")


if __name__ == "__main__":
    main()
