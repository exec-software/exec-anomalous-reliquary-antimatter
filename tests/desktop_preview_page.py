#!/usr/bin/env python3
"""Drive the packaged native Preview with two disposable HTTP loopback fixtures."""

import argparse
from collections import Counter
from contextlib import ExitStack, contextmanager
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
import json
import os
from pathlib import Path
import subprocess
import tempfile
import threading
import time
from urllib.parse import urlsplit

from desktop_about_window import windows_named, xprop
from desktop_client_chrome import geometry
from desktop_window_actions import authority, reject, until
from elf_package import DEFAULT_PACKAGE, bridge, launch, private_env, require_port_closed, unused_port


@contextmanager
def fixture(app_port, denied_port=None):
    requests = Counter()

    class Handler(BaseHTTPRequestHandler):
        def log_message(self, *_args):
            pass

        def do_GET(self):
            target = urlsplit(self.path)
            requests[self.path] += 1
            if target.path == "/redirect":
                self.send_response(302)
                self.send_header("Location", f"http://127.0.0.1:{denied_port}/redirected")
                self.end_headers()
                return
            script = ""
            if target.path == "/start" and denied_port is not None:
                endpoints = [f"http://127.0.0.1:{denied_port}/foreign-resource", f"http://127.0.0.1:{app_port}/healthz"]
                script = f"""
const bridge = typeof window.electronAPI !== 'undefined' || !!window.webkit?.messageHandlers?.nilwebview;
fetch('/engine-proof?bridge=' + bridge);
fetch('/cookie-proof?previous=' + document.cookie.includes('isolated-preview='));
document.cookie = 'isolated-preview=fixture; Path=/; SameSite=Lax';
Promise.all({json.dumps(endpoints)}.map(url => fetch(url, {{mode: 'no-cors'}})
  .then(() => 'reachable', () => 'blocked')))
  .then(results => fetch('/network-proof?' + results.join(',')));
document.addEventListener('pointerdown', () => fetch('/pointer-proof'));
"""
            label = "Preview two" if target.path == "/second" else "Preview one"
            page = f"""<!doctype html><title>{label}</title>
<style>
body {{ margin: 0; background: #28a2bf; color: black; }}
a {{ position: absolute; top: 25px; left: 20px; width: 130px; padding: 20px; background: #fff; }}
</style>
<a href="/second">Next page</a><script>{script}</script>""".encode()
            self.send_response(200)
            self.send_header("Content-Type", "text/html; charset=utf-8")
            self.send_header("Cache-Control", "no-store")
            self.send_header("Content-Length", str(len(page)))
            self.end_headers()
            self.wfile.write(page)

    with ThreadingHTTPServer(("127.0.0.1", 0), Handler) as server:
        thread = threading.Thread(target=server.serve_forever, daemon=True)
        thread.start()
        try:
            yield server.server_port, requests
        finally:
            server.shutdown()
            thread.join(timeout=4)


def preview_command(port, token, command, *args):
    receipt = bridge(port, f"preview:page:{command}", *args, token)
    until(lambda: bridge(port, "preview:page:poll", receipt, token), f"native preview {command} completed")


def preview_page(port, token, title):
    def matching():
        state = bridge(port, "preview:page:state", token)
        return state if state["title"] == title and not state["loading"] else None

    return until(matching, f"WebKit displayed {title}")


def click(x, y):
    subprocess.run(["xdotool", "mousemove", "--sync", str(x), str(y), "click", "1"], check=True, timeout=5)


def configure_browser_fixture(env, root):
    applications = Path(env["XDG_DATA_HOME"]) / "applications"
    applications.mkdir()
    handler = root / "capture-preview-url"
    handler.write_text('#!/bin/sh\nprintf "%s\\n" "$@" >> "$PREVIEW_FIXTURE_RECEIPT"\n', encoding="utf-8")
    handler.chmod(0o700)
    (applications / "antimatter-preview-fixture.desktop").write_text(
        '[Desktop Entry]\nType=Application\nName=Antimatter browser fixture\n'
        f'Exec="{handler}" %u\nMimeType=x-scheme-handler/http;\n',
        encoding="utf-8",
    )
    (Path(env["XDG_CONFIG_HOME"]) / "mimeapps.list").write_text(
        "[Default Applications]\nx-scheme-handler/http=antimatter-preview-fixture.desktop;\n",
        encoding="utf-8",
    )
    receipt = root / "opened-preview"
    env.update({"PREVIEW_FIXTURE_RECEIPT": str(receipt), "GIO_USE_VFS": "local", "GIO_USE_PORTALS": "0",
                "XDG_CONFIG_DIRS": str(root / "unused-config"), "XDG_DATA_DIRS": "/usr/share"})
    chosen = subprocess.check_output(["/usr/bin/gio", "mime", "x-scheme-handler/http"], env=env,
                                     text=True, timeout=5)
    assert chosen.splitlines()[0].endswith("antimatter-preview-fixture.desktop"), chosen
    return receipt


