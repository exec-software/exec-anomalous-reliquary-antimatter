#!/usr/bin/env python3
"""Check panel mesh locking across a real host restart and toggle setup in Chromium."""
import argparse
import json
from pathlib import Path
import subprocess
from tempfile import TemporaryDirectory

from elf_package import DEFAULT_PACKAGE, packaged_server, private_env
from model_studio_bridge import MODEL, OWNER, mesh, model, studio, upload
from movie_media import private_dir, put_private


def check_setup(node, root, chrome, report):
    script = Path(__file__).with_name("model_studio_setup.mjs")
    subprocess.run([node, script, root / "setup.js"], input=json.dumps(report), text=True, timeout=30, check=True)
    page = root / "setup.html"
    page.write_text('<!doctype html><main></main><script src="setup.js"></script>')
    result = subprocess.run([
        chrome, "--headless", "--no-sandbox", "--disable-background-networking", "--disable-component-update",
        "--no-first-run", "--no-proxy-server", "--host-resolver-rules=MAP * ~NOTFOUND", "--dump-dom",
        "--enable-logging=stderr", f"--user-data-dir={root / 'chrome'}", page.as_uri(),
    ], check=True, capture_output=True, text=True, timeout=30)
    assert 'data-test="passed"' in result.stdout, result.stderr[-1800:]


def verify(package, root, chrome):
    node = package / "vendor/nodejs/bin/node"
    exchange = private_dir(root / "exchange")
    put_private(exchange / "window-authority", OWNER.encode())
    env = private_env(root / "native") | {
        "ANTIMATTER_STATE_DIR": str(root / "profile"),
        "ANTIMATTER_FOLDER_EXCHANGE": str(exchange),
    }
    for phase in ("lock", "unlock"):
        with packaged_server(package, root, env, use_fixture_exchange=True) as port:
            if phase == "lock":
                check_setup(node, root, chrome, studio(port, "stack"))
                document = studio(port, "create", document=model(), revision=0)["document"]
                geometry = upload(port, b"v 0 0 0\nv 1 0 0\nv 0 1 0\nf 1 2 3\n", "obj", 0)
                studio(port, "commit", revision=0, document=document | {"meshes": [mesh(geometry)]})
            subprocess.run([node, Path(__file__).with_suffix(".mjs"),
                            str(port), OWNER, MODEL, phase], timeout=60, check=True)
            saved = studio(port, "read")["document"]["meshes"][0]
            assert saved["locked"] == (phase == "lock")
            assert saved["name"] == ("Triangle" if phase == "lock" else "Renamed")


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--package", type=Path, default=DEFAULT_PACKAGE)
    parser.add_argument("--chrome", default="/usr/bin/google-chrome")
    args = parser.parse_args()
    with TemporaryDirectory(prefix="studio-panel-") as directory:
        verify(args.package.resolve(), Path(directory), args.chrome)
    print("3D Studio setup totals, licence changes, mesh locks, restart, isolated unlock and history passed.")
