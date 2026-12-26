#!/usr/bin/env python3
"""Open a transcript link from a packaged WebView using an isolated X11 session."""

import argparse
import os
from pathlib import Path
import subprocess
import tempfile

from desktop_about_window import scoped_authority, windows_named, xprop
from desktop_client_chrome import geometry, mouse
from desktop_snitch_records import activate, copy_contains
from desktop_window_actions import authority, reject, until
from elf_package import DEFAULT_PACKAGE, bridge, launch, packaged_server, private_env, require_port_closed, unused_port


WEB_LINK = "https://desktop-links.example.invalid/reference?q=Matrix%20ELF&chapter=name#detail"
MAIL_LINK = "mailto:desktop-links@example.invalid?subject=Native%20fixture"
LINK_LABEL = "Open native documentation fixture"
HANDLER = "antimatter-external-links-fixture.desktop"
TYPES = ("x-scheme-handler/http", "x-scheme-handler/https", "x-scheme-handler/mailto")


def install_handler(root, env):
    receipt = root / "opened-links"
    handler = root / "open-fixture"
    handler.write_text('#!/bin/sh\nprintf "%s\\n" "$@" >> "$LINKS_FIXTURE_RECEIPT"\n', encoding="utf-8")
    handler.chmod(0o700)
    applications = Path(env["XDG_DATA_HOME"]) / "applications"
    applications.mkdir()
    (applications / HANDLER).write_text(
        "[Desktop Entry]\nType=Application\nName=Antimatter link fixture\n"
        f'Exec="{handler}" %u\nMimeType={";".join(TYPES)};\n', encoding="utf-8",
    )
    (Path(env["XDG_CONFIG_HOME"]) / "mimeapps.list").write_text(
        "[Default Applications]\n" + "".join(f"{mime}={HANDLER};\n" for mime in TYPES), encoding="utf-8",
    )
    env["LINKS_FIXTURE_RECEIPT"] = str(receipt)
    env["GIO_USE_PORTALS"] = "0"
    for mime in TYPES:
        current = subprocess.check_output(["/usr/bin/gio", "mime", mime], env=env, text=True)
        assert HANDLER in current.splitlines()[0], current
    return receipt


def verify(bundle, root):
    env = private_env(root / "native")
    env.update({name: os.environ[name] for name in ("DISPLAY", "XAUTHORITY", "DBUS_SESSION_BUS_ADDRESS", "XDG_RUNTIME_DIR")
                if name in os.environ})
    env.update({"GDK_BACKEND": "x11", "GSK_RENDERER": "cairo", "GIO_USE_VFS": "local", "GTK_USE_PORTAL": "0",
                "GTK_A11Y": "none", "NO_AT_BRIDGE": "1"})
    receipt = install_handler(root, env)
    with packaged_server(bundle, root, env) as port:
        bridge(port, "setup:complete")
        bridge(port, "conversations:save", {"version": 1, "activeThreadId": "external-links-fixture", "threads": [
            {"id": "external-links-fixture", "title": "Native link fixture", "createdAt": 1,
             "messages": [{"id": "original", "role": "assistant", "content": f"[{LINK_LABEL}]({WEB_LINK})"}]},
        ]})
        reject(port, "desktop:open-external", 403, WEB_LINK, "0" * 48)

    port = unused_port()
    temp = Path(env["TMPDIR"])
    with launch([bundle / "antimatter"], root, env | {"ANTIMATTER_PORT": str(port)}) as (app, _):
        token = until(lambda: authority(temp), "main window authority")
        main = until(lambda: windows_named("Antimatter"), "main window")[0]
        until(lambda: bridge(port, "desktop:window-state", token).get("windowActions"), "main window ready")
        assert bridge(port, "about:open", token, timeout=23)
        about = until(lambda: scoped_authority(temp), "scoped About authority")
        reject(port, "desktop:open-external", 403, WEB_LINK, about)
        assert bridge(port, "about:close", about)
        reject(port, "desktop:open-external", 403, WEB_LINK)
        for invalid in ("file:///tmp/example", "javascript:alert(1)", "ssh://example.invalid", "--help",
                        "https://user:pass@example.invalid/", "https:///example.invalid", "https://example.invalid\\@other.invalid",
                        "https://example.invalid/\n",
                        "mailto:first@example.invalid?subject=%0D%0Abcc:second@example.invalid",
                        "https://example.invalid/" + "x" * 4096):
            reject(port, "desktop:open-external", 422, invalid, token)
        assert not receipt.exists()

        activate(main)
        until(lambda: copy_contains(LINK_LABEL), "saved transcript link visible", timeout=18)
        x, y, _, _ = geometry(main)
        mouse("mousemove", x + 450, y + 120, "click", 1)
        until(lambda: receipt.is_file() and receipt.read_text().splitlines() == [WEB_LINK],
              "physical Markdown link reached the verified XDG handler")
        mouse("key", "Return")
        until(lambda: receipt.read_text().splitlines() == [WEB_LINK, WEB_LINK], "keyboard link activation reached its XDG handler")
        assert bridge(port, "desktop:open-external", MAIL_LINK, token) is None
        until(lambda: receipt.read_text().splitlines() == [WEB_LINK, WEB_LINK, MAIL_LINK], "mailto reached its XDG handler")
        assert windows_named("Antimatter") == [main]
        assert bridge(port, "desktop:window-action", "close", token)["platform"] == "linux"
        assert app.wait(timeout=12) == 0
    require_port_closed(port)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--package", type=Path, default=DEFAULT_PACKAGE)
    parser.add_argument("--window-manager", type=Path, required=True, help="X11 window manager for the test display")
    options = parser.parse_args()
    if not os.environ.get("DISPLAY"):
        parser.error("Use an isolated X11 display.")
    with tempfile.TemporaryDirectory(prefix="antimatter-external-links-") as scratch:
        root = Path(scratch)
        env = private_env(root / "manager")
        env.update({name: os.environ[name] for name in ("DISPLAY", "XAUTHORITY", "DBUS_SESSION_BUS_ADDRESS", "XDG_DATA_DIRS")
                    if name in os.environ})
        manager = subprocess.Popen([options.window_manager], env=env, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
        try:
            until(lambda: "window id" in xprop("-root", "_NET_SUPPORTING_WM_CHECK"), "X11 window manager")
            verify(options.package.resolve(), root)
        finally:
            manager.terminate()
            manager.wait(timeout=5)
    print("Native Markdown and email links reached the private desktop handler. Other schemes and authorities were rejected.")


if __name__ == "__main__":
    main()
