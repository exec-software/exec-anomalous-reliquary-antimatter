#!/usr/bin/env python3
"""Inspect the shipped desktop declaration with Dimension and its Matrix bindings."""

from argparse import ArgumentParser
import os
from pathlib import Path
from subprocess import run
from tempfile import TemporaryDirectory


ROOT = Path(__file__).resolve().parents[1]
DECLARATION = ROOT / "lambda/dimension/antimatter.nildata"
DEFAULT_KIT = ROOT.parent / "exec-anomalous-dimension"


def check(kit: Path, sdk: Path, work: Path, declaration: Path = DECLARATION):
    dimension = kit / "dimension"
    env = dict(os.environ, NIL_SDK=str(sdk))

    def invoke(*args, success=True):
        result = run(args, cwd=work, env=env, capture_output=True, text=True, timeout=90)
        if (result.returncode == 0) != success:
            raise AssertionError(f"{args!r} exited with {result.returncode}\n{result.stdout}\n{result.stderr}")
        return result

    # Inspect the installed data file from a different directory, requiring
    # exact port directions and content types, including the output-only sent port.
    assert declaration.read_bytes() == DECLARATION.read_bytes(), f"Packaged declaration differs from source: {declaration}"
    menu = invoke(dimension, "reactor", declaration).stdout.splitlines()
    package = "co.antimatter.next"
    version = (ROOT / "version").read_text().strip()
    assert menu[0].split() == ["Antimatter", "Next", version,
                               package, "by", "Execute", "Software"], menu
    rows = [line.split() for line in menu[1:] if line.strip()]
    assert [r[:2] for r in rows if r[0] in ("card", "headless")] == [
        ["card", f"{package}.conversations"], ["card", f"{package}.transcript"],
        ["card", f"{package}.composer"], ["headless", f"{package}.settings"],
    ], rows
    assert [r for r in rows if r[0] in ("in", "out")] == [
        ["out", "chosen", "conversation"], ["in", "conversation", "conversation"],
        ["out", "reply", "text"], ["in", "prefill", "text"], ["out", "sent", "text"],
    ], rows
    assert [r[1] for r in rows if r[0] == "verb"] == ["select-interface"], rows
    assert [r[1:] for r in rows if r[0] == "view"] == [
        ["desk", "(default)", "Desk"], ["chat", "Chat"], ["focus", "Focus"],
    ], rows
    hit = invoke(dimension, "reactor", declaration, "SELECT-INTERFACE").stdout
    assert f"{package}.settings" in hit and "  card  " not in hit, hit

    # The package cannot supply personal views. Only the desktop owns those.
    invalid = work / "foreign layout.nildata"
    invalid.write_text(declaration.read_text().replace("default is true", "mine is true", 1))
    refused = invoke(dimension, "reactor", invalid, success=False)
    assert "invalid shipped view" in refused.stderr and not refused.stdout, refused

    program = work / "application smoke.nil"
    invoke(dimension, "build", Path(__file__).with_suffix(".matrix").resolve(), program, "anomalous.admission")
    result = invoke(sdk / "nilinterpreter", "--no-ai", "--strict-bounds", program, "--", declaration, version)
    assert result.stdout.strip() == "Antimatter Next views, five port plans, one-use approvals and revocable session receipts passed.", result
    print(result.stdout.strip())


def main():
    parser = ArgumentParser(description=__doc__)
    parser.add_argument("--dimension", type=Path, default=os.environ.get("DIMENSION_ROOT", DEFAULT_KIT),
                        help="Dimension checkout containing the dimension CLI")
    parser.add_argument("--sdk", type=Path, help="NIL SDK bin directory, defaulting to Dimension's pinned kit")
    parser.add_argument("--package", type=Path, help="Check the declaration installed in this Linux or A2E bundle")
    args = parser.parse_args()
    if not __debug__:
        parser.error("Python assertions must be enabled")
    kit = args.dimension.resolve(strict=True)
    sdk = (args.sdk or kit / ".execute/toolchain/nil-sdk/bin").resolve(strict=True)
    declaration = args.package / "share/antimatter/antimatter.nildata" if args.package else DECLARATION
    with TemporaryDirectory(prefix="antimatter dimension ") as directory:
        check(kit, sdk, Path(directory), declaration.resolve(strict=True))


if __name__ == "__main__":
    main()
