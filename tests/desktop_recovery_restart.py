#!/usr/bin/env python3
"""Exercise same-release Recovery restart in a private native ELF desktop."""

import argparse
import os
from pathlib import Path
import shutil
import subprocess
import tempfile

from desktop_about_window import windows_named, xprop
from desktop_client_chrome import geometry, mouse
from desktop_recovery_diagnostics import TITLE, enter_command, expect_transcript
from desktop_spelling import MODEL, clipboard, source_fixture
from desktop_tray import app_env, desktop, expect_exit, menu_click, private_bus, tray_host, tray_menu, visible, watcher
from desktop_window_actions import authority, reject, until
from elf_package import bridge, packaged_server
from elf_update_restart import structure
from standalone_terminal import Terminal


THREAD = "native-recovery-restart"
SAVED = "Private conversation carried across Recovery restart"
DRAFT = "Unsent draft carried across Recovery restart."


def prepare_profile(bundle, root, address, source):
    env = app_env(root, address) | {"ANTIMATTER_STATE_DIR": str(root / "profile")}
    with packaged_server(bundle, root, env) as port:
        bridge(port, "setup:complete")
        bridge(port, "providers:add", {"id": MODEL, "name": "Recovery fixture", "kind": "openai-compatible",
               "protocol": "openai-chat", "baseUrl": source, "apiKey": "",
               "models": [{"id": MODEL, "name": MODEL}]})
        bridge(port, "model:set", MODEL, MODEL)
        bridge(port, "conversations:save", {"version": 1, "activeThreadId": THREAD, "threads": [
            {"id": THREAD, "title": "Recovery fixture", "createdAt": 1, "providerId": MODEL, "modelId": MODEL,
             "messages": [{"id": "saved-message", "role": "user", "content": SAVED}]}], "drafts": {}})


def composer_point(window):
    x, y, _, height = geometry(window)
    return x + 720, y + height - 91


