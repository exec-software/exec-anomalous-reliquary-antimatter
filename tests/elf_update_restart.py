#!/usr/bin/env python3
"""Restart a real, privately installed native ELF window onto an adopted release."""

from argparse import ArgumentParser
from contextlib import contextmanager
from hashlib import file_digest
import os
from pathlib import Path
import shutil
import subprocess
from tempfile import TemporaryDirectory
import time

from desktop_about_window import windows_named, xprop
from desktop_window_actions import authority, until
from elf_package import bridge, launch, packaged_server, private_env, request, require_port_closed, unused_port


VERSION = "9.1.2-fixture"
TOKEN = b"<!-- newly installed renderer fixture -->"
THREAD = "restart-preserved-conversation"
MESSAGE = "Private conversation carried across the update"


def structure(session):
    found = [path for path in session.glob("antimatter-elf.*") if path.is_dir()]
    return found[0] if len(found) == 1 else None


def marker(session, mode=0o600):
    preliminary = session / "restart-update.pending"
    # The signal carries no path, even if a reader sees arbitrary file content.
    preliminary.write_text("restart\n", encoding="utf-8")
    preliminary.chmod(mode)
    preliminary.replace(session / "restart-update")


def archive(root, source, name, env):
    destination = root / (name + ".tar.gz")
    destination.touch(mode=0o600)
    subprocess.run(["tar", "--sort=name", "--owner=0", "--group=0", "--numeric-owner",
                    "-czf", destination, "-C", source.parent, source.name], check=True, env=env, timeout=30)
    return destination


def successful_request(port, path="/", timeout=.5):
    status, data = request(port, "GET", path, timeout=timeout)
    return data if status == 200 else None


@contextmanager
def running(launcher, room, env, *args):
    port = unused_port()
    tmp = Path(env["TMPDIR"])
    with launch([launcher, *args], room, env | {"ANTIMATTER_PORT": str(port)}) as (process, _):
        ready = until(lambda: successful_request(port), "installed renderer on the fixture port", timeout=18)
        yield process, port, ready, tmp
        assert process.wait(timeout=18) == 0
    require_port_closed(port)


def close_window(port, tmp):
    owner = until(lambda: authority(tmp), "native window authority")
    until(lambda: bridge(port, "desktop:window-state", owner).get("windowActions"), "native window actions are ready")
    bridge(port, "desktop:window-action", "close", owner)


