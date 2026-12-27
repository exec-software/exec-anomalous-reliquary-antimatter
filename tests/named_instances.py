#!/usr/bin/env python3
"""Exercise named-instance launchers, profile locks and optional desktop title."""

from argparse import ArgumentParser
from contextlib import contextmanager
import http.client
from pathlib import Path
import secrets
import shutil
import socket
import subprocess
from tempfile import TemporaryDirectory
import time

from elf_package import (
    DEFAULT_PACKAGE, HOST, SYSTEM_PATH, bridge, check_gui, launch, private_env, request,
    require_port_closed, unused_port,
)

ROOT = Path(__file__).resolve().parents[1]


def selected(env, script):
    result = subprocess.run([
        "sh", "-eu", "-c",
        '. "$1"; antimatter_instance_configure; antimatter_instance_profile; '
        'printf "%s\\n" "$ANTIMATTER_STATE_DIR" "$ANTIMATTER_PORT"', "instance-test", script,
    ], env=env, check=True, capture_output=True, text=True)
    path, port = result.stdout.splitlines()
    return Path(path), int(port)


def check_selection(bundle, env):
    data = Path(env["XDG_DATA_HOME"])
    for script in (ROOT / "scripts/instance.sh", bundle / "share/antimatter/instance.sh"):
        assert selected(env, script) == (data / "antimatter-next", 47155)
        name = "7" + "a" * 31
        profile, port = selected(env | {"ANTIMATTER_INSTANCE": f"  {name} "}, script)
        assert profile == data / f"antimatter-next-{name}" and 16384 <= port < 32768
        explicit = env | {"ANTIMATTER_INSTANCE": "test", "ANTIMATTER_PORT": "42117",
                          "ANTIMATTER_STATE_DIR": str(data / "explicit profile")}
        assert selected(explicit, script) == (data / "explicit profile", 42117)
    for command in ([bundle / "antimatter", "--serve"], [ROOT / "scripts/serve.sh"], [ROOT / "scripts/run-desktop.sh"]):
        for name in ("", " ", "-bad", "x/y", "..", "a b", "x\ny", "n✽", "x"*33, "install", "a;false"):
            result = subprocess.run(command, env=env | {"ANTIMATTER_INSTANCE": name},
                                    capture_output=True, timeout=5)
            assert result.returncode == 2 and b"ANTIMATTER_INSTANCE" in result.stderr, (name, result)
        for port in ("0", "01234", "x", "65536"):
            result = subprocess.run(command, env=env | {"ANTIMATTER_INSTANCE": "good", "ANTIMATTER_PORT": port},
                                    capture_output=True, timeout=5)
            assert result.returncode == 2 and b"ANTIMATTER_PORT" in result.stderr, result
    assert not list(data.iterdir())


def available_instance(env, prefix, other=None):
    for _ in range(100):
        name = prefix + "-" + secrets.token_hex(4)
        settings = env | {"ANTIMATTER_INSTANCE": name}
        profile, port = selected(settings, ROOT / "scripts/instance.sh")
        if port == other:
            continue
        with socket.socket() as probe:
            try:
                probe.bind((HOST, port))
            except OSError:
                continue
        return settings, profile, port
    raise AssertionError("No available named-instance port.")


@contextmanager
def server(bundle, root, env, port):
    token = secrets.token_hex(16)
    with launch([bundle / "antimatter", "--serve"], root, env | {"ANTIMATTER_READY_TOKEN": token}) as (app, _):
        # Match packaged_server. Loading the edition precedes the profile lock.
        deadline = time.monotonic() + 60
        while time.monotonic() < deadline:
            assert app.poll() is None, app.returncode
            try:
                if request(port, "GET", "/healthz", timeout=0.25) == (200, token.encode()):
                    break
            except (OSError, http.client.HTTPException):
                pass
            time.sleep(0.05)
        else:
            raise AssertionError(f"Named instance did not own port {port}.")
        yield
        assert app.poll() is None
        app.terminate()
        assert app.wait(timeout=10) in (0, 143)
        require_port_closed(port)


def check_concurrent(bundle, root, env):
    first, profile_a, port_a = available_instance(env, "Dev")
    second, profile_b, port_b = available_instance(env, "QA", port_a)
    with server(bundle, root, first, port_a), server(bundle, root, second, port_b):
        assert profile_a.is_dir() and profile_b.is_dir()
        fresh = bridge(port_b, "setup:get")
        assert fresh["showOnStartup"] is True and fresh["assistant"]["name"] == "Atoma"
        assert bridge(port_a, "setup:get") == fresh
        custom = {**fresh["assistant"], "name": "Ada"}
        assert bridge(port_a, "setup:assistant", {"name": "Ada"}) == {**fresh, "assistant": custom}
        completed = bridge(port_a, "setup:complete")
        assert completed["showOnStartup"] is False and completed["assistant"] == custom
        assert bridge(port_b, "setup:get") == fresh
        # Another name and another port still must not bypass the lock on A.
        duplicate = second | {"ANTIMATTER_PORT": str(unused_port()), "ANTIMATTER_STATE_DIR": str(profile_a)}
        with launch([bundle / "antimatter", "--serve"], root, duplicate) as (app, log):
            assert app.wait(timeout=60) == 3
            log.seek(0)
            assert b"Cannot open Antimatter state." in log.read()
        assert bridge(port_a, "setup:get") == completed
        assert bridge(port_b, "setup:get") == fresh
    with server(bundle, root, first, port_a):
        assert bridge(port_a, "setup:get") == completed
    assert not (Path(env["XDG_DATA_HOME"]) / "antimatter-next").exists()


def check_desktop(bundle, root, env):
    xvfb = shutil.which("xvfb-run")
    if not xvfb or not shutil.which("xdotool"):
        raise SystemExit("--gui requires xvfb-run and xdotool.")
    settings, profile, port = available_instance(env, "Desktop")
    check_gui(bundle, root, settings)
    assert not profile.exists(), "A smoke launch persisted the named profile."
    settings |= {"PATH": f"{Path(xvfb).parent}:{SYSTEM_PATH}", "GDK_BACKEND": "x11"}
    # Only inspect windows on this test's private X11 server.
    script = """
    "$1" &
    app=$!
    trap 'kill "$app" 2>/dev/null || true; wait "$app" || true' EXIT
    until xdotool search --onlyvisible --name "^Antimatter — ${ANTIMATTER_INSTANCE}$" >/dev/null; do
        kill -0 "$app" || exit 1
        sleep .1
    done
    """
    with launch(["dbus-run-session", "--", xvfb, "-a", "sh", "-eu", "-c", script, "check-title", bundle / "antimatter"],
                root, settings) as (process, _):
        assert process.wait(timeout=90) == 0
    require_port_closed(port)
    assert profile.is_dir()


def main():
    parser = ArgumentParser(description=__doc__)
    parser.add_argument("--package", type=Path, default=DEFAULT_PACKAGE)
    parser.add_argument("--gui", action="store_true")
    options = parser.parse_args()
    bundle = options.package.resolve(strict=True)
    with TemporaryDirectory(prefix="antimatter-instances-") as directory:
        root = Path(directory)
        env = private_env(root)
        check_selection(bundle, env)
        check_concurrent(bundle, root, env)
        if options.gui:
            check_desktop(bundle, root, env)
    print("Named-instance selection, profile isolation, readiness and locks passed.")


if __name__ == "__main__":
    main()