def verify(bundle, root, address, host, mounted, repair=None):
    with desktop(bundle, root, address) as (app, port, owner, main):
        tmp = root / "tmp"
        prior_session = until(lambda: structure(tmp), "original private launcher session")
        prior_process = xprop("-id", main, "_NET_WM_PID")
        old_launcher = app.pid
        version = bridge(port, "updates:state", owner)["version"]
        assert not bridge(port, "updates:state", owner)["feed"]["configured"]
        reject(port, "updates:restartPrepared", 403, "not-owner", "unowned-receipt", [])
        terminal = Terminal(port, None) if mounted else None

        menu_click(host, tray_menu(host), "Recovery shell")
        recovery = until(lambda: windows_named(TITLE), "native Recovery window")[0]
        interface = "Mounted at check" if mounted else "Did not mount at check"
        expect_transcript(recovery, interface, "native mount check")
        assert visible(main) and visible(recovery)
        enter_command(recovery, "/restart elsewhere")
        expect_transcript(recovery, "Use /restart without arguments.", "fixed restart target")

        if mounted:
            enter_command(recovery, "/restart")
            expect_transcript(recovery, "Wait for active work to finish and close open terminals", "active terminal blocks restart")
            assert app.pid == old_launcher and app.poll() is None and prior_session.is_dir()
            assert authority(tmp) == owner and not (prior_session / "restart-recovery").exists()
            terminal.kill()
            subprocess.run(["xdotool", "windowactivate", "--sync", main], check=True, timeout=5)
            subprocess.run(["xsel", "--clipboard", "--input"], input=DRAFT, text=True, check=True, timeout=5)
            mouse("mousemove", *composer_point(main), "click", 1, "key", "ctrl+a", "ctrl+v", "sleep", .3)
            until(lambda: clipboard(composer_point(main)) == DRAFT, "native composer contains the unsent draft")
            subprocess.run(["xdotool", "windowactivate", "--sync", recovery], check=True, timeout=5)
        else:
            workspace = root / "disposable workspace"
            workspace.mkdir()
            enter_command(recovery, f"/workspace {workspace}")
            enter_command(recovery, "/run sleep 20")
            expect_transcript(recovery, "$ sleep 20", "Recovery command started")
            enter_command(recovery, "/restart")
            expect_transcript(recovery, "Wait for the Recovery request to finish", "active Recovery command blocks restart")
            assert app.pid == old_launcher and app.poll() is None and prior_session.is_dir()
            assert authority(tmp) == owner and not (prior_session / "restart-recovery").exists()
            enter_command(recovery, "/cancel")
            expect_transcript(recovery, "Command cancelled.", "Recovery command cancelled")
            # Repair the next document on this disposable bundle. The loaded main WebView
            # stays unmounted until its process has drained and the launcher starts again.
            repair()

        enter_command(recovery, "/restart")

        def new_window():
            for candidate in windows_named("Antimatter"):
                if visible(candidate) and xprop("-id", candidate, "_NET_WM_PID") != prior_process:
                    return candidate
            return None

        next_main = until(new_window, "new native WebView after same-release restart", timeout=24)
        next_owner = until(lambda: (candidate := authority(tmp)) and candidate != owner and candidate, "new native authority")
        next_session = until(lambda: structure(tmp), "replacement private launcher session")
        assert app.pid == old_launcher and app.poll() is None
        assert next_session != prior_session and not prior_session.exists()
        assert not (next_session / "restart-recovery").exists() and not windows_named(TITLE)
        assert bridge(port, "updates:state", next_owner)["version"] == version
        reject(port, "desktop:window-action", 403, "close", owner)
        restored = bridge(port, "conversations:load")
        assert restored["activeThreadId"] == THREAD
        assert restored["threads"][0]["messages"][0]["content"] == SAVED
        if mounted:
            assert restored["drafts"][THREAD]["text"] == DRAFT
            until(lambda: clipboard(composer_point(next_main)) == DRAFT, "new composer restored the exact unsent draft")
        else:
            def rendered_conversation():
                x, y, _, _ = geometry(next_main)
                return SAVED in clipboard((x + 660, y + 185))

            until(rendered_conversation, "restarted main renderer displayed the saved conversation")
        menu_click(host, tray_menu(host), "Quit")
        expect_exit(app, next_main)
        assert not list(tmp.glob("antimatter-elf.*"))


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--package", type=Path, required=True)
    parser.add_argument("--window-manager", type=Path, required=True)
    args = parser.parse_args()
    if not os.environ.get("DISPLAY") or "window id" in xprop("-root", "_NET_SUPPORTING_WM_CHECK"):
        parser.error("Use an isolated Xvfb display without a window manager.")
    with tempfile.TemporaryDirectory(prefix="am-restart-") as temporary:
        root = Path(temporary)
        bundle = root / "relocated Antimatter"
        shutil.copytree(args.package.resolve(strict=True), bundle)
        unmounted = root / "unmounted Antimatter"
        shutil.copytree(bundle, unmounted)
        index = unmounted / "share/antimatter/renderer/index.html"
        original = index.read_bytes()
        index.write_text('<!doctype html><title>Antimatter</title><div id="root"></div>', encoding="utf-8")
        with private_bus(root) as address, source_fixture() as source:
            manager = subprocess.Popen([args.window_manager], env=app_env(root / "wm", address),
                                       stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
            try:
                until(lambda: "window id" in xprop("-root", "_NET_SUPPORTING_WM_CHECK"), "private X11 manager")
                with watcher(address), tray_host(address) as host:
                    prepare_profile(bundle, root / "mounted", address, source)
                    verify(bundle, root / "mounted", address, host, True)
                    prepare_profile(unmounted, root / "empty", address, source)
                    verify(unmounted, root / "empty", address, host, False, lambda: index.write_bytes(original))
            finally:
                manager.terminate()
                manager.wait(timeout=5)
    print("Mounted and unmounted native Recovery restarted on the same ELF, preserved drafts and conversations, and refused active work.")


if __name__ == "__main__":
    main()
