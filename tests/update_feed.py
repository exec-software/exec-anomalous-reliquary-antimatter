#!/usr/bin/env python3
"""Check disposable buildd update feeds through a standalone NIL fixture."""

from argparse import ArgumentParser
from copy import deepcopy
from hashlib import sha256
import json
from pathlib import Path
import subprocess
from tempfile import TemporaryDirectory

from elf_package import private_env


ROOT = Path(__file__).resolve().parents[1]
VERSION = "v2.1.0-alpha.10+lab"
INSTALLER = f"Antimatter-Next-{VERSION}-linux-x86_64.tar.gz"
FOLDER = "builds/20261203T110000Z__v2.1.0__BLD-7"
DIGEST = sha256(b"metadata-only ELF fixture archive").hexdigest()
NOTES = "# Antimatter Next\n\nA verified local fixture.\n".encode()
LIMIT = 1024 * 1024


def manifest(project="antimatter-next"):
    return {
        "schema": "execute.buildd/latest-v2",
        "project": project,
        "latest": {
            "build_id": "BLD-7", "version": VERSION, "relative_path": FOLDER,
            "git_ref": VERSION, "commit": "abc123456789", "published_at": "2026-12-03T11:00:00Z",
            "artifacts": [
                {"name": INSTALLER, "relative_path": f"artifacts/{INSTALLER}", "size": 42, "sha256": DIGEST.upper()},
                {"name": "RELEASE_NOTES.md", "relative_path": "artifacts/RELEASE_NOTES.md",
                 "size": len(NOTES), "sha256": sha256(NOTES).hexdigest()},
                {"name": "Antimatter-23.0.0-linux-x86_64.tar.gz", "relative_path": "artifacts/Antimatter-23.0.0-linux-x86_64.tar.gz",
                 "size": 123, "sha256": "a" * 64},
            ],
        },
    }


def write_feed(feed, document, pad_to=None):
    encoded = json.dumps(document, separators=(",", ":")).encode()
    if pad_to is not None:
        assert len(encoded) <= pad_to
        encoded += b" " * (pad_to - len(encoded))
    (feed / "latest.json").write_bytes(encoded)


def compile_fixture(compiler, stdlib, artifact, binary):
    flags = ["--emit-binary-nil"] if binary else []
    subprocess.run([
        compiler, *flags, "--quiet", "--no-bundle", "-I", stdlib, "-I", ROOT / "backend",
        "--output", artifact, ROOT / "tests/update_feed.matrix",
    ], cwd=artifact.parent, check=True, timeout=25)


