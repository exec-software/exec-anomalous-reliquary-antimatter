"""Qualify Remote suspension leases against a synthetic desktop session bus."""

import argparse
import os
from pathlib import Path
import socket
import subprocess
import sys
from tempfile import TemporaryDirectory

from elf_package import HOST, bridge, packaged_server, private_env, unused_port
from keyring import keyring_daemon
from movie_media import private_dir, put_private
from movie_workbench import OWNER
from remote_tls_host import closed, network, wait_bind_error, wait_running


def verify(bundle, core, root):
    sys.path.insert(0, str(core / "tests/tools"))
    from desktop_inhibit_fixture import GNOME, POWER, SCREEN, fake_desktop, until

    exchange = private_dir(root / "exchange")
    profile = private_dir(root / "profile")
    put_private(exchange / "window-authority", OWNER.encode())
    environment = private_env(root / "runtime") | {
        "ANTIMATTER_STATE_DIR": str(profile),
        "ANTIMATTER_FOLDER_EXCHANGE": str(exchange),
        "ANTIMATTER_KEYRING": "on",
        "DBUS_SESSION_BUS_ADDRESS": os.environ["DBUS_SESSION_BUS_ADDRESS"],
    }

    def packaged():
        return packaged_server(bundle, root, environment, use_fixture_exchange=True)

    tls = unused_port()
    options = {"address": HOST, "port": tls, "enabled": True}
    with keyring_daemon():
        with fake_desktop(root / "desktop-services", [GNOME, POWER, SCREEN]) as (events, _):
            with packaged() as port:
                state = lambda: bridge(port, "remote:state", OWNER)
                configure = lambda fields: bridge(port, "remote:configure", OWNER, fields)
                blank = state()
                assert blank["hostAvailable"] and not blank["keepAwake"] and blank["keepAwakeStatus"] == "idle"
                bridge(port, "remote:configure", "0" * 48, {"keepAwake": True}, status=403)
                assert not events.rows()
                saved = configure({"keepAwake": True})
                assert not saved["running"] and saved["keepAwake"] and saved["keepAwakeStatus"] == "idle"
                assert not events.rows()
                with socket.socket() as occupied:
                    occupied.bind((HOST, tls))
                    occupied.listen(1)
                    configure(options)
                    wait_bind_error(state)
                assert not events.rows()

                configure(options | {"keepAwake": False})
                running = wait_running(state)
                pin = running["certificatePin"]
                assert not running["keepAwake"] and running["keepAwakeStatus"] == "idle" and not events.rows()
                network(tls, "GET", "/v1/events", pin=pin, status=401)

                configure({"keepAwake": True})
                until(lambda: state()["keepAwakeStatus"] == "active", "Remote did not acquire a sleep lease")
                ask, = events.rows("requested")
                assert ask["service"] == GNOME and ask["args"] == [
                    "Antimatter", 0, "Keep this computer awake while Remote is available", 4,
                ]
                configure({"keepAwake": True})
                assert len(events.rows("requested")) == 1
                configure({"keepAwake": False})
                until(lambda: events.rows("released"), "Unchecking Remote did not release its lease")
                assert state()["keepAwakeStatus"] == "idle" and not events.active()
                network(tls, "GET", "/v1/events", pin=pin, status=401)

                configure({"keepAwake": True})
                until(lambda: state()["keepAwakeStatus"] == "active", "Remote did not reacquire the sleep lease")
                with socket.socket() as occupied:
                    failed_port = unused_port()
                    occupied.bind((HOST, failed_port))
                    occupied.listen(1)
                    configure({"port": failed_port})
                    wait_bind_error(state)
                until(lambda: not events.active(), "Rebind failure did not retire the prior lease")
                assert len(events.rows("requested")) == 2 and state()["keepAwakeStatus"] == "idle"
                closed(tls)

                configure(options)
                until(lambda: state()["keepAwakeStatus"] == "active", "Restarted Remote did not acquire its lease")
                cleared = configure({"enabled": False})
                assert cleared["keepAwake"] and cleared["keepAwakeStatus"] == "idle"
                until(lambda: not events.active(), "Stopping Remote did not release its lease")
                closed(tls)

                configure({"enabled": True})
                until(lambda: state()["keepAwakeStatus"] == "active", "Remote did not resume its configured lease")
                assert len(events.active()) == 1
            until(lambda: not events.active(), "Application shutdown did not release its private lease")
            assert len(events.rows("requested")) == 4 and not events.rows("invalid-release")
            assert all(row["service"] == GNOME for row in events.rows("requested"))
            closed(tls)

        with fake_desktop(root / "no-suspension-service", [SCREEN]) as (events, _), packaged() as port:
            before = bridge(port, "remote:state", OWNER)
            assert not before["running"] and before["keepAwake"] and before["keepAwakeStatus"] == "idle"
            bridge(port, "remote:configure", OWNER, options)
            until(lambda: bridge(port, "remote:state", OWNER)["keepAwakeStatus"] == "unavailable",
                  "A missing desktop suspension service was not reported")
            running = bridge(port, "remote:state", OWNER)
            assert running["running"] and not events.rows()
            network(tls, "GET", "/v1/events", pin=running["certificatePin"], status=401)
            stopped = bridge(port, "remote:configure", OWNER, {"enabled": False})
            assert stopped["keepAwakeStatus"] == "idle" and stopped["keepAwake"]


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--package", type=Path, required=True)
    parser.add_argument("--core", type=Path, required=True)
    parser.add_argument("--inner", action="store_true")
    args = parser.parse_args()
    with TemporaryDirectory(prefix="antimatter-remote-keep-awake-") as temporary:
        root = Path(temporary)
        if args.inner:
            verify(args.package, args.core, root)
        else:
            subprocess.run(["dbus-run-session", "--", sys.executable, str(Path(__file__).resolve()),
                            "--package", args.package.resolve(strict=True), "--core", args.core.resolve(strict=True), "--inner"],
                           env=private_env(root / "session"), check=True, timeout=65)
            print("Packaged Remote acquired and released suspension leases only while enabled and listening.")
