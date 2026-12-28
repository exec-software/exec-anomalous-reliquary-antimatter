#!/usr/bin/env python3
"""Exercise a relocated Linux Antimatter package with a private profile."""

import argparse
from contextlib import contextmanager, suppress
from hashlib import sha256
from pathlib import Path
import http.client
import json
import os
import secrets
import shutil
import signal
import socket
import stat
import subprocess
import sys
import tempfile
import time


DEFAULT_PACKAGE = Path(__file__).resolve().parents[1] / "build/elf/antimatter-next"
HOST = "127.0.0.1"
SYSTEM_PATH = "/usr/bin:/bin"


def prefix(path, length):
    with path.open("rb") as stream:
        return stream.read(length)


def elf_type(path):
    header = prefix(path, 20)
    assert len(header) == 20 and header[:4] == b"\x7fELF", f"Expected ELF: {path}"
    assert header[4] in (1, 2) and header[5] in (1, 2), f"Invalid ELF class or byte order: {path}"
    byte_order = "little" if header[5] == 1 else "big"
    return int.from_bytes(header[16:18], byte_order)


def check_members(bundle):
    # Preserve symlinks while relocating so an artifact cannot borrow the original build files.
    for member in bundle.rglob("*"):
        if member.is_symlink():
            assert member.resolve(strict=True).is_relative_to(bundle), f"Package link escapes: {member}"

    launcher = bundle / "antimatter"
    assert launcher.is_file() and prefix(launcher, 2) == b"#!", f"Expected launcher script: {launcher}"
    interpreter = bundle / "bin/nilinterpreter"
    builder = bundle / "bin/nilbuild"
    for executable in (launcher, interpreter, builder):
        assert os.access(executable, os.X_OK), f"Artifact is not executable: {executable}"
    assert elf_type(interpreter) in (2, 3), "NIL interpreter must be an ELF executable or PIE"
    assert elf_type(builder) in (2, 3), "NIL project initializer must be an ELF executable or PIE"
    assert elf_type(bundle / "lib/libnilwebview.so") == 3, "WebView provider must be an ELF shared object"

    data = bundle / "share/antimatter"
    for filename in ("server.nil", "desktop.nil"):
        program = data / filename
        assert prefix(program, 4) == b"NIL\x00", f"Expected current NIL binary magic: {program}"

    return data / "renderer"


def private_env(root):
    home = root / "home"
    variables = {"HOME": home, "TMPDIR": root / "tmp", "XDG_RUNTIME_DIR": root / "runtime"}
    variables.update({f"XDG_{kind.upper()}_HOME": home / kind for kind in ("data", "cache", "config", "state")})
    for folder in variables.values():
        folder.mkdir(mode=0o700, parents=True, exist_ok=True)
    return {name: str(folder) for name, folder in variables.items()} | {
        "PATH": SYSTEM_PATH,
        "LANG": "C.UTF-8",
        "ANTIMATTER_KEYRING": "off",
    }


def unused_port():
    with socket.socket() as reservation:
        reservation.bind((HOST, 0))
        return reservation.getsockname()[1]


def request(port, method, path, *, headers=None, body=None, timeout=5):
    connection = http.client.HTTPConnection(HOST, port, timeout=timeout)
    try:
        connection.request(method, path, body=body, headers=headers or {})
        response = connection.getresponse()
        return response.status, response.read()
    finally:
        connection.close()


def bridge(port, channel, *args, timeout=5, status=200):
    actual, raw = request(port, "POST", "/api/bridge", body=json.dumps({"channel": channel, "args": args}), headers={
        "Origin": f"http://{HOST}:{port}",
        "Content-Type": "application/json",
    }, timeout=timeout)
    assert actual == status, (channel, actual, raw)
    payload = json.loads(raw)
    assert payload["ok"] is (status == 200), (channel, payload)
    return payload.get("result")


@contextmanager
def launch(command, cwd, env):
    with tempfile.TemporaryFile() as output:
        process = subprocess.Popen(command, cwd=cwd, env=env, stdout=output, stderr=output, start_new_session=True)
        try:
            yield process, output
        except Exception:
            output.seek(0)
            print(output.read().decode(errors="replace"), end="", file=sys.stderr)
            raise
        finally:
            with suppress(ProcessLookupError):
                os.killpg(process.pid, signal.SIGKILL)
            process.wait(timeout=5)


def require_port_closed(port):
    deadline = time.monotonic() + 3
    while time.monotonic() < deadline:
        try:
            with socket.create_connection((HOST, port), timeout=0.25):
                pass
        except ConnectionRefusedError:
            return
        time.sleep(0.05)
    raise AssertionError(f"A server still listens on {HOST}:{port} after the launcher exited")


@contextmanager
def packaged_server(bundle, cwd, env, *, use_fixture_exchange=False, abrupt_shutdown=False, startup_timeout=60,
                    sessionless=False):
    port = unused_port()
    token = secrets.token_hex(16)
    env = env | {"ANTIMATTER_PORT": str(port), "ANTIMATTER_READY_TOKEN": token}
    command = [bundle / "antimatter", "--serve"]
    if use_fixture_exchange:
        # The real launcher creates its own authority. This backend fixture supplies
        # a private exchange with synthetic folder replies and never opens a window.
        assert env.get("ANTIMATTER_FOLDER_EXCHANGE")
    if sessionless:
        assert not env.get("ANTIMATTER_FOLDER_EXCHANGE") and not env.get("ANTIMATTER_SESSION_DIR")
    if use_fixture_exchange or sessionless:
        program = bundle / "share/antimatter"
        env = env | {"ANTIMATTER_RENDERER_DIR": str(program / "renderer")}
        command = [bundle / "bin/nilinterpreter", "--no-ai", "--memory-mode=safe", program / "server.nil"]
    with launch(command, cwd, env) as (process, _):
        deadline = time.monotonic() + startup_timeout
        while time.monotonic() < deadline:
            assert process.poll() is None, f"Packaged server exited during startup: {process.returncode}"
            try:
                if request(port, "GET", "/healthz", timeout=0.25) == (200, token.encode()):
                    break
            except (OSError, http.client.HTTPException):
                pass
            time.sleep(0.05)
        else:
            raise AssertionError("Packaged server readiness timed out")
        try:
            yield port
        finally:
            assert process.poll() is None, f"Packaged server exited while serving: {process.returncode}"
            if abrupt_shutdown:
                process.kill()
            else:
                process.terminate()
            status = process.wait(timeout=5)
            expected = (-signal.SIGKILL,) if abrupt_shutdown else (0, -signal.SIGTERM, 128 + signal.SIGTERM)
            assert status in expected, status
            require_port_closed(port)


