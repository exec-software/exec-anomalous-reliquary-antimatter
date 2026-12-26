#!/usr/bin/env python3
"""Exercise public WebKit Preview in two disposable Linux network namespaces."""

import argparse
from collections import Counter
from contextlib import contextmanager
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from ipaddress import IPv4Network
import json
import os
from pathlib import Path
import secrets
import ssl
import subprocess
import sys
from tempfile import TemporaryDirectory
from threading import Thread

from desktop_about_window import windows_named
from desktop_client_chrome import geometry
from desktop_preview_page import click, configure_browser_fixture, preview_command, preview_page
from desktop_window_actions import authority, reject, until
from elf_package import launch, private_env, unused_port
from smoke import bridge


SITE = "preview-origin.test"


def preview_link():
    # The preview blocks documentation and private ranges. Choose disposable
    # peers only inside the isolated veth network, which has no default route.
    while True:
        pair = list(IPv4Network((secrets.randbits(32), 30), strict=False).hosts())
        if all(ip.is_global and not ip.is_reserved and not ip.is_multicast for ip in pair):
            return tuple(map(str, pair))


def serve_origin(root):
    class Origin(BaseHTTPRequestHandler):
        def log_message(self, *_):
            pass

        def do_GET(self):
            if self.path == "/start":
                body = f'''<!doctype html><title>Public Preview</title>
                <script>
                const previous = document.cookie.includes('visit=yes');
                document.cookie = 'visit=yes; SameSite=Lax';
                const local = host => fetch('http://' + host + ':{self.server.server_port}/private', {{mode: 'no-cors'}})
                  .then(() => 'connected', () => 'blocked');
                Promise.all([local('127.0.0.1'), local('private-preview.test'), local('[::ffff:127.0.0.1]')])
                  .then(values => fetch('/proof?' + [typeof window.electronAPI, previous, ...values].join(',')));
                </script><a href="/second" style="display:block;width:180px;padding:12px">Second page</a>'''
                self.response(200, body)
            elif self.path == "/second":
                self.response(200, "<!doctype html><title>Public Preview second</title>")
            elif self.path == "/tls":
                self.response(200, "<!doctype html><script>document.title = 'TLS preview ' + typeof WebTransport;</script>")
            elif self.path == "/redirect":
                self.send_response(302)
                self.send_header("Location", f"http://private-preview.test:{self.server.server_port}/private")
                self.end_headers()
            else:
                with (root / "proofs").open("a", encoding="utf-8") as proof:
                    print(self.path, file=proof)
                self.response(200, "ok")

        def response(self, status, html):
            data = html.encode()
            self.send_response(status)
            self.send_header("Content-Type", "text/html; charset=utf-8")
            self.send_header("Content-Length", str(len(data)))
            self.end_headers()
            self.wfile.write(data)

    address = (root / "origin-address").read_text()
    with ThreadingHTTPServer((address, 0), Origin) as http, ThreadingHTTPServer((address, 0), Origin) as https:
        with (root / "origin-ports").open("w", encoding="utf-8") as handle:
            json.dump([http.server_port, https.server_port], handle)
        ca = ssl.SSLContext(ssl.PROTOCOL_TLS_SERVER)
        ca.load_cert_chain(root / "certificate.pem", root / "key.pem")
        https.socket = ca.wrap_socket(https.socket, server_side=True)
        Thread(target=https.serve_forever, daemon=True).start()
        http.serve_forever()


@contextmanager
def private_listener(port):
    requests = Counter()

    class Local(BaseHTTPRequestHandler):
        def log_message(self, *_):
            pass

        def do_GET(self):
            requests[self.path] += 1
            data = b"<!doctype html><title>Default local service</title>"
            self.send_response(200)
            self.send_header("Content-Type", "text/html")
            self.send_header("Content-Length", str(len(data)))
            self.end_headers()
            self.wfile.write(data)

    with ThreadingHTTPServer(("127.0.0.1", port), Local) as server:
        thread = Thread(target=server.serve_forever, daemon=True)
        thread.start()
        try:
            yield requests
        finally:
            server.shutdown()
            thread.join(timeout=5)


