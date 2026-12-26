#!/usr/bin/env python3
"""Exercise loose Ny, Matrix, and compiled NIL files through the Code bridge."""

import argparse
from hashlib import sha256
import json
from pathlib import Path
import shutil
import signal
import tempfile

from elf_package import packaged_server, private_env
from project_run import Run, install_sleeping_tool, verify_gone, wait_for_pid
from project_terminal import start_terminal, write_terminal
from project_workflow import begin, finish, make_workspace, manifest, prepare_sdk, run_project
from smoke import bridge, request, serve


NY_PATH = "Ny folder Ω/main.ny"
MATRIX_PATH = "Matrix folder #/main.matrix"
MATRIX_ALIAS = "Matrix folder #/alias.mat"
NIL_PATH = "existing artifact Ω.nil"
PROMPT = "Standalone input> "
MATRIX_MESSAGE = "Standalone Matrix λ 🧪"
GREETING = "résumé λ 🧪"
NY_SOURCE = '''module standalone_ny

import nil.std.io

fn main() -> i32
    nil::std::io::writeln(nil::std::io::read_text("workspace-greeting").unwrap())
    nil::std::io::write("Standalone input> ")
    nil::std::io::flush()
    let response = nil::std::io::read_line()
    nil::std::io::write_text("received-input", response).unwrap()
    nil::std::io::writeln("Standalone received [" + response + "]")
    return 7
end fn
'''
MATRIX_SOURCE = '''book standalone-matrix

main returns override integer begin paragraph
    say "Standalone Matrix λ 🧪"
    give 0
end paragraph
'''


def prepare_standalone_workspace(workspace):
    (workspace / NY_PATH).parent.mkdir(parents=True)
    (workspace / MATRIX_PATH).parent.mkdir()
    (workspace / NY_PATH).write_text(NY_SOURCE, encoding="utf-8")
    (workspace / MATRIX_PATH).write_text(MATRIX_SOURCE, encoding="utf-8")
    (workspace / MATRIX_ALIAS).write_text(MATRIX_SOURCE, encoding="utf-8")
    (workspace / "workspace-greeting").write_text("Started in the workspace root", encoding="utf-8")
    (workspace / NY_PATH).with_name("workspace-greeting").write_text("Wrong working directory", encoding="utf-8")


def build(port, scope, source):
    result = run_project(port, scope, "build", source, "vm")
    assert result["success"] and result["artifact"], result
    artifact = Path(result["artifact"])
    workspace = Path(scope[0])
    relative = (workspace / source).relative_to(workspace)
    digest = sha256(relative.as_posix().encode()).hexdigest()[:10]
    assert artifact == workspace / ".antimatter/build" / f"{relative.stem}-{digest}.nil", result
    assert artifact.is_file(), result
    assert artifact.read_bytes()[:4] == b"NIL\x00", result
    return artifact


def verify_diagnostics(port, scope, source, source_text, invalid_text):
    file = Path(scope[0]) / source
    file.write_text(invalid_text, encoding="utf-8")
    result = run_project(port, scope, "check", source)
    assert not result["success"] and result["artifact"] is None, result
    error_line = next(index for index, line in enumerate(invalid_text.splitlines()) if "missing" in line)
    assert any(item.get("path") == source and item["range"]["start"]["line"] == error_line
               and "missing" in item["message"] for item in result["diagnostics"]), result
    try:
        failed = run_project(port, scope, "build", source, "vm")
        assert not failed["success"] and failed["artifact"] is None and "missing" in failed["output"], failed
        assert any(item.get("path") == source and item["range"]["start"]["line"] == error_line
                   and "missing" in item["message"] for item in failed["diagnostics"]), failed
    finally:
        file.write_text(source_text, encoding="utf-8")


