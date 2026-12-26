#!/usr/bin/env python3
"""Exercise Linux Vitals mount readings through the standalone interpreter."""

import json
import os
from pathlib import Path
import subprocess
import tempfile


ROOT = Path(__file__).resolve().parents[1]


def reference(rows):
    """Mirror the v55 filter and one-record-per-device ordering."""
    supported = set("ext2 ext3 ext4 xfs btrfs f2fs zfs vfat exfat ntfs ntfs3 apfs hfs".split())
    seen = set()
    wanted = []
    for row in rows:
        columns = row.split()
        if len(columns) < 3:
            continue
        device, mount, kind = columns[:3]
        if not device.startswith("/") or not mount.startswith("/") or mount.startswith("/boot") or kind not in supported:
            continue
        if device in seen:
            continue
        seen.add(device)
        mount = mount.replace(r"\040", " ")
        try:
            stats = os.statvfs(mount)
        except OSError:
            continue
        if stats.f_blocks > 0:
            wanted.append((device, mount, stats.f_blocks * stats.f_frsize))
    return wanted


def main():
    default_core = ROOT / "build/deps/nil"
    sdk = Path(os.environ.get("NIL_SDK", ROOT / "build/nil-sdk"))
    stdlib = Path(os.environ.get("NIL_STD", default_core / "nilstd/src"))
    compiler = Path(os.environ.get("NIL_COMPILER", sdk / "bin/nilcompiler"))
    interpreter = Path(os.environ.get("NIL_INTERPRETER", sdk / "bin/nilinterpreter"))
    with tempfile.TemporaryDirectory(prefix="vitals-mounts-") as scratch:
        directory = Path(scratch)
        artifact = directory / "vitals-mounts.nil"
        subprocess.run([
            compiler, "--quiet", "--no-bundle", "-I", stdlib, "-I", ROOT / "backend",
            "-o", artifact, ROOT / "tests/vitals_mounts.matrix",
        ], check=True, timeout=30)

        def read(*args):
            result = subprocess.run(
                [interpreter, "--no-ai", artifact, "--", *args],
                capture_output=True, text=True, check=True, timeout=15,
            )
            assert not result.stderr, result.stderr
            readings = json.loads(result.stdout)
            assert all(0 <= item["used"] <= item["total"] for item in readings), readings
            return [(item["device"], item["mount"], item["total"]) for item in readings]

        space = directory / 'drive with "spaces"'
        space.mkdir()
        escaped = str(space).replace(" ", r"\040")
        rows = [
            "proc /proc proc rw 0 0",
            "tmpfs /tmp tmpfs rw 0 0",
            "/dev/boot /boot ext4 rw 0 0",
            "/dev/boot-efi /boot/efi vfat rw 0 0",
            f"/dev/double {escaped} ext4 rw 0 0",
            "/dev/double / btrfs rw 0 0",
            f"/dev/missing {directory}/missing ext4 rw 0 0",
            "/dev/missing / ext4 rw 0 0",
            f"/dev/second\t{escaped}\tntfs3\trw\t0\t0",
            "/dev/prefix / ext4extra rw 0 0",
            "/dev/zero /proc ext4 rw 0 0",
            "/dev/short",
        ]
        fixture = directory / "mounts"
        fixture.write_text("\n".join(rows))
        assert read(fixture) == reference(rows)
        stats = os.statvfs(space)
        total = stats.f_frsize * stats.f_blocks
        assert read(fixture) == [("/dev/double", str(space), total), ("/dev/second", str(space), total)]
        fixture.write_text("")
        root = os.statvfs("/")
        assert read(fixture) == [("/", "/", root.f_frsize * root.f_blocks)]
        assert read() == reference(Path("/proc/mounts").read_text().splitlines())
    print("Vitals Mounts matched v55 filtering, ordering, escaped paths and filesystem metadata.")


if __name__ == "__main__":
    main()
