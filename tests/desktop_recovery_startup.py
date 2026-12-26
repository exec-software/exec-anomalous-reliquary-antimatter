#!/usr/bin/env python3
"""Drive Recovery after a refused loopback navigation and a dead WebKit child on X11."""

import argparse
from contextlib import contextmanager
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
import json
import os
from pathlib import Path
import signal
import subprocess
from tempfile import TemporaryDirectory
from threading import Event, Thread

from desktop_about_window import windows_named, xprop
from desktop_recovery_diagnostics import TITLE, enter_command, expect_transcript
from desktop_tray import app_env, native_close, private_bus, visible
from desktop_window_actions import until
from elf_package import DEFAULT_PACKAGE, launch


class MainPage(BaseHTTPRequestHandler):
    def do_GET(self):
        if self.path == "/reattached":
            self.server.attached.set()
            self.send_response(204)
            self.end_headers()
            return
        body = b"""<!doctype html><title>Antimatter</title><div id='root'><main>Recovered</main></div>
        <script>window.addEventListener('antimatter:desktop-window-ready', () => {
          if (typeof window.__antimatterWindowAuthority === 'string') fetch('/reattached');
        });</script>"""
        self.send_response(200)
        self.send_header("Content-Type", "text/html; charset=utf-8")
        self.send_header("Content-Length", str(len(body)))
        self.end_headers()
        self.wfile.write(body)

    def log_message(self, format, *args):
        pass


def mapped(title):
    return next((window for window in windows_named(title) if visible(window)), None)


def shown_report(exchange):
    try:
        status = json.loads((exchange / "recovery-status.json").read_text())
    except FileNotFoundError:
        return None
    return status if status["visible"] else None


@contextmanager
def serve(server):
    server.server_activate()
    thread = Thread(target=server.serve_forever, daemon=True)
    thread.start()
    try:
        yield
    finally:
        server.shutdown()
        thread.join(timeout=5)


@contextmanager
def native_desktop(bundle, program, root, address, server):
    exchange = root / "exchange"
    exchange.mkdir(mode=0o700, parents=True)
    env = app_env(root, address) | {"ANTIMATTER_FOLDER_EXCHANGE": str(exchange)}
    url = f"http://127.0.0.1:{server.server_port}/"
    command = [bundle / "bin/nilinterpreter", "--no-ai", program, "--", bundle / "lib/libnilwebview.so", url]
    with launch(command, root, env) as (app, _):
        yield app, exchange


def verify(bundle, program, root, address, close_only=False):
    # Reserve the port without listening until the user has seen the first failure.
    with ThreadingHTTPServer(("127.0.0.1", 0), MainPage, bind_and_activate=False) as server:
        server.server_bind()
        server.attached = Event()
        with native_desktop(bundle, program, root, address, server) as (app, exchange):
            recovery = until(lambda: mapped(TITLE), "native startup Recovery opened")
            report = until(lambda: shown_report(exchange),
                           "native startup Recovery published its live state")
            assert report["trigger"] == "navigation-failed" and not report["busy"]
            assert not mapped("Antimatter")
            enter_command(recovery, "/status")
            expect_transcript(recovery, "Main page did not load", "startup navigation diagnostic")
            if close_only:
                native_close(recovery)
                assert app.wait(timeout=8) == 1
                return
            enter_command(recovery, "/exit")
            expect_transcript(recovery, "Use /reload to open the main window again.", "Return keeps the broken page hidden")
            assert not mapped("Antimatter")
            enter_command(recovery, "/reload")
            expect_transcript(recovery, "Could not reload the Antimatter window.", "another failure kept the same Recovery open")
            assert mapped(TITLE) == recovery
            with serve(server):
                enter_command(recovery, "/reload")
                assert server.attached.wait(timeout=8), "Reload did not reattach the repaired main page"
                main = until(lambda: mapped("Antimatter"), "Reload showed the repaired main window")
                until(lambda: not visible(recovery), "Recovery closed after the main page returned")
                native_close(main)
                assert app.wait(timeout=8) == 0


def web_process(parent):
    pending = [parent]
    while pending:
        pid = pending.pop()
        process = Path("/proc") / str(pid)
        try:
            command = (process / "cmdline").read_bytes().split(b"\0", 1)[0]
            if pid != parent and command.endswith(b"/WebKitWebProcess"):
                return pid
            pending.extend(int(child) for child in (process / "task" / str(pid) / "children").read_text().split())
        except FileNotFoundError:
            continue


def verify_crash(bundle, program, root, address):
    with ThreadingHTTPServer(("127.0.0.1", 0), MainPage, bind_and_activate=False) as server:
        server.server_bind()
        server.attached = Event()
        with serve(server), native_desktop(bundle, program, root, address, server) as (app, exchange):
            assert server.attached.wait(timeout=8), "Original main page did not attach"
            initial = until(lambda: mapped("Antimatter"), "original main window")
            old_authority = (exchange / "window-authority").read_text()
            server.attached.clear()
            child = until(lambda: web_process(app.pid), "private WebKit child")
            process_handle = os.pidfd_open(child)
            try:
                signal.pidfd_send_signal(process_handle, signal.SIGKILL)
            finally:
                os.close(process_handle)
            recovery = until(lambda: mapped(TITLE), "native Recovery opened after WebKit termination")
            until(lambda: not visible(initial), "the broken main window was removed")
            assert (exchange / "renderer-retired").read_text().splitlines()[0] == old_authority
            report = until(lambda: shown_report(exchange),
                           "native renderer failure published its live state")
            assert report["trigger"] == "renderer-failed" and not report["busy"]
            assert not mapped("Antimatter") and not server.attached.is_set()
            enter_command(recovery, "/status")
            expect_transcript(recovery, "Main WebView stopped unexpectedly", "crash diagnostics")
            enter_command(recovery, "/reload")
            assert server.attached.wait(timeout=8), "Replacement main page did not attach"
            replacement = until(lambda: mapped("Antimatter"), "reload showed the replacement window")
            assert replacement != initial and (exchange / "window-authority").read_text() != old_authority
            until(lambda: not visible(recovery), "Recovery closed after replacement")
            native_close(replacement)
            assert app.wait(timeout=8) == 0


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--package", type=Path, default=DEFAULT_PACKAGE)
    parser.add_argument("--program", type=Path)
    parser.add_argument("--window-manager", type=Path, required=True)
    args = parser.parse_args()
    if not os.environ.get("DISPLAY") or "window id" in xprop("-root", "_NET_SUPPORTING_WM_CHECK"):
        parser.error("Use an isolated Xvfb display without a window manager.")
    bundle = args.package.resolve()
    program = args.program or bundle / "share/antimatter/desktop.nil"
    with TemporaryDirectory(prefix="antimatter-recovery-startup-") as temporary:
        root = Path(temporary)
        with private_bus(root) as address:
            manager = subprocess.Popen([args.window_manager], env=app_env(root / "manager", address),
                                       stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
            try:
                until(lambda: "window id" in xprop("-root", "_NET_SUPPORTING_WM_CHECK"), "X11 window manager")
                verify(bundle, program, root / "repair", address)
                verify(bundle, program, root / "close", address, close_only=True)
                verify_crash(bundle, program, root / "crash", address)
            finally:
                manager.terminate()
                manager.wait(timeout=5)
    print("Native Recovery opened after a refused navigation and actual WebKit termination, then reattached a fresh main window.")


if __name__ == "__main__":
    main()
