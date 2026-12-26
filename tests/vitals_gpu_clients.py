#!/usr/bin/env python3
"""Check DRM fdinfo attribution and real symbolic-link reads in NIL."""

import json
import os
from pathlib import Path
import subprocess
import tempfile


ROOT = Path(__file__).resolve().parents[1]


def process(root, pid, name, cgroup):
    path = root / str(pid)
    (path / "fd").mkdir(parents=True)
    (path / "fdinfo").mkdir()
    (path / "comm").write_text(name + "\n", encoding="utf-8")
    (path / "cgroup").write_text(cgroup, encoding="utf-8")
    return path


def fd(process_path, descriptor, target, pci_slot, vram=None, gtt=None):
    (process_path / "fd" / str(descriptor)).symlink_to(target)
    contents = f"drm-pdev:\t{pci_slot}\n"
    if vram is not None:
        contents += f"drm-memory-vram:\t{vram} KiB\n"
    if gtt is not None:
        contents += f"drm-memory-gtt:\t{gtt} KiB\n"
    (process_path / "fdinfo" / str(descriptor)).write_text(contents, encoding="utf-8")


def check(compiler, interpreter, stdlib):
    with tempfile.TemporaryDirectory(prefix="antimatter-drm-attribution-") as scratch:
        root = Path(scratch)
        proc = root / "proc fixture λ"
        first = process(proc, 101, "Fixture engine λ", "2:cpu:/legacy\n0::/user.slice/fixture.service\n")
        second = process(proc, 22, "Small client", "0::/user.slice/terminal.scope\n")
        ordinary = process(proc, 5, "Ordinary file", "")
        fd(first, 3, "/dev/dri/renderD128", "0000:03:00.0", 1024, 4096)
        fd(first, 4, "/dev/dri/renderD128", "0000:03:00.0", 2048, 3072)
        fd(first, 5, "/dev/dri/renderD129", "0000:04:00.0", 512, 0)
        fd(second, 1, "/dev/dri/card0", "0000:03:00.0", 0)
        fd(ordinary, 3, "/tmp/fake-renderD128", "0000:05:00.0", 65536, 65536)
        fd(ordinary, 4, "/dev/dri-wrong/renderD128", "0000:05:00.0", 65536, 65536)
        fd(ordinary, 5, "/dev/dri/renderD130", "0000:05:00.0", "malformed")
        (ordinary / "fd" / "8").write_text("/dev/dri/renderD128")
        program = root / "drm-contract.nil"
        for options in ([], ["--emit-binary-nil"]):
            subprocess.run([compiler, "--quiet", "--no-bundle", *options, "-I", stdlib,
                            "-I", ROOT / "backend", "--output", program,
                            ROOT / "tests/vitals_gpu_clients.matrix"], check=True, timeout=30)
            output = subprocess.check_output([interpreter, "--no-ai", program, "--", proc],
                                             text=True, timeout=8)
            assert json.loads(output) == [
                {"pid":101, "name":"Fixture engine λ", "unit":"fixture.service", "vram":2560 * 1024, "gtt":4096 * 1024},
                {"pid":22, "name":"Small client", "unit":None, "vram":0, "gtt":None},
            ], output


if __name__ == "__main__":
    bin_path = Path(os.environ.get("NIL_SDK", ROOT / "build/nil-sdk")) / "bin"
    stdlib = Path(os.environ.get("NIL_STD", ROOT / "build/deps/nil/nilstd/src"))
    check(Path(os.environ.get("NIL_COMPILER", bin_path / "nilcompiler")),
          Path(os.environ.get("NIL_INTERPRETER", bin_path / "nilinterpreter")), stdlib)
    print("DRM clients matched PID, GPU, deduplication, nullable counters and systemd unit fixtures.")
