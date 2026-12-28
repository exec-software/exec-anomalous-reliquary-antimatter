"""Verify saved Remote hosting through the packaged native ELF launcher."""

from argparse import ArgumentParser
from contextlib import contextmanager
import json
import os
from pathlib import Path
import shutil
import subprocess
import sys
from tempfile import TemporaryDirectory

from desktop_window_actions import authority, until
from elf_package import HOST, bridge, launch, packaged_server, private_env, require_port_closed, unused_port
from keyring import keyring_daemon
from movie_media import private_dir, put_private
from movie_workbench import OWNER
from remote_readonly import pair
from remote_tls_host import authenticate_events, closed, wait_running


@contextmanager
def native(bundle, root, env):
    port = unused_port()

    def ready():
        token = authority(Path(env["TMPDIR"]))
        return token if token and bridge(port, "desktop:window-state", token).get("windowActions") else None

    with launch([bundle / "antimatter"], root, env | {"ANTIMATTER_PORT": str(port)}) as (app, _):
        owner = until(ready, "native desktop authority and actions", timeout=90)
        yield port, owner
        bridge(port, "desktop:window-action", "close", owner)
        assert app.wait(timeout=15) == 0
    require_port_closed(port)


def verify(bundle, root):
    profile = private_dir(root / "profile")
    env = private_env(root / "environment") | {
        "ANTIMATTER_STATE_DIR": str(profile), "ANTIMATTER_KEYRING": "on", "GDK_BACKEND": "x11",
        "DBUS_SESSION_BUS_ADDRESS": os.environ["DBUS_SESSION_BUS_ADDRESS"], "DISPLAY": os.environ["DISPLAY"],
    }
    if "XAUTHORITY" in os.environ:
        env["XAUTHORITY"] = os.environ["XAUTHORITY"]
    exchange = private_dir(root / "pairing-fixture")
    put_private(exchange / "window-authority", OWNER.encode())
    put_private(exchange / "remote-pairing-window", b"f" * 48)
    tls = unused_port()

    with keyring_daemon():
        with packaged_server(bundle, root, env | {"ANTIMATTER_FOLDER_EXCHANGE": str(exchange)}, use_fixture_exchange=True) as port:
            bridge(port, "setup:complete")
            state = bridge(port, "remote:state", OWNER)
            assert not state["enabled"] and not state["running"]
            bridge(port, "remote:configure", OWNER, {"address": HOST, "port": tls, "enabled": True})
            running = wait_running(lambda: bridge(port, "remote:state", OWNER))
            pin = running["certificatePin"]
            device = pair(port, tls, pin, exchange, ["chat"])
            authenticate_events(tls, pin, device)
        closed(tls)

        with packaged_server(bundle, root, env | {"ANTIMATTER_RESTORE_REMOTE": "1"}) as port:
            assert bridge(port, "setup:get")["showOnStartup"] is False
            closed(tls)

        def smoke_closed(app):
            closed(tls)
            return app.poll() is not None

        smoke = env | {"ANTIMATTER_PORT": str(unused_port()), "ANTIMATTER_RESTORE_REMOTE": "1"}
        with launch([bundle / "antimatter", "--smoke"], root, smoke) as (app, _):
            until(lambda: smoke_closed(app), "smoke launcher exit with Remote off", timeout=90)
            assert app.returncode == 0

        with native(bundle, root, env) as (port, owner):
            restored = wait_running(lambda: bridge(port, "remote:state", owner))
            assert restored["endpoint"] == f"https://{HOST}:{tls}" and restored["certificatePin"] == pin
            authenticate_events(tls, pin, device)
            bridge(port, "remote:configure", "0" * 48, {"enabled": False}, status=403)
            disabled = bridge(port, "remote:configure", owner, {"enabled": False})
            assert not disabled["enabled"] and not disabled["running"]
            closed(tls)

        with native(bundle, root, env) as (port, owner):
            disabled = bridge(port, "remote:state", owner)
            assert not disabled["enabled"] and not disabled["running"] and disabled["address"] == HOST
            closed(tls)

        settings = profile / "remote/settings.json"
        configured = json.loads(settings.read_text()) | {"enabled": True, "address": None}
        put_private(settings, json.dumps(configured).encode())
        with native(bundle, root, env) as (port, owner):
            unavailable = until(lambda: (state if (state := bridge(port, "remote:state", owner))["error"] else None),
                                "saved incomplete Remote settings", timeout=12)
            assert not unavailable["enabled"] and not unavailable["running"] and unavailable["endpoint"] is None
            closed(tls)

        put_private(settings, b"{invalid settings")
        with native(bundle, root, env) as (port, owner):
            bridge(port, "remote:state", owner, status=422)
            closed(tls)


if __name__ == "__main__":
    parser = ArgumentParser(description=__doc__)
    parser.add_argument("--package", type=Path, required=True)
    parser.add_argument("--xvfb-run", type=Path)
    parser.add_argument("--isolated", type=Path)
    args = parser.parse_args()
    bundle = args.package.resolve(strict=True)
    if args.isolated:
        verify(bundle, args.isolated)
    else:
        xvfb = args.xvfb_run or shutil.which("xvfb-run")
        if not xvfb:
            parser.error("Provide --xvfb-run for the isolated native display.")
        xvfb = Path(xvfb).resolve(strict=True)
        with TemporaryDirectory(prefix="antimatter-remote-host-restart-") as temporary:
            root = Path(temporary)
            env = private_env(root / "session-env")
            env["PATH"] = f"{xvfb.parent}:{env['PATH']}"
            # Each launch reads the whole edition. Allow the same per-desktop
            # budget as the packaged WebView smoke under concurrent builds.
            subprocess.run([xvfb, "-a", "dbus-run-session", "--", sys.executable, "-B", Path(__file__).resolve(),
                            "--package", bundle, "--isolated", root], env=env, check=True, timeout=600)
        print("Ordinary ELF desktop startup restored the same Remote listener, pin and device. Disable, invalid state, serve and smoke stayed off.")
