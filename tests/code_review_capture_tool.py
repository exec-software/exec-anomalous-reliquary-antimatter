#!/usr/bin/env python3
"""Verify the model Code Review capture book with private registered workspaces."""

import argparse
from pathlib import Path
import subprocess
from tempfile import TemporaryDirectory

from code_review import prepare_repo
from elf_package import bridge, packaged_server, private_env
from workspace_bridge import create_threads, pick

SOURCE = Path(__file__).resolve().parent.parent


def verify(args, root):
    artifact = root / "capture-probe.nil"
    subprocess.run([args.compiler, "--quiet", "--emit-binary-nil", "--no-bundle", "-I", args.stdlib,
                    "-I", args.web / "src", "-I", SOURCE / "backend", "-o", artifact,
                    SOURCE / "tests/code_review_capture_tool.matrix"], check=True, timeout=60)
    profile = root / "profile"
    repo = root / "Fixture repository"
    prepare_repo(repo)
    other = root / "Other project"
    other.mkdir()
    index_bytes = (repo / ".git/index").read_bytes()
    selection = repo / "selection.ny"
    selection.write_text("header\nSYNTHETIC_PRIVATE_SOURCE\nselected λ\nfooter\n")
    # Keep the selected-file fixture outside the independent set of Git working changes.
    (repo / ".git/info/exclude").write_text("selection.ny\noutside-link\n")
    (other / "private.txt").write_text("PRIVATE_EXTERNAL_SENTINEL")
    (repo / "outside-link").symlink_to(other / "private.txt")
    env = private_env(root / "env") | {"ANTIMATTER_STATE_DIR": str(profile)}
    env["PATH"] = "/usr/bin:/bin"
    with packaged_server(args.package, root, env) as port:
        create_threads(port, "review-tool-fixture", "other-review-tool-fixture")
        assert pick(port, str(repo), "review-tool-fixture") == str(repo)
        assert pick(port, str(other), "other-review-tool-fixture") == str(other)
        assert bridge(port, "code-review:list", str(other)) == []
    subprocess.run([args.package / "bin/nilinterpreter", "--no-ai", "--memory-mode=safe", artifact, "--",
                    profile, repo, other], cwd=root, env=env, check=True, timeout=40)
    records = list(profile.glob("code-review-*/*.json"))
    assert len(records) == 2
    assert all(path.stat().st_mode & 0o777 == 0o600 for path in records)
    assert all(b"PRIVATE_EXTERNAL_SENTINEL" not in path.read_bytes() for path in records)
    assert (repo / ".git/index").read_bytes() == index_bytes


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    for name in ("package", "compiler", "stdlib", "web"):
        parser.add_argument("--" + name, required=True, type=lambda value: Path(value).resolve(strict=True))
    with TemporaryDirectory(prefix="am-review-capture-") as directory:
        verify(parser.parse_args(), Path(directory))
