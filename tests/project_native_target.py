#!/usr/bin/env python3
"""Qualify the standalone Code Native target with a guarded NIL SDK."""

import argparse
from pathlib import Path
import stat
from tempfile import TemporaryDirectory

from elf_package import packaged_server, private_env
from project_creation import begin_create, choose_parent
from project_run import Run
from project_workflow import finish, run_project
from smoke import bridge


def verify(package, sdk, root):
    parent = root / "Project parent"
    parent.mkdir()
    environment = private_env(root / "environment") | {
        "ANTIMATTER_STATE_DIR": str(root / "profile"), "NIL_SDK_PATH": str(sdk),
    }
    with packaged_server(package, root, environment) as port:
        picker = choose_parent(port, parent)
        created = finish(port, begin_create(port, picker, "Matrix target", "matrix"))
        project = Path(created["root"])
        entry = created["entry"]
        opened = bridge(port, "env:open", str(project), None)
        scope = (str(project), "", opened["identity"])
        description = run_project(port, scope, "describe", entry)
        assert description["guardedNative"] is True and description["language"] == "matrix", description
        built = run_project(port, scope, "build", entry, "native")
        artifact = Path(description["nativeOutput"])
        assert built["success"] and built["artifact"] == str(artifact), built
        binary = artifact.read_bytes()
        assert binary.startswith(b"\x7fELF") and stat.S_IMODE(artifact.stat().st_mode) == 0o700

        def run(target):
            request = bridge(port, "nil-project:start", "run", description["projectFile"], *scope, target,
                             {"columns": 80, "rows": 24})
            return Run(port, request)

        native = run("native")
        assert native.state["terminal"] and native.state["spec"]["label"].endswith("(Native)"), native.state
        assert native.wait_for_exit()["code"] == 0 and "Hello from Matrix" in native.stdout, native.stdout
        source = project / entry
        good_source = source.read_text()
        source.write_text(good_source.replace("give 0", "give missing_native_value"))
        # A compile error must never launch the previous executable.
        failure = run("native")
        assert failure.wait_for_exit()["code"] != 0 and "Hello from Matrix" not in failure.stdout
        assert artifact.read_bytes() == binary
        source.write_text(good_source)

        vm = run_project(port, scope, "build", entry, "vm")
        assert vm["success"] and vm["artifact"] == description["vmOutput"], vm
        vm_process = run("vm")
        assert vm_process.wait_for_exit()["code"] == 0 and "Hello from Matrix" in vm_process.stdout


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    for argument in ("package", "sdk"):
        parser.add_argument("--" + argument, required=True, type=lambda value: Path(value).resolve(strict=True))
    options = parser.parse_args()
    with TemporaryDirectory(prefix="antimatter-native-project-target-") as scratch:
        verify(options.package, options.sdk, Path(scratch))
    print("Code created a Matrix starter and built and ran both Native ELF and VM targets in the verified workspace.")
