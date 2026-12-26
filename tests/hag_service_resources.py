#!/usr/bin/env python3
"""Check the read-only HAG service preflight with synthetic Linux resources."""

from argparse import ArgumentParser
from pathlib import Path
import subprocess
from tempfile import TemporaryDirectory

from elf_package import private_env


ROOT = Path(__file__).resolve().parents[1]
MANAGER = "The packaged HAG runtime needs systemd user cgroup support."
HELPER = "The packaged HAG startup helper could not be verified."


def synthetic_service_host(room):
    proc, cgroups = (room / name for name in ("proc", "cgroups"))
    (proc / "self").mkdir(parents=True)
    cgroups.mkdir()
    sentinel = room / "unexpected-launch"
    paths = {"FIXTURE_PROC": str(proc), "FIXTURE_CGROUP": str(cgroups)}
    for name in ("RUN", "CTL", "ENV", "SH"):
        executable = room / name.lower()
        executable.write_text(f"#!/bin/sh\ntouch '{sentinel}'\n")
        executable.chmod(0o700)
        paths[f"FIXTURE_{name}"] = str(executable)
    return paths


def verify(args, room):
    programs = []
    for binary in (False, True):
        program = room / f"prerequisites-{binary}.nil"
        flags = ["--emit-binary-nil"] if binary else []
        subprocess.run([args.compiler, "--quiet", "--no-bundle", *flags, "-I", args.stdlib, "-I", ROOT / "backend",
                        "-o", program, ROOT / "tests/hag_service_resources.matrix"], timeout=90, check=True)
        programs.append(program)

    paths = synthetic_service_host(room)
    proc, cgroups = (Path(paths[name]) for name in ("FIXTURE_PROC", "FIXTURE_CGROUP"))
    payload = room / "payload"
    (payload / "bin").mkdir(parents=True)
    mounts = proc / "self/mountinfo"
    controllers = cgroups / "cgroup.controllers"
    helper = payload / "bin/hag-private-launch"
    sentinel = room / "unexpected-launch"
    env = private_env(room / "environment") | paths | {"FIXTURE_PAYLOAD": str(payload)}

    def expect(expected, **paths):
        for program in programs:
            actual = subprocess.run([args.package / "bin/nilinterpreter", "--no-ai", "--memory-mode=safe", program],
                                    cwd=room, env=env | paths, capture_output=True, text=True, timeout=10, check=True)
            assert actual.stdout == expected + "\n" and not actual.stderr, (expected, actual)
            assert not sentinel.exists()

    expect(HELPER)
    pinned = (ROOT / "scripts/hag-private-launch.sh").read_bytes()
    helper.write_bytes(pinned + b"\n")
    expect(HELPER)
    other_helper = room / "helper"
    other_helper.write_bytes(pinned)
    helper.unlink()
    helper.symlink_to(other_helper)
    expect(HELPER)
    helper.unlink()
    helper.write_bytes(pinned)
    expect(MANAGER)

    unified = f"31 25 0:33 / {cgroups} rw,nosuid,nodev,noexec shared:7 - cgroup2 cgroup rw\n"
    mounts.write_text(f"30 25 0:32 / {proc} rw - proc proc rw\n" + unified)
    controllers.write_text("pids cpu memory cpuset\n")
    expect("resources verified")
    for name in ("RUN", "CTL", "ENV", "SH"):
        executable = Path(env[f"FIXTURE_{name}"])
        executable.chmod(0o600)
        expect(MANAGER)
        executable.chmod(0o700)
    alias = room / "alias"
    alias.symlink_to(cgroups, target_is_directory=True)
    expect(MANAGER, FIXTURE_CGROUP=str(alias))

    for mountinfo in (unified.replace("cgroup2", "cgroup"), unified.replace(f"/ {cgroups}", f"/other {cgroups}"),
                      unified.replace(str(cgroups), str(room / "another")), unified + unified,
                      unified.replace(" - ", " invalid "), "x" * 1048577):
        mounts.write_text(mountinfo)
        expect(MANAGER)
    mounts.write_text(unified)
    for listed in ("cpu pids\n", "cpu memory pids pids\n", "cpu memory pids\x00\n", "x" * 1025):
        controllers.write_text(listed)
        expect(MANAGER)
    controllers.unlink()
    (room / "external-controllers").write_text("cpu memory pids\n")
    controllers.symlink_to(room / "external-controllers")
    expect(MANAGER)


if __name__ == "__main__":
    parser = ArgumentParser(description=__doc__)
    for name in ("compiler", "package", "stdlib"):
        parser.add_argument(f"--{name}", required=True, type=lambda path: Path(path).resolve(strict=True))
    with TemporaryDirectory(prefix="am-hag-service-") as directory:
        verify(parser.parse_args(), Path(directory))
    print("HAG service prerequisites verified through text and binary NIL routes.")
