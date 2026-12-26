#!/usr/bin/env python3
"""Verify the pinned Vulkan companion using local bytes and static ELF metadata."""

from argparse import ArgumentParser
from hashlib import sha256
from pathlib import Path
from struct import pack
from tempfile import TemporaryDirectory
import json
import os
import subprocess

ROOT = Path(__file__).resolve().parents[1]
VENDOR = ROOT / "vendor/llama-vulkan"


def copy_runtime(source, destination, notices):
    return subprocess.run(
        ["node", ROOT / "scripts/package-llama-vulkan.mjs", source, destination, notices],
        capture_output=True, text=True, timeout=45,
    )


def verify(payload, notices):
    pinned = (VENDOR / "manifest.json").read_bytes()
    assert (payload / "manifest.json").read_bytes() == pinned
    manifest = json.loads(pinned)
    assert manifest["source"]["tag"] == "b12986"
    runtime = payload / "runtime"
    entries = manifest["files"]
    assert len(entries) == manifest["runtime"]["files"] == 62
    assert {path.name for path in runtime.iterdir()} == {entry["path"] for entry in entries}
    tree = sha256(manifest["runtime"]["hashPolicy"].encode() + b"\0")
    for entry in entries:
        candidate = runtime / entry["path"]
        assert candidate.is_file() and not candidate.is_symlink(), candidate
        assert bool(candidate.stat().st_mode & 0o111) == entry["executable"], candidate
        data = candidate.read_bytes()
        assert len(data) == entry["bytes"] and sha256(data).hexdigest() == entry["sha256"], candidate
        name = entry["path"].encode()
        tree.update(pack(">QQ", len(name), len(data)))
        tree.update(name)
        tree.update(data)
    assert tree.hexdigest() == manifest["runtime"]["sha256"]
    assert (notices / "LICENSE").read_bytes() == (runtime / "LICENSE").read_bytes()
    assert (notices / "THIRD_PARTY_NOTICES.txt").read_bytes() == (VENDOR / "THIRD_PARTY_NOTICES.txt").read_bytes()

    smoke = subprocess.run([runtime / "llama-server", "--version"], env={"PATH": "/usr/bin:/bin", "LC_ALL": "C"},
                           capture_output=True, text=True, check=True, timeout=20)
    assert "version: 1.1.1-dev (build 12986, commit 78ab1ed22)" in smoke.stdout + smoke.stderr

    for filename, dependency in (("llama-server", "libllama-server-impl.so"), ("libggml-vulkan.so", "libvulkan.so.1")):
        elf = subprocess.check_output(
            ["readelf", "-hdW", runtime / filename], text=True, env=os.environ | {"LC_ALL": "C"},
        )
        assert "ELF64" in elf and "Advanced Micro Devices X86-64" in elf, filename
        assert f"Shared library: [{dependency}]" in elf and "Library runpath: [$ORIGIN]" in elf, filename


def verify_source(source, room):
    destination = room / "vendor/llama-vulkan"
    notices = room / "licenses/llama-vulkan"
    result = copy_runtime(source, destination, notices)
    assert result.returncode == 0, result.stderr
    verify(destination, notices)

    manifest = json.loads((VENDOR / "manifest.json").read_bytes())
    first = manifest["files"][0]["path"]
    corrupt = room / "corrupt"
    (corrupt / "runtime").mkdir(parents=True)
    data = bytearray((source / "runtime" / first).read_bytes())
    data[-1] ^= 1
    (corrupt / "runtime" / first).write_bytes(data)
    rejected = room / "rejected"
    failure = copy_runtime(corrupt, rejected, room / "rejected-notices")
    assert failure.returncode != 0 and f"Runtime checksum mismatch for runtime/{first}" in failure.stderr
    assert not (rejected / "manifest.json").exists()


if __name__ == "__main__":
    parser = ArgumentParser(description=__doc__)
    path = lambda value: Path(value).resolve(strict=True)
    parser.add_argument("--source", type=path)
    parser.add_argument("--package", type=path)
    options = parser.parse_args()
    if options.source is None and options.package is None:
        parser.error("Choose an approved local Vulkan source directory or an ELF package.")
    if options.source is not None:
        with TemporaryDirectory(prefix="antimatter-vulkan-artifacts-") as directory:
            verify_source(options.source, Path(directory))
    if options.package is not None:
        verify(options.package / "vendor/llama-vulkan", options.package / "licenses/llama-vulkan")
    print("Verified the b12986 Vulkan runtime inventory, version, modes, license and ELF metadata.")
