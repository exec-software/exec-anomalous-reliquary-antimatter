#!/usr/bin/env python3
"""Verify the installed standalone launcher in private XDG directories."""

from argparse import ArgumentParser
import os
from pathlib import Path
import shutil
import subprocess
from tempfile import TemporaryDirectory, TemporaryFile
import time

from elf_package import private_env, request, require_port_closed, unused_port
from desktop_about_window import xprop
from desktop_window_actions import until


def verify(bundle, scratch, native):
    environment = private_env(scratch / "profile")
    bin_home = scratch / "command path $ %"
    bin_home.mkdir()
    environment["XDG_BIN_HOME"] = str(bin_home)
    data_home = Path(environment["XDG_DATA_HOME"])
    root = data_home / "antimatter-next-install"
    wrapper = bin_home / "antimatter-next"
    entry = data_home / "applications/co.antimatter.next.desktop"

    def install(source, expected=0):
        result = subprocess.run([source / "install"], cwd=scratch, env=environment, text=True,
                                capture_output=True, timeout=30)
        assert result.returncode == expected, (result.stdout, result.stderr)
        return result

    wrapper.write_bytes(b"An unrelated command\n")
    assert "Another file occupies" in install(bundle, 1).stderr
    assert wrapper.read_bytes() == b"An unrelated command\n" and not (root / "current").exists()
    wrapper.unlink()

    install(bundle)
    current = root / "current"
    initial = current.resolve(strict=True)
    assert initial.parent == root / "releases"
    assert initial.joinpath("share/antimatter/icon.png").read_bytes().startswith(b"\x89PNG")
    assert 'Name=Antimatter Next\n' in entry.read_text()
    assert 'StartupWMClass=co.antimatter.next\n' in entry.read_text()
    if validator := shutil.which("desktop-file-validate"):
        subprocess.run([validator, entry], check=True)
    command_before = wrapper.stat().st_ino
    install(bundle)
    assert command_before == wrapper.stat().st_ino and current.resolve() == initial
    assert len(list((root / "releases").iterdir())) == 1

    profile = data_home / "antimatter-next"
    profile.mkdir(mode=0o700)
    note = profile / "fixture-note"
    note.write_bytes(b"Workspace state")
    upgrade = scratch / "upgrade bundle"
    shutil.copytree(bundle, upgrade)
    (upgrade / "licenses/installation-test.txt").write_text("Updated release\n")
    install(upgrade)
    active = current.resolve()
    assert active != initial and initial.is_dir()
    shutil.rmtree(upgrade)
    assert note.read_bytes() == b"Workspace state"
    subprocess.run([wrapper, "--help"], check=True, cwd=scratch, env=environment, capture_output=True, timeout=5)

    port = unused_port()
    with TemporaryFile() as output, subprocess.Popen(
        [wrapper, "--serve"], cwd=scratch, env=environment | {"ANTIMATTER_PORT": str(port)},
        stdout=output, stderr=output,
    ) as server:
        try:
            deadline = time.monotonic() + 12
            while time.monotonic() < deadline and server.poll() is None:
                try:
                    code, html = request(port, "GET", "/")
                    assert code == 200 and b"Antimatter" in html, (code, html)
                    break
                except ConnectionRefusedError:
                    time.sleep(0.05)
            else:
                output.seek(0)
                raise AssertionError(output.read().decode(errors="replace"))
            assert active.joinpath("licenses/installation-test.txt").read_text() == "Updated release\n"
        finally:
            if server.poll() is None:
                server.terminate()
                server.wait(timeout=10)

    if native:
        for name in ("DISPLAY", "XAUTHORITY", "DBUS_SESSION_BUS_ADDRESS"):
            if name in os.environ:
                environment[name] = os.environ[name]
        environment["GDK_BACKEND"] = "x11"
        port = unused_port()
        environment["ANTIMATTER_PORT"] = str(port)
        subprocess.run(["gio", "launch", entry], check=True, env=environment, timeout=10)
        visible = ""
        deadline = time.monotonic() + 15
        while time.monotonic() < deadline:
            windows = subprocess.run(["xdotool", "search", "--onlyvisible", "--name", "^Antimatter$"],
                                     capture_output=True, text=True, env=environment, timeout=5)
            if windows.returncode == 0:
                visible = windows.stdout.splitlines()[0]
                break
            time.sleep(0.1)
        assert visible, "The installed desktop entry did not open Antimatter."
        window_class = xprop("-id", visible, "WM_CLASS").strip()
        assert window_class == 'WM_CLASS(STRING) = "co.antimatter.next", "co.antimatter.next"', window_class
        code, html = request(port, "GET", "/")
        assert code == 200 and b"Antimatter" in html
        subprocess.run(["xdotool", "windowclose", visible], check=True, env=environment, timeout=5)
        require_port_closed(port)
        environment["ANTIMATTER_PORT"] = str(unused_port())
        smoke = subprocess.run([wrapper, "--smoke"], cwd=scratch, env=environment, text=True,
                               capture_output=True, timeout=30)
        assert smoke.returncode == 0 and "WebView loaded the renderer" in smoke.stdout, (smoke.stdout, smoke.stderr)


if __name__ == "__main__":
    parser = ArgumentParser(description=__doc__)
    parser.add_argument("--package", type=Path, required=True)
    parser.add_argument("--window-manager", type=Path, help="Also launch the desktop entry inside private X11 and D-Bus")
    args = parser.parse_args()
    if args.window_manager and (not os.environ.get("DISPLAY") or not os.environ.get("DBUS_SESSION_BUS_ADDRESS")):
        parser.error("Use an isolated X11 display and a private D-Bus session.")
    with TemporaryDirectory(prefix="antimatter-install ") as temporary:
        bundle = args.package.resolve(strict=True)
        if args.window_manager:
            with subprocess.Popen([args.window_manager], stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL) as manager:
                try:
                    until(lambda: "window id" in xprop("-root", "_NET_SUPPORTING_WM_CHECK"), "X11 window manager")
                    verify(bundle, Path(temporary), True)
                finally:
                    manager.terminate()
        else:
            verify(bundle, Path(temporary), False)
    print("Installed ELF launcher, desktop entry, collision handling, and update passed.")