def check(interpreter, artifact, room):
    env = private_env(room / "runtime")
    feed = room / "feed"
    notes = feed / FOLDER / "artifacts/RELEASE_NOTES.md"
    notes.parent.mkdir(parents=True, mode=0o700)
    notes.write_bytes(NOTES)
    baseline = manifest()

    def run(version="2.1.0-alpha.9", *, root=feed, replacement=""):
        result = subprocess.run([
            interpreter, "--no-ai", artifact, "--", root, version, replacement,
        ], cwd=room, env=env, text=True, capture_output=True, check=True, timeout=10)
        return result.stdout.strip()

    def error(fragment, document=None):
        if document is not None:
            write_feed(feed, document)
        result = run()
        assert result.startswith("ERROR ") and fragment in result and str(room) not in result, result

    write_feed(feed, baseline)
    result = json.loads(run())
    assert result == {
        "project": "antimatter-next", "version": VERSION, "buildId": "BLD-7", "commit": "abc123456789",
        "relativePath": f"{FOLDER}/artifacts/{INSTALLER}", "size": 42, "sha256": DIGEST,
        "notes": NOTES.decode(),
    }
    assert run("2.1.0-alpha.10+different") == "CURRENT"
    assert run("2.1.0") == "CURRENT"
    assert run("nightly").startswith("ERROR The running application")

    for project in ("antimatter-next", "antimatter"):
        alternate = manifest(project)
        write_feed(feed, alternate)
        assert json.loads(run())["project"] == project
        alternate["latest"]["artifacts"].pop(0)
        error("no compatible Antimatter Next", alternate)

    for build_folder in ("../outside", "/absolute", "builds", "builds/../other", "builds//wrong", "builds/./wrong", "builds/missing"):
        invalid = manifest()
        invalid["latest"]["relative_path"] = build_folder
        error("published", invalid)
    for reference in ("../asset", "/absolute", "artifacts/../../bad", r"artifacts\x", "artifacts//duplicate", "artifacts/./duplicate"):
        invalid = manifest()
        invalid["latest"]["artifacts"][0]["relative_path"] = reference
        error("artifact name or path", invalid)

    for key, value, expected in (
        ("name", "Antimatter-Next-v2.1.1-linux-x86_64.tar.gz", "no compatible"),
        ("name", f"Antimatter-Next-{VERSION}-linux-aarch64.tar.gz", "no compatible"),
        ("name", "Antimatter-23.0.0-linux-x86_64.AppImage", "no compatible"),
        ("relative_path", "artifacts/Antimatter-23.0.0-linux-x86_64.tar.gz", "package metadata"),
        ("size", 0, "package metadata"),
        ("size", 1.5, "invalid byte count"),
        ("size", 2 ** 53, "invalid byte count"),
        ("size", "42", "invalid byte count"),
        ("sha256", "z" * 64, "invalid SHA-256"),
    ):
        invalid = manifest()
        invalid["latest"]["artifacts"][0][key] = value
        error(expected, invalid)

    duplicated = manifest()
    duplicated["latest"]["artifacts"].append(deepcopy(duplicated["latest"]["artifacts"][0]))
    error("more than once", duplicated)
    wrong_version = manifest()
    wrong_version["latest"]["version"] = "nightly"
    error("semantic version", wrong_version)
    error("unsupported latest.json schema", {**baseline, "schema": "execute.buildd/latest-v1"})
    error("does not describe Antimatter Next", {**baseline, "project": "other"})

    write_feed(feed, baseline)
    notes.write_bytes(NOTES + b"tampered")
    assert json.loads(run())["notes"] is None
    notes.write_bytes(NOTES)
    bad_size = manifest()
    bad_size["latest"]["artifacts"][1]["size"] = len(NOTES) + 1
    write_feed(feed, bad_size)
    assert json.loads(run())["notes"] is None

    # Even matching notes metadata cannot admit malformed UTF-8 or oversized content.
    for content in (b"\xff", b"x" * (256 * 1024 + 1)):
        notes.write_bytes(content)
        oversize = manifest()
        oversize["latest"]["artifacts"][1].update(size=len(content), sha256=sha256(content).hexdigest())
        write_feed(feed, oversize)
        assert json.loads(run())["notes"] is None
    notes.write_bytes(NOTES)

    write_feed(feed, baseline, LIMIT)
    assert json.loads(run())["notes"] == NOTES.decode()
    write_feed(feed, baseline, LIMIT + 1)
    error("read latest.json")
    (feed / "latest.json").write_bytes(b"{")
    error("not valid JSON")
    (feed / "latest.json").write_bytes(b"\xff")
    error("not valid UTF-8")

    alternate = room / "alternate"
    (alternate / FOLDER / "artifacts").mkdir(parents=True)
    write_feed(alternate, baseline)
    (feed / "latest.json").unlink()
    (feed / "latest.json").symlink_to(alternate / "latest.json")
    error("read latest.json")
    (feed / "latest.json").unlink()
    write_feed(feed, baseline)
    notes.unlink()
    outside_notes = room / "outside-notes.md"
    outside_notes.write_bytes(NOTES)
    notes.symlink_to(outside_notes)
    assert json.loads(run())["notes"] is None

    (feed / FOLDER).rename(feed / "saved-build")
    (feed / FOLDER).symlink_to(alternate / FOLDER, target_is_directory=True)
    error("published build folder")
    (feed / FOLDER).unlink()
    (feed / "saved-build").rename(feed / FOLDER)
    assert run(root=room / "not-found").startswith("ERROR The selected release feed")
    assert run(replacement=alternate).startswith("ERROR Could not safely read latest.json")


def main():
    parser = ArgumentParser(description=__doc__)
    parser.add_argument("compiler", type=Path)
    parser.add_argument("interpreter", type=Path)
    parser.add_argument("stdlib", type=Path)
    args = parser.parse_args()
    with TemporaryDirectory(prefix="antimatter-update-feed-") as temporary:
        room = Path(temporary)
        for profile in ("textual", "binary"):
            fixture = room / profile
            fixture.mkdir()
            artifact = fixture / "update-feed.nil"
            compile_fixture(args.compiler.resolve(), args.stdlib.resolve(), artifact, profile == "binary")
            check(args.interpreter.resolve(), artifact, fixture)
    print("Standalone update feed checks passed on textual and binary NIL.")


if __name__ == "__main__":
    main()
