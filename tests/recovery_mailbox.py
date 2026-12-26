#!/usr/bin/env python3
"""Verify a concurrent valid replacement and unsafe Recovery mailbox entries with the ELF interpreter."""

from argparse import ArgumentParser
import json
from pathlib import Path
import subprocess
from tempfile import TemporaryDirectory

from elf_package import private_env
from movie_media import private_dir, put_private


SOURCE = Path(__file__).resolve().parent
IDENTIFIER = "12345678-1234-4678-8234-123456789123"
FRAME = "recovery-inference-frame.json"
REFUSED = "The private Recovery inference mailbox changed or could not be read."
SWAPPED = "Fixture published the next Recovery frame."

# The shim runs only in the test interpreter, and matches that fixture's opened
# directory. It makes the publication boundary deterministic without sleeps.
PUBLISH = r"""
#define _GNU_SOURCE
#include <dlfcn.h>
#include <stdio.h>
#include <stdlib.h>
#include <string.h>
#include <sys/stat.h>

static void publish(int directory, const char *destination, unsigned observation) {
    char staged[32];
    snprintf(staged, sizeof staged, "next-%u.json", observation);
    if (renameat(directory, staged, directory, destination) == 0)
        fputs("Fixture published the next Recovery frame.\n", stderr);
}

int fstatat(int directory, const char *name, struct stat *entry, int flags) {
    int (*inspect)(int, const char *, struct stat *, int) = dlsym(RTLD_NEXT, "fstatat");
    static unsigned observations;
    struct stat target, opened;
    const char *room = getenv("AM_RECOVERY_FIXTURE_ROOM");
    const char *stage = getenv("AM_RECOVERY_FIXTURE_STAGE");
    if (room == NULL || stage == NULL || strcmp(name, "recovery-inference-frame.json") ||
        stat(room, &target) || fstat(directory, &opened) ||
        target.st_dev != opened.st_dev || target.st_ino != opened.st_ino)
        return inspect(directory, name, entry, flags);

    const unsigned observation = ++observations;
    if (!strcmp(stage, "snapshot") && observation == 3)
        publish(directory, name, observation);
    const int result = inspect(directory, name, entry, flags);
    if (!result && !strcmp(stage, "probe"))
        publish(directory, name, observation);
    return result;
}
"""


def frame(phase):
    return json.dumps({"id": IDENTIFIER, "phase": phase, "content": "", "error": ""}).encode()


def verify(interpreter, artifact, root, shim):
    env = private_env(root / "runtime")

    def poll(room, expected, stage=None, replacements=0, exit_code=0):
        environment = env.copy()
        if stage:
            environment |= {"LD_PRELOAD": str(shim), "AM_RECOVERY_FIXTURE_ROOM": str(room),
                            "AM_RECOVERY_FIXTURE_STAGE": stage}
        result = subprocess.run([interpreter, artifact, room, IDENTIFIER], env=environment,
                                text=True, capture_output=True, timeout=10)
        assert (result.returncode, result.stdout.strip()) == (exit_code, expected), result
        assert result.stderr.count(SWAPPED) == replacements, result.stderr

    for name, observation in (("probe", 1), ("snapshot", 3)):
        room = private_dir(root / name)
        put_private(room / FRAME, frame("running"))
        put_private(room / f"next-{observation}.json", frame("cancelled"))
        poll(room, "cancelled", name, 1)

    churn = private_dir(root / "repeated-churn")
    put_private(churn / FRAME, frame("running"))
    for observation in (1, 3, 5, 7):
        put_private(churn / f"next-{observation}.json", frame("cancelled"))
    poll(churn, REFUSED, "probe", 3, 2)

    empty = private_dir(root / "empty")
    poll(empty, "no frame")

    unsafe = private_dir(root / "unsafe")
    put_private(unsafe / FRAME, frame("running"))
    wide = unsafe / "next-1.json"
    put_private(wide, frame("cancelled"))
    wide.chmod(0o644)
    poll(unsafe, REFUSED, "probe", 1, 2)
    (unsafe / FRAME).unlink()
    (unsafe / FRAME).symlink_to(root / "probe" / FRAME)
    poll(unsafe, REFUSED, exit_code=2)
    (unsafe / FRAME).unlink()
    put_private(unsafe / FRAME, b'{"phase":"\xff"}')
    poll(unsafe, REFUSED, exit_code=2)


if __name__ == "__main__":
    parser = ArgumentParser(description=__doc__)
    for argument in ("compiler", "interpreter", "stdlib"):
        parser.add_argument("--" + argument, type=lambda path: Path(path).resolve(strict=True), required=True)
    options = parser.parse_args()
    with TemporaryDirectory(prefix="antimatter-recovery-mailbox-") as sandbox:
        root = Path(sandbox)
        hook = root / "fixture.c"
        hook.write_text(PUBLISH, encoding="utf-8")
        shim = root / "fixture.so"
        subprocess.run(["cc", "-shared", "-fPIC", "-Wall", "-Wextra", "-Werror", "-o", shim, hook, "-ldl"],
                       check=True, timeout=15)
        for name, flags in (("text", []), ("binary", ["--emit-binary-nil"])):
            artifact = root / (name + ".nil")
            subprocess.run([options.compiler, "--quiet", "--no-bundle", *flags, "-I", options.stdlib,
                            "-I", SOURCE.parent / "backend", "-o", artifact, SOURCE / "recovery_mailbox.matrix"],
                           check=True, timeout=25)
            verify(options.interpreter, artifact, private_dir(root / name), shim)
    print("Recovery verified bounded resampling after concurrent publication and refusal of unsafe slots.")