def verify(bundle, room):
    env = private_env(room / "runtime")
    for key in ("DISPLAY", "XAUTHORITY", "DBUS_SESSION_BUS_ADDRESS", "XDG_RUNTIME_DIR", "XDG_DATA_DIRS", "LD_LIBRARY_PATH"):
        if key in os.environ:
            env[key] = os.environ[key]
    env |= {
        "XDG_BIN_HOME": str(room / "commands"),
        "GDK_BACKEND": "x11",
        "GTK_A11Y": "none",
        "NO_AT_BRIDGE": "1",
        "GIO_USE_VFS": "local",
        "GSETTINGS_BACKEND": "memory",
    }
    subprocess.run([bundle / "install"], env=env, check=True, capture_output=True, timeout=30)
    install_root = Path(env["XDG_DATA_HOME"]) / "antimatter-next-install"
    current = install_root / "current"
    old_release = current.resolve(strict=True)
    wrapper = Path(env["XDG_BIN_HOME"]) / "antimatter-next"
    with packaged_server(old_release, room, env) as port:
        bridge(port, "setup:complete")
        bridge(port, "conversations:save", {"version": 1, "activeThreadId": THREAD, "threads": [
            {"id": THREAD, "title": "Preserved restart fixture", "createdAt": 1,
             "messages": [{"id": "persisted-message", "role": "assistant", "content": MESSAGE}]},
        ]})
    saved_bundle = room / "archive-content" / "antimatter-next"
    saved_bundle.parent.mkdir()
    shutil.copytree(bundle, saved_bundle)
    programs = saved_bundle / "share/antimatter"
    (programs / "renderer/index.html").write_bytes((programs / "renderer/index.html").read_bytes() + TOKEN)
    version_file = programs / "release-version"

    def apply(staged, version=VERSION):
        with staged.open("rb") as data:
            digest = file_digest(data, "sha256").hexdigest()
        return subprocess.run([
            old_release / "bin/antimatter-apply-update", staged, digest, str(staged.stat().st_size), version,
        ], env=env, cwd=room, text=True, capture_output=True, timeout=40)

    with running(wrapper, room, env) as (process, port, old_document, tmp):
        old_pid = process.pid
        assert TOKEN not in old_document
        original_window = until(lambda: windows_named("Antimatter"), "first installed desktop")[0]
        original_owner = xprop("-id", original_window, "_NET_WM_PID")
        old_session = until(lambda: structure(tmp), "first private session")
        assert bridge(port, "conversations:load")["activeThreadId"] == THREAD
        for contents, error in [
            (b"9.1.1-fixture\n", "does not match"),
            (f"{VERSION}\n\n".encode(), "exactly one release version"),
            (f"{VERSION}\n9.1.3-fixture\n".encode(), "release version"),
        ]:
            version_file.write_bytes(contents)
            rejected = apply(archive(room, saved_bundle, "invalid-version", env))
            assert rejected.returncode == 1 and error in rejected.stderr, rejected
            assert current.resolve(strict=True) == old_release
        version_file.write_text(VERSION + "\n")
        installed = apply(archive(room, saved_bundle, "ready-update", env), "v" + VERSION)
        assert installed.returncode == 0, installed
        new_release = current.resolve(strict=True)
        assert new_release != old_release and old_release.is_dir()
        marker(old_session, 0o644)
        time.sleep(.6)
        assert successful_request(port) == old_document and old_session.is_dir() and process.poll() is None
        activity = old_session / "recovery-command-active"
        activity.touch(mode=0o600)
        activity.write_text("1")
        marker(old_session)
        time.sleep(.6)
        assert successful_request(port) == old_document and old_session.is_dir() and process.poll() is None
        activity.write_text("0")
        until(lambda: TOKEN in (successful_request(port) or b""), "new renderer served after managed restart", timeout=25)
        new_owner = until(lambda: next((owner for window in windows_named("Antimatter")
                                        if (owner := xprop("-id", window, "_NET_WM_PID")) != original_owner), None),
                          "updated native window process", timeout=18)
        new_session = until(lambda: structure(tmp), "replacement private session")
        assert process.pid == old_pid and process.poll() is None
        assert new_session != old_session and not old_session.exists() and not (new_session / "restart-update").exists()
        assert new_owner != original_owner
        restored = bridge(port, "conversations:load")
        assert restored["activeThreadId"] == THREAD
        assert next(thread for thread in restored["threads"] if thread["id"] == THREAD)["messages"][0]["content"] == MESSAGE
        close_window(port, tmp)
    assert not list(tmp.glob("antimatter-elf.*"))

    # An installed parent can keep serving an earlier release explicitly.
    serve_port = unused_port()
    with launch([old_release / "antimatter", "--serve"], room, env | {"ANTIMATTER_PORT": str(serve_port)}) as (server, _):
        assert until(lambda: successful_request(serve_port), "old explicit server mode") == old_document
        service_session = until(lambda: structure(tmp), "server-mode session")
        marker(service_session)
        time.sleep(.6)
        assert server.poll() is None and successful_request(serve_port) == old_document
        server.terminate()
        server.wait(timeout=12)
    require_port_closed(serve_port)

    smoke_port = unused_port()
    with launch([old_release / "antimatter", "--smoke"], room, env | {"ANTIMATTER_PORT": str(smoke_port)}) as (smoke, output):
        smoke_session = until(lambda: structure(tmp), "smoke-mode session")
        marker(smoke_session)
        assert smoke.wait(timeout=20) == 0
        output.seek(0)
        assert b"WebView loaded the renderer" in output.read()
    require_port_closed(smoke_port)

    with running(bundle / "antimatter", room, env) as (app, port, contents, tmp):
        assert TOKEN not in contents
        session = until(lambda: structure(tmp), "unmanaged-bundle session")
        marker(session)
        time.sleep(.6)
        assert app.poll() is None and successful_request(port) == contents and structure(tmp) == session
        close_window(port, tmp)

    with running(wrapper, room, env) as (app, port, contents, tmp):
        assert TOKEN in contents
        session = until(lambda: structure(tmp), "current-managed session")
        marker(session)
        time.sleep(.6)
        assert app.poll() is None and successful_request(port) == contents and structure(tmp) == session
        close_window(port, tmp)


if __name__ == "__main__":
    parser = ArgumentParser(description=__doc__)
    parser.add_argument("--package", type=Path, required=True)
    parser.add_argument("--window-manager", type=Path, required=True)
    args = parser.parse_args()
    if not (os.environ.get("DISPLAY") and os.environ.get("DBUS_SESSION_BUS_ADDRESS")):
        parser.error("Run in an isolated X11 display and D-Bus session.")
    with TemporaryDirectory(prefix="antimatter-elf-update-restart-") as temporary:
        manager = subprocess.Popen([args.window_manager], stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
        try:
            until(lambda: "window id" in xprop("-root", "_NET_SUPPORTING_WM_CHECK"), "private window manager")
            verify(args.package.resolve(strict=True), Path(temporary))
        finally:
            manager.terminate()
            manager.wait(timeout=5)
    print("The managed ELF desktop drained and restarted into the verified new renderer, restored the same profile, and ignored markers in other modes.")
