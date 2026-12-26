#!/usr/bin/env python3
"""Check live desktop preference authority across signed A2E and Linux restarts under X11."""

from argparse import ArgumentParser
import os
from pathlib import Path
from tempfile import TemporaryDirectory

from desktop_window_actions import authority, until
from dimension_settings import SELECT
from elf_package import bridge, launch, private_env, require_port_closed, unused_port


def check(linux, hosted, root):
    # Deliberately share the same private home. Each launcher must select
    # its own profile, including when no instance override is supplied.
    env = private_env(root)
    env.update({key: os.environ[key] for key in ("DISPLAY", "DBUS_SESSION_BUS_ADDRESS", "XAUTHORITY")})
    previous = []
    for index, (package, expected, selected) in enumerate((
        (hosted, "lambda", "legacy"),
        (linux, "lambda", "lambda"),
        (hosted, "legacy", "lambda"),
        (hosted, "lambda", "lambda"),
    )):
        scratch = root / f"window-{index}"
        scratch.mkdir(mode=0o700)
        port = unused_port()
        launch_env = env | {"TMPDIR": str(scratch), "GDK_BACKEND": "x11", "ANTIMATTER_PORT": str(port)}
        with launch([package / "antimatter"], root, launch_env) as (app, _):
            token = until(lambda: authority(scratch), "desktop window authority", 60)
            assert len(token) == 48 and token not in previous
            until(lambda: "close" in bridge(port, "desktop:window-state", token).get("windowActions", []),
                  "native window controls", 30)
            assert bridge(port, "surface:get") == expected
            other = "legacy" if expected == "lambda" else "lambda"
            bridge(port, "surface:set", other, status=403)
            for retired in previous:
                bridge(port, SELECT, retired, {"surface": other}, status=403)
            assert bridge(port, "surface:get") == expected
            assert bridge(port, SELECT, token, {"surface": selected}) == selected
            assert bridge(port, "surface:get") == selected
            previous.append(token)
            bridge(port, "desktop:window-action", "close", token)
            assert app.wait(timeout=30) == 0
        require_port_closed(port)
    print("Linux retained Lambda. A2E reopened classic and then Lambda. All prior window tokens were rejected.")


if __name__ == "__main__":
    parser = ArgumentParser(description=__doc__)
    parser.add_argument("linux", type=Path)
    parser.add_argument("hosted", type=Path)
    args = parser.parse_args()
    with TemporaryDirectory(prefix="antimatter-interface-") as directory:
        check(args.linux.resolve(strict=True), args.hosted.resolve(strict=True), Path(directory))
