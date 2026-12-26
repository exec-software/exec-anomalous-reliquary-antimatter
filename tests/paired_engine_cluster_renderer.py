#!/usr/bin/env python3
"""Exercise paired Cluster controls in the packaged renderer with private bridge responses."""

from argparse import ArgumentParser
import os
from pathlib import Path
import subprocess
from tempfile import TemporaryDirectory

from elf_package import HOST, bridge, packaged_server, private_env
from movie_media import private_dir, put_private
from movie_workbench import OWNER
from remote_desktop_view import chromium


def verify(package, browser, room):
    profile = private_dir(room / "profile")
    exchange = private_dir(room / "window")
    put_private(exchange / "window-authority", OWNER.encode())
    env = private_env(room / "native") | {
        "ANTIMATTER_STATE_DIR": str(profile), "ANTIMATTER_FOLDER_EXCHANGE": str(exchange),
    }
    with packaged_server(package, room, env, use_fixture_exchange=True) as port, chromium(room, browser) as debugger:
        bridge(port, "setup:complete")
        subprocess.run(
            ["node", Path(__file__).with_name("paired_engine_cluster_renderer.mjs"), debugger, f"http://{HOST}:{port}/"],
            env=os.environ | {"FIXTURE_OWNER": OWNER}, timeout=85, check=True,
        )


if __name__ == "__main__":
    parser = ArgumentParser(description=__doc__)
    parser.add_argument("--package", type=Path, required=True)
    parser.add_argument("--browser", default="/usr/bin/google-chrome")
    args = parser.parse_args()
    with TemporaryDirectory(prefix="am-paired-engine-ui-", dir="/tmp") as folder:
        verify(args.package.resolve(strict=True), args.browser, Path(folder))