def check_server(bundle, renderer, cwd, env, workspace, *, startup_timeout=60):
    workspace.mkdir()
    path = workspace / "note.txt"
    initial = "Original résumé ☀\r\n"
    updated = "Edited through Matrix 🧪\n"
    path.write_bytes(initial.encode())
    path.chmod(0o640)
    root = str(workspace)
    thread = "elf-package-test"

    with packaged_server(bundle, cwd, env, startup_timeout=startup_timeout) as port:
        assert request(port, "GET", "/") == (200, (renderer / "index.html").read_bytes())
        assets = sorted((renderer / "assets").glob("*.js"))
        assert assets, "Packaged renderer has no JavaScript assets"
        for asset in assets:
            assert request(port, "GET", "/" + asset.relative_to(renderer).as_posix()) == (200, asset.read_bytes())

        initial_setup = bridge(port, "setup:get")
        assert initial_setup["showOnStartup"] is True and initial_setup["assistant"]["name"] == "Atoma"
        completed = bridge(port, "setup:complete")
        assert completed["showOnStartup"] is False and completed["assistant"] == initial_setup["assistant"]
        bridge(port, "conversations:save", {
            "version": 1,
            "threads": [{"id": thread, "title": "Package workspace", "createdAt": 1, "messages": []}],
            "activeThreadId": thread,
        })
        picker = bridge(port, "workspace:begin-pick", thread)
        assert picker["mode"] == "path"
        assert bridge(port, "workspace:finish-pick", picker["id"], root) == root
        opened = bridge(port, "env:open", None, thread)
        identity = opened["identity"]
        assert opened["root"] == root and [item["path"] for item in opened["entries"]] == [path.name]
        original = bridge(port, "env:read", path.name, root, thread, identity)
        original_hash = sha256(initial.encode()).hexdigest()
        assert original["text"] == initial and original["revision"] == original_hash
        written = bridge(port, "env:write", path.name, root, thread, identity, updated,
                         {"root": root, "revision": original_hash})
        assert written["revision"] == sha256(updated.encode()).hexdigest()
        assert path.read_bytes() == updated.encode()
        assert stat.S_IMODE(path.stat().st_mode) == 0o640

    with packaged_server(bundle, cwd, env, startup_timeout=startup_timeout) as port:
        assert bridge(port, "setup:get") == completed
        assert bridge(port, "conversations:load")["activeThreadId"] == thread
        assert bridge(port, "mcp:workspaceState", thread) == {
            "path": root, "identity": identity, "confirmed": True, "available": True,
        }
        restored = bridge(port, "env:read", path.name, root, thread, identity)
        assert restored["text"] == updated and restored["revision"] == written["revision"]
        bridge(port, "env:write", path.name, root, thread, identity, initial,
               {"root": root, "revision": restored["revision"]})
        assert path.read_bytes() == initial.encode()


def check_gui(bundle, cwd, env):
    dbus = shutil.which("dbus-run-session", path=SYSTEM_PATH)
    xvfb = shutil.which("xvfb-run")
    if not dbus or not xvfb:
        raise SystemExit("--gui requires dbus-run-session and xvfb-run")
    xvfb = Path(xvfb).absolute()
    port = unused_port()
    env = env | {"ANTIMATTER_PORT": str(port), "PATH": f"{xvfb.parent}:{SYSTEM_PATH}"}
    command = [dbus, "--", xvfb, "-a", bundle / "antimatter", "--smoke"]
    with launch(command, cwd, env) as (process, output):
        # Allow for the launcher's one-minute server deadline and the WebView.
        assert process.wait(timeout=90) == 0, f"Packaged WebView smoke failed: {process.returncode}"
        output.seek(0)
        assert b"Antimatter WebView loaded the renderer and read application setup." in output.read()
        require_port_closed(port)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--package", type=Path, default=DEFAULT_PACKAGE, help="built package directory")
    parser.add_argument("--gui", action="store_true", help="also run native WebView smoke under private D-Bus and Xvfb")
    options = parser.parse_args()
    if not options.package.is_dir():
        parser.error(f"package directory does not exist: {options.package}")

    with tempfile.TemporaryDirectory(prefix="antimatter-package-") as temp:
        root = Path(temp).resolve()
        bundle = root / "relocated Antimatter"
        shutil.copytree(options.package, bundle, symlinks=True)
        cwd = root / "unrelated directory"
        cwd.mkdir()
        renderer = check_members(bundle)
        check_server(bundle, renderer, cwd, private_env(root / "server"), root / "test workspace")
        print("Relocated ELF package served bundled assets, saved setup and files, and restored workspace state.")
        if options.gui:
            check_gui(bundle, cwd, private_env(root / "desktop"))
            print("Packaged native WebView loaded the application and exited cleanly.")


if __name__ == "__main__":
    main()
