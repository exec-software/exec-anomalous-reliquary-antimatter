#!/usr/bin/env python3
"""Check installed-font enumeration and fixed-width classes against local Fontconfig."""

import argparse
from pathlib import Path
import re
import subprocess
import tempfile
import time

from elf_package import packaged_server, private_env
from smoke import bridge, serve


def expected_families(env):
    executable = Path("/usr/bin/fc-list")
    if not executable.is_file():
        return {}
    listing = subprocess.check_output([executable, "--format=%{family}\\t%{spacing}\\n"], env=env,
                                      text=True, timeout=5)
    entries = {}
    for line in listing.splitlines():
        aliases, _, spacing = line.partition("\t")
        family = aliases.split(",", 1)[0].strip()
        fixed = "100" in spacing.split(",")
        if not re.fullmatch(r"[A-Za-z0-9][A-Za-z0-9 ._+\-]{0,63}", family) or "  " in family:
            continue
        if family in entries or len(entries) < 2000:
            entries[family] = entries.get(family, False) or fixed
    return entries


def check(root, package):
    env = private_env(root / "runtime") | {"ANTIMATTER_STATE_DIR": str(root / "profile")}
    expected = expected_families(env)
    host = packaged_server(package, root, env) if package else serve(root / "profile", env)
    with host as port:
        bridge(port, "fonts:list", {"command": "unexpected"}, status=400)
        status = bridge(port, "fonts:list")
        deadline = time.monotonic() + 6
        while not status["done"] and time.monotonic() < deadline:
            time.sleep(0.06)
            status = bridge(port, "fonts:list")
        assert status["done"], status
        families = status["families"]
        assert len(families) == len(expected), (len(families), len(expected))
        assert {entry["family"]: entry["monospace"] for entry in families} == expected
        assert bridge(port, "fonts:list") == status
    print(f"System font enumeration and caching passed for {len(expected)} families.")


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--package", type=Path, help="Test a relocated standalone ELF bundle")
    options = parser.parse_args()
    with tempfile.TemporaryDirectory(prefix="antimatter-system-fonts-") as temporary:
        check(Path(temporary), options.package and options.package.resolve())