def verify_standalone(port, scope, workspace):
    status = bridge(port, "ny:status")
    assert status["standaloneBuild"] and status["standaloneRun"] and status["artifactRun"], status
    assert run_project(port, scope, "describe", NY_PATH) is None
    assert run_project(port, scope, "describe", str(workspace / MATRIX_PATH)) is None
    for path in (NY_PATH, str(workspace / MATRIX_PATH), MATRIX_ALIAS):
        checked = run_project(port, scope, "check", path)
        assert checked["success"] and checked["artifact"] is None, checked
    assert not (workspace / ".antimatter").exists()
    assert not list(workspace.rglob("nil.project.*"))

    ny_artifact = build(port, scope, NY_PATH)
    matrix_artifact = build(port, scope, str(workspace / MATRIX_PATH))
    assert ny_artifact != matrix_artifact
    assert matrix_artifact == build(port, scope, MATRIX_PATH)
    ny_binary, matrix_binary = ny_artifact.read_bytes(), matrix_artifact.read_bytes()
    verify_diagnostics(port, scope, NY_PATH, NY_SOURCE, NY_SOURCE.replace("return 7", "return missing_value"))
    verify_diagnostics(port, scope, MATRIX_PATH, MATRIX_SOURCE, MATRIX_SOURCE.replace("give 0", "give missing-value"))
    assert ny_artifact.read_bytes() == ny_binary and matrix_artifact.read_bytes() == matrix_binary

    ny = start_terminal(port, scope, NY_PATH)
    assert ny.state["spec"]["cwd"] == str(workspace), ny.state
    ny.wait(lambda: PROMPT in ny.stdout)
    assert "Started in the workspace root" in ny.stdout and "Wrong working directory" not in ny.stdout, ny.stdout
    write_terminal(ny, (GREETING + "\r").encode("utf-8"))
    assert ny.wait_for_exit()["code"] == 7 and f"Standalone received [{GREETING}]" in ny.stdout, (ny.exit, ny.stdout)
    assert (workspace / "received-input").read_text(encoding="utf-8") == GREETING
    assert not (workspace / NY_PATH).with_name("received-input").exists()

    matrix = start_terminal(port, scope, MATRIX_PATH)
    assert matrix.wait_for_exit()["code"] == 0 and MATRIX_MESSAGE in matrix.stdout, (matrix.exit, matrix.stdout)
    waiting = start_terminal(port, scope, NY_PATH)
    waiting.wait(lambda: PROMPT in waiting.stdout)
    waiting.cancel()
    assert waiting.wait_for_exit().get("signal") == signal.SIGTERM, waiting.exit
    assert not list(workspace.rglob("nil.project.*"))
    assert set((workspace / ".antimatter/build").iterdir()) == {ny_artifact, matrix_artifact}
    shutil.copy2(matrix_artifact, workspace / NIL_PATH)
    return ny_artifact


def refused_start(port, scope, mode, source):
    body = json.dumps({"channel": "nil-project:start", "args": [mode, source, *scope, "vm"]})
    status, raw = request(port, "POST", "/api/bridge", {
        "Origin": f"http://127.0.0.1:{port}", "Content-Type": "application/json",
    }, body)
    reply = json.loads(raw)
    if status == 422:
        assert not reply["ok"] and reply["error"], reply
        return
    assert status == 200 and reply["ok"], reply
    if mode == "build":
        outcome = finish(port, reply["result"])
        assert not outcome["success"] and outcome["artifact"] is None, outcome
    else:
        refused = Run(port, reply["result"])
        assert refused.wait_for_exit()["code"] != 0 and MATRIX_MESSAGE not in refused.stdout, (refused.exit, refused.stdout)


def verify_path_rejections(port, scope, workspace, outside):
    (outside / "main.ny").write_text(NY_SOURCE, encoding="utf-8")
    shutil.copy2(workspace / NIL_PATH, outside / "outside.nil")
    (workspace / "external.ny").symlink_to(outside / "main.ny")
    (workspace / "external.nil").symlink_to(outside / "outside.nil")
    (workspace / "damaged.nil").write_bytes(b"NIL\x00")
    bridge(port, "nil-project:start", "build", NY_PATH, *scope, "native", status=422)
    bridge(port, "nil-project:start", "run", NY_PATH, *scope[:2], "obsolete identity", "vm", status=422)
    for path in (str(outside / "main.ny"), "../outside/main.ny"):
        bridge(port, "nil-project:start", "build", path, *scope, "vm", status=422)
    refused_start(port, scope, "build", "external.ny")
    for path in ("external.nil", "damaged.nil"):
        refused_start(port, scope, "run", path)
    assert {path.name for path in outside.iterdir()} == {"main.ny", "outside.nil"}

    redirected = workspace.parent / "redirected build workspace"
    prepare_standalone_workspace(redirected)
    (redirected / ".antimatter").mkdir()
    (redirected / ".antimatter/build").symlink_to(outside, target_is_directory=True)
    refused_start(port, make_workspace(port, redirected), "build", MATRIX_PATH)
    assert {path.name for path in outside.iterdir()} == {"main.ny", "outside.nil"}