def run_browser(bundle, manager, root, origin_port, tls_port):
    app_port = unused_port()
    env = private_env(root / "native")
    env.update({key: os.environ[key] for key in ("DISPLAY", "XAUTHORITY", "DBUS_SESSION_BUS_ADDRESS") if key in os.environ})
    env.update({"ANTIMATTER_PORT": str(app_port), "GDK_BACKEND": "x11"})
    receipt = configure_browser_fixture(env, root)
    temporary = Path(env["TMPDIR"])
    origin = f"http://{SITE}:{origin_port}"
    with private_listener(origin_port) as requests, private_listener(80), launch([manager], root, env), \
            launch([bundle / "antimatter"], root, env) as (app, log):
        token = until(lambda: authority(temporary), "trusted desktop authority", timeout=60)
        window = until(lambda: windows_named("Antimatter"), "the main window is mapped")[0]
        bridge(app_port, "preview:page:bounds", {"x": 116, "y": 142, "width": 400, "height": 260}, token)
        preview_command(app_port, token, "open", origin + "/start")
        assert preview_page(app_port, token, "Public Preview")["url"] == origin + "/start"
        assert bridge(app_port, "preview:page:open-browser", token) is None
        until(lambda: receipt.exists() and receipt.read_text().splitlines() == [origin + "/start"],
              "the OS browser was handed the committed public address")
        proof = "/proof?undefined,false,blocked,blocked,blocked"
        expected = root / "proofs"
        until(lambda: expected.exists() and proof in expected.read_text().splitlines(),
              "the isolated page loaded JavaScript and could not reach private destinations")
        x, y, _, _ = geometry(window)
        click(x + 150, y + 172)
        assert preview_page(app_port, token, "Public Preview second")["canGoBack"]
        preview_command(app_port, token, "back")
        assert preview_page(app_port, token, "Public Preview")["canGoForward"]
        preview_command(app_port, token, "forward")
        preview_page(app_port, token, "Public Preview second")
        preview_command(app_port, token, "open", origin + "/redirect")
        until(lambda: bridge(app_port, "preview:page:state", token)["error"], "private redirect denied")
        reject(app_port, "preview:page:open-browser", 422, token)
        assert not requests, requests
        preview_command(app_port, token, "open", f"https://{SITE}:{tls_port}/tls")
        assert preview_page(app_port, token, "TLS preview undefined")["url"] == f"https://{SITE}:{tls_port}/tls"
        address = (root / "origin-address").read_text()
        preview_command(app_port, token, "open", f"https://{address}:{tls_port}/second")
        until(lambda: bridge(app_port, "preview:page:state", token)["error"], "certificate hostname mismatch denied")
        assert not requests, requests
        preview_command(app_port, token, "open", "http://localhost/selected")
        assert preview_page(app_port, token, "Default local service")["url"] == "http://127.0.0.1/selected"
        preview_command(app_port, token, "close")
        assert bridge(app_port, "desktop:window-action", "close", token)["platform"] == "linux"
        result = app.wait(timeout=15)
        assert result == 0, (result, log.read().decode(errors="replace"))
    print("Packaged WebKit loaded public HTTP and HTTPS previews, blocked private destinations, and verified TLS names.")


def isolated(bundle, manager):
    def system(*command):
        subprocess.run(command, check=True, timeout=12)

    with TemporaryDirectory(prefix="public-preview-") as directory:
        root = Path(directory)
        if subprocess.check_output(["ip", "route", "show", "default"]).strip():
            raise RuntimeError("Preview requires an isolated network without a default route")
        client, public = preview_link()
        (root / "origin-address").write_text(public)
        hosts = root / "hosts"
        hosts.write_text(f"127.0.0.1 localhost private-preview.test\n::1 localhost\n{public} {SITE}\n", encoding="utf-8")
        system("mount", "--bind", hosts, "/etc/hosts")
        system("ip", "link", "set", "lo", "up")
        system("ip", "link", "add", "preview-client", "type", "veth", "peer", "name", "preview-origin")
        system("ip", "addr", "add", f"{client}/30", "dev", "preview-client")
        system("ip", "link", "set", "preview-client", "up")
        system("openssl", "req", "-x509", "-newkey", "rsa:2048", "-nodes", "-days", "1", "-subj", "/CN=Preview fixture CA",
               "-keyout", root / "key.pem", "-out", root / "certificate.pem",
               "-addext", "basicConstraints=critical,CA:TRUE", "-addext", f"subjectAltName=DNS:{SITE}")
        # The mount namespace has its own trust store and no default network route.
        trust = root / "trust"
        trust.mkdir()
        (trust / "ca-certificates.crt").write_bytes((root / "certificate.pem").read_bytes())
        system("mount", "--bind", trust, "/etc/ssl/certs")
        origin_ready = root / "origin-network"
        command = '''touch "$1"; while [ ! -e "$2/origin-attached" ]; do sleep 0.03; done
        ip link set lo up && ip addr add "$3/30" dev preview-origin && ip link set preview-origin up &&
        exec "$4" "$5" --serve "$2"
        '''
        with subprocess.Popen(["unshare", "--net", "sh", "-c", command, "sh", origin_ready, root, public,
                               sys.executable, Path(__file__).resolve()]) as origin:
            try:
                until(origin_ready.exists, "disposable origin network namespace")
                system("ip", "link", "set", "preview-origin", "netns", str(origin.pid))
                (root / "origin-attached").touch()
                ports = root / "origin-ports"
                until(lambda: ports.exists() and ports.stat().st_size, "disposable HTTP and HTTPS origin")
                run_browser(bundle, manager, root, *json.loads(ports.read_text()))
            finally:
                origin.terminate()


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--package", type=Path)
    parser.add_argument("--window-manager", type=Path)
    parser.add_argument("--isolated", action="store_true", help=argparse.SUPPRESS)
    parser.add_argument("--serve", type=Path, help=argparse.SUPPRESS)
    args = parser.parse_args()
    if args.serve:
        serve_origin(args.serve)
    elif not args.package or not args.window_manager:
        parser.error("Supply a packaged bundle and an X11 window manager.")
    elif args.isolated:
        isolated(args.package, args.window_manager)
    else:
        subprocess.run(["unshare", "--user", "--map-root-user", "--net", "--mount", "--propagation", "private",
                        "xvfb-run", "-a", "-s", "-screen 0 1920x1200x24", "dbus-run-session", "--",
                        sys.executable, Path(__file__).resolve(), "--isolated", "--package", args.package.resolve(),
                        "--window-manager", args.window_manager.resolve()], check=True, timeout=150)


if __name__ == "__main__":
    main()
