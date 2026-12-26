#!/usr/bin/env python3
"""Verify WORKFLOW.md hook process ownership in disposable Linux workspaces."""

from argparse import ArgumentParser
from pathlib import Path
import subprocess
from tempfile import TemporaryDirectory
import time

from elf_package import private_env
from movie_media import private_dir, put_private

ROOT = Path(__file__).resolve().parents[1]
STAGES = ("after_create", "before_run", "after_run", "before_remove")
SCOPE_SCRIPT = """if IFS= read -r data; then exit 25; fi
printf '%s\n' "$PWD" "$HOME" "$PATH" "$LANG" "${INHERITED_SECRET-unset}" > scope
printf 'PRIVATE-STDOUT'
printf 'PRIVATE-STDERR' >&2
"""
START_TREE = """printf ready > started
sleep 0.8 && printf orphan > late-output &
wait
"""


def verify(args, package, artifact):
    poison = package / "poison-bash-env"
    put_private(poison, b"printf 'unreviewed startup' > unreviewed\n")
    env = private_env(package / "runtime") | {
        "BASH_ENV": str(poison), "INHERITED_SECRET": "PRIVATE-INHERITED-SECRET",
        "PATH": str(package / "unused-host-bin"),
    }

    def run(case, stage, script, timeout=2000):
        parent = private_dir(package / (case + "-" + stage))
        root = private_dir(parent / "issue workspace")
        source = parent / "verified-script"
        put_private(source, script.encode())
        result = subprocess.run(
            [args.interpreter, "--no-ai", artifact, "--", root, parent, stage, case, source, str(timeout)],
            env=env, capture_output=True, text=True, timeout=12,
        )
        assert result.returncode == 0 and not result.stderr and "PRIVATE-" not in result.stdout, result
        return root, result.stdout.strip()

    for stage in STAGES:
        root, output = run("success", stage, SCOPE_SCRIPT)
        assert output == f"{stage} complete 0 0", output
        assert (root / "scope").read_text().splitlines() == [str(root), str(root), "/usr/bin:/bin", "C.UTF-8", "unset"]
        assert not (root / "unreviewed").exists()

    _, status = run("blank", "after_create", "  \n")
    assert status == "skipped", status
    _, status = run("exit", "after_run", "printf 'PRIVATE-ERROR' >&2\nexit 23")
    assert status == "after_run failed 23 0", status
    _, status = run("signal", "before_remove", "kill -TERM $$")
    assert status.split()[:2] == ["before_remove", "failed"] and status.endswith(" 15"), status
    _, status = run("overflow", "after_run", "/usr/bin/yes PRIVATE-CAPTURE", 2500)
    assert status.startswith("after_run output-limit "), status

    root, status = run("stale-start", "after_create", "touch denied")
    assert "workspace changed" in status and not (root / "denied").exists(), status
    unknown, status = run("unknown", "unsupported", "touch denied")
    assert status == "Unknown workflow hook stage." and not (unknown / "denied").exists(), status
    _, status = run("bad-timeout", "before_run", "exit 0", 0)
    assert "3600000 milliseconds" in status, status

    stopped = []
    for case, expected in (("timeout", "timeout"), ("cancel", "cancelled"), ("stale-poll", "workspace-changed")):
        root, status = run(case, "before_run", START_TREE, 200 if case == "timeout" else 3000)
        assert status.startswith(f"before_run {expected} "), status
        original = root.with_name("moved workspace") if case == "stale-poll" else root
        assert (original / "started").exists()
        stopped.extend([original, root])
    time.sleep(0.9)
    assert all(not (path / "late-output").exists() for path in stopped), stopped


def main():
    parser = ArgumentParser(description=__doc__)
    for argument in ("compiler", "interpreter", "stdlib", "web"):
        parser.add_argument("--" + argument, required=True, type=lambda item: Path(item).resolve(strict=True))
    args = parser.parse_args()
    with TemporaryDirectory(prefix="antimatter-workflow-hooks-") as folder:
        root = Path(folder).resolve()
        for encoding, flags in (("text", []), ("binary", ["--emit-binary-nil"])):
            artifact = root / (encoding + ".nil")
            subprocess.run([args.compiler, "--quiet", "--no-bundle", *flags, "-I", args.stdlib,
                            "-I", args.web / "src", "-I", ROOT / "backend", "-o", artifact,
                            ROOT / "tests/orchestrator_hooks.matrix"], check=True, timeout=30)
            verify(args, private_dir(root / encoding), artifact)
    print("Text/binary ELF passed hooked cwd, isolated environment, EOF, exit, timeout, cancel, redaction, and reap.")


if __name__ == "__main__":
    main()