def verify_cancel_and_binary(server, sdk, workspace, artifact):
    compiler = sdk / "nilcompiler"
    compiler.unlink()
    marker = workspace.parent / "slow compiler PID"
    install_sleeping_tool(compiler, marker)
    previous = artifact.read_bytes()
    before = set((workspace / ".antimatter").rglob("*"))

    with server(workspace.parent / "cancellable profile") as port:
        scope = make_workspace(port, workspace)
        build_job = begin(port, scope, "build", NY_PATH, "vm")
        pid = wait_for_pid(marker)
        bridge(port, "nil-project:cancel", build_job["receipt"])
        assert "cancelled" in finish(port, build_job, status=422).lower()
        verify_gone(pid, "Cancelled loose-file build")
        assert artifact.read_bytes() == previous
        marker.unlink()

        run = start_terminal(port, scope, NY_PATH)
        pid = wait_for_pid(marker)
        run.cancel()
        assert run.wait_for_exit().get("signal") == signal.SIGTERM, (run.exit, run.stdout)
        verify_gone(pid, "Cancelled loose-file Run compiler")
        assert artifact.read_bytes() == previous
        assert set((workspace / ".antimatter").rglob("*")) == before
        marker.unlink()

        # The selected artifact must run directly even when there is a manifest nearby.
        manifest(workspace / "nil.project.json", MATRIX_PATH, "unrelated-manifest")
        binary = start_terminal(port, scope, NIL_PATH)
        assert binary.state["spec"]["cwd"] == str(workspace), binary.state
        assert binary.wait_for_exit()["code"] == 0 and MATRIX_MESSAGE in binary.stdout, (binary.exit, binary.stdout)
        assert not marker.exists() and not (workspace / "build").exists()

    with server(workspace.parent / "bundled runtime profile", sdk_path="") as port:
        status = bridge(port, "ny:status")
        assert status["artifactRun"] and not status["standaloneBuild"] and not status["standaloneRun"], status
        scope = make_workspace(port, workspace)
        binary = start_terminal(port, scope, NIL_PATH)
        assert binary.wait_for_exit()["code"] == 0 and MATRIX_MESSAGE in binary.stdout, (binary.exit, binary.stdout)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--package", type=Path, help="Test an extracted ELF bundle")
    options = parser.parse_args()
    with tempfile.TemporaryDirectory(prefix="antimatter-standalone-files-") as scratch:
        root = Path(scratch)
        sdk = root / "trusted SDK Ω"
        workspace = root / "standalone workspace # Ω"
        cwd = root / "unrelated cwd"
        outside = root / "outside"
        cwd.mkdir()
        outside.mkdir()
        prepare_standalone_workspace(workspace)
        prepare_sdk(sdk)
        sdk_driver = sdk / "nilbuild"
        sdk_driver.write_text("#!/bin/sh\nprintf 'The SDK driver predates standalone source support.\\n' >&2\nexit 79\n",
                              encoding="utf-8")
        env = private_env(root / "runtime")

        def server(profile, sdk_path=sdk):
            overrides = {"NIL_SDK_PATH": str(sdk_path)}
            if options.package is None:
                return serve(profile, overrides)
            return packaged_server(options.package.resolve(), cwd, env | overrides | {"ANTIMATTER_STATE_DIR": str(profile)})

        with server(root / "standalone profile") as port:
            scope = make_workspace(port, workspace)
            ny_artifact = verify_standalone(port, scope, workspace)
            verify_path_rejections(port, scope, workspace, outside)
        verify_cancel_and_binary(server, sdk, workspace, ny_artifact)

    print("Standalone Code files verified checks, builds, interactive runs, cancellation, and exact NIL artifact execution.")


if __name__ == "__main__":
    main()