def verify(bundle, root):
    app_port = unused_port()
    env = private_env(root / "native")
    env.update({key: os.environ[key] for key in ("DISPLAY", "XAUTHORITY", "DBUS_SESSION_BUS_ADDRESS") if key in os.environ})
    env.update({"ANTIMATTER_PORT": str(app_port), "GDK_BACKEND": "x11"})
    receipt = configure_browser_fixture(env, root)
    temporary = Path(env["TMPDIR"])
    with ExitStack() as stack:
        denied_port, denied = stack.enter_context(fixture(app_port))
        origin_port, requests = stack.enter_context(fixture(app_port, denied_port))
        app, log = stack.enter_context(launch([bundle / "antimatter"], root, env))
        token = until(lambda: authority(temporary), "trusted desktop authority")
        main = until(lambda: windows_named("Antimatter"), "primary native window")[0]
        url = f"http://127.0.0.1:{origin_port}/start"
        reject(app_port, "preview:page:open", 403, url)
        reject(app_port, "preview:page:state", 403, "a" * 48)
        reject(app_port, "preview:page:open-browser", 403, "a" * 48)
        reject(app_port, "preview:page:open-browser", 422, token)
        reject(app_port, "preview:page:open", 422, f"http://127.0.0.1:{app_port}/healthz", token)
        reject(app_port, "preview:page:open", 422, "file:///fixture.html", token)
        reject(app_port, "preview:page:open", 422, "https://user:pass@example.invalid/", token)
        reject(app_port, "preview:page:open", 422, f"http://localhost:{app_port}/healthz", token)
        reject(app_port, "preview:page:open", 422, f"http://localhost.example.invalid@127.0.0.1:{origin_port}/start", token)
        rectangle = {"x": 116, "y": 142, "width": 400, "height": 260}
        assert bridge(app_port, "preview:page:bounds", rectangle, token) is None
        preview_command(app_port, token, "open", f"http://localhost:{origin_port}/start")
        first = preview_page(app_port, token, "Preview one")
        assert first["url"] == url and not first["canGoBack"]
        until(lambda: requests["/engine-proof?bridge=false"], "isolated script ran without the app bridge")
        until(lambda: requests["/network-proof?blocked,blocked"], "foreign loopback port and app port were blocked")
        until(lambda: requests["/cookie-proof?previous=false"], "the first preview session started without cookies")
        assert not denied, denied

        x, y, _, _ = geometry(main)
        assert bridge(app_port, "preview:page:bounds", None, token) is None
        time.sleep(.35)
        click(x + 176, y + 196)
        time.sleep(.25)
        assert requests["/second"] == 0 and requests["/pointer-proof"] == 0
        assert bridge(app_port, "preview:page:bounds", rectangle, token) is None
        time.sleep(.35)
        click(x + rectangle["x"] - 3, y + rectangle["y"] + 170)
        assert requests["/pointer-proof"] == 0
        click(x + 176, y + 196)
        second = preview_page(app_port, token, "Preview two")
        assert second["canGoBack"] and not second["canGoForward"]
        assert requests["/second"] == 1
        reject(app_port, "preview:page:open-browser", 400, "https://example.invalid", token)
        assert bridge(app_port, "preview:page:open-browser", token) is None
        until(lambda: receipt.exists() and receipt.read_text().splitlines() == [second["url"]],
              "the OS browser received the exact current preview page")
        preview_command(app_port, token, "back")
        assert preview_page(app_port, token, "Preview one")["canGoForward"]
        preview_command(app_port, token, "forward")
        preview_page(app_port, token, "Preview two")
        previous = requests["/second"]
        preview_command(app_port, token, "reload")
        until(lambda: requests["/second"] > previous, "native reload fetched the page again")
        preview_page(app_port, token, "Preview two")

        preview_command(app_port, token, "open", f"http://127.0.0.1:{origin_port}/redirect")
        until(lambda: bridge(app_port, "preview:page:state", token)["error"], "cross-origin redirect was blocked")
        assert not denied, denied
        preview_command(app_port, token, "close")
        until(lambda: bridge(app_port, "preview:page:state", token)["url"] == "", "preview state cleared")
        reject(app_port, "preview:page:open-browser", 422, token)
        assert receipt.read_text().splitlines() == [second["url"]]
        previous_fresh = requests["/cookie-proof?previous=false"]
        preview_command(app_port, token, "open", f"http://0.0.0.0:{origin_port}/start")
        until(lambda: requests["/cookie-proof?previous=false"] > previous_fresh, "reopening starts a fresh cookie session")
        preview_command(app_port, token, "close")
        assert bridge(app_port, "desktop:window-action", "close", token)["platform"] == "linux"
        result = app.wait(timeout=15)
        assert result == 0, (result, log.read().decode(errors="replace"))
    require_port_closed(app_port)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--package", type=Path, default=DEFAULT_PACKAGE)
    parser.add_argument("--window-manager", type=Path, required=True)
    args = parser.parse_args()
    if not os.environ.get("DISPLAY") or not os.environ.get("DBUS_SESSION_BUS_ADDRESS"):
        parser.error("Run on an isolated X11 display with a private D-Bus session.")
    with tempfile.TemporaryDirectory(prefix="antimatter-preview-page-") as directory:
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
    print("Native loopback preview passed script isolation, network restrictions, clipping, navigation, browser handoff, reload, and close.")


if __name__ == "__main__":
    main()
