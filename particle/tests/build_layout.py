#!/usr/bin/env python3
# Copyright (C) MMVIII - MMXXVI Execute Software.  All rights reserved.
"""Check the paths Particle passes to the compiler without building NIL."""

import os
from pathlib import Path
import shutil
import subprocess
from tempfile import TemporaryDirectory


def write(path, content="", *, executable=False):
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(content)
    if executable:
        path.chmod(0o700)


def check(root):
    project = root / "antimatter/particle"
    script = project / "scripts/build.sh"
    script.parent.mkdir(parents=True)
    shutil.copy(Path(__file__).resolve().parents[1] / "scripts/build.sh", script)
    write(project / "tests/run_tests.py")
    write(project / "build/make-docs", "#!/bin/sh\nexit 0\n", executable=True)
    calls = project / "build/calls"

    def sources(name, compiler):
        framework, shell, web = (root / (name + suffix) for suffix in ("", "-shell", "-web"))
        write(framework / compiler,
              '#!/bin/sh\nprintf "%s\\n" "$0" "$@" >> build/calls\n', executable=True)
        write(framework / "nilstd/src/prelude.ny")
        (shell / "src/nilshell").mkdir(parents=True)
        (web / "src/nilweb").mkdir(parents=True)
        return framework, shell, web, compiler

    def run(expected, **overrides):
        calls.unlink(missing_ok=True)
        result = subprocess.run([script], cwd=root, capture_output=True, text=True, timeout=10,
                                env={"PATH": os.environ["PATH"], "HOME": str(root), **overrides})
        if expected is None:
            assert result.returncode == 1 and not calls.exists(), result
            return result.stderr
        assert result.returncode == 0, result
        framework, shell, web, compiler = expected
        paths = [Path(item).resolve() for item in calls.read_text().splitlines() if item.startswith("/")]
        program = [framework / compiler, framework / "nilstd/src", shell / "src"]
        assert paths == program + (program + [web / "src"] if web else []), paths

    legacy = sources("exec-nil-framework", "build/bin/nilcompiler")
    run(legacy)
    current = sources("exec-nilf", "build/cmake/bin/nilcompiler")
    run(current)
    run(legacy, NIL_FRAMEWORK=legacy[0], NIL_SHELL=legacy[1], NIL_WEB=legacy[2])
    run((*current[:2], None, current[3]), NIL_WEB=root / "absent")
    assert "NIL_FRAMEWORK" in run(None, NIL_FRAMEWORK=root / "absent")
    assert "NIL_SHELL" in run(None, NIL_SHELL=root / "absent")
    write(current[0] / "nilf.units.json", "{}")
    (current[0] / "nilstd/src/prelude.ny").unlink()
    assert "git submodule update --init --recursive" in run(None)


if __name__ == "__main__":
    with TemporaryDirectory(prefix="particle build ") as directory:
        check(Path(directory))
    print("Particle checkout discovery, overrides and submodule diagnostics passed.")
