#!/usr/bin/env python3
"""Exercise loose Ny and Matrix source debugging through the Code bridge."""

import argparse
from pathlib import Path
from shlex import quote
import tempfile

from elf_package import packaged_server, private_env
from project_debug import DebugSession, prepare_debug_sdk
from project_run import install_sleeping_tool, verify_gone, wait_for_pid
from project_workflow import make_workspace, run_project, sdk_tool
from smoke import bridge, serve


NY_PATH = "Ny sources Ω/main.ny"
MATRIX_PATH = "Matrix sources #/main.matrix"
MATRIX_ALIAS = "Matrix sources #/alias.mat"
DETAIL_PATH = "Matrix sources #/detail.ny"
ROOT_MESSAGE = "Debugging from the workspace root λ 🧪"
NY_SOURCE = '''module standalone_debug

import nil.std.datetime
import nil.std.io

fn main() -> i32
    let initial: i32 = 4
    let count: i32 = initial + 3
    println("Ny standalone breakpoint")
    nil::std::io::writeln(nil::std::io::read_text("debug-cwd.txt").unwrap())
    while not nil::std::io::exists("release-debug")
        nil::std::datetime::sleep(20)
    end while
    return count
end fn
'''
MATRIX_SOURCE = '''book standalone-debug

read everything from detail

main returns override integer begin paragraph
    value seed-value is 40
    value answer-value is add-and-report with seed-value
    say "Matrix result " plus (answer-value becomes text)
    give 7
end paragraph
'''
NY_DETAIL = '''module detail

import nil.std.io

pub fn add_and_report(seed: i32) -> i32
    let step: i32 = 2
    let answer: i32 = seed + step
    println("Mixed standalone breakpoint 🧪")
    nil::std::io::writeln(nil::std::io::read_text("debug-cwd.txt").unwrap())
    return answer
end fn
'''


def pause_line(source):
    return next(index for index, line in enumerate(source.splitlines(), 1) if "println" in line)


def prepare_standalone_debug_workspace(workspace):
    for path, source in ((NY_PATH, NY_SOURCE), (MATRIX_PATH, MATRIX_SOURCE),
                         (MATRIX_ALIAS, MATRIX_SOURCE), (DETAIL_PATH, NY_DETAIL)):
        file = workspace / path
        file.parent.mkdir(parents=True, exist_ok=True)
        file.write_text(source, encoding="utf-8")
        (file.parent / "debug-cwd.txt").write_text("Wrong working directory", encoding="utf-8")
    (workspace / "debug-cwd.txt").write_text(ROOT_MESSAGE, encoding="utf-8")


def paused_at(session, reason, file, line=None):
    session.wait(lambda: session.state["phase"] == "paused" and session.state["reason"] == reason
                 and bool(session.state["frames"]), f"{reason} in {file}")
    frame = session.state["frames"][0]
    assert frame["file"] == file and (line is None or frame["line"] == line), session.state
    return frame


def private_artifact(marker, session):
    return Path(marker.read_text(encoding="utf-8").strip()) / f"debug-{session.receipt}" / "program.nil"


def verify_ny(port, scope, workspace, marker):
    line = pause_line(NY_SOURCE)
    breakpoint = {"file": NY_PATH, "line": line}
    session = DebugSession(port, scope, NY_PATH, [breakpoint])
    paused_at(session, "entry", NY_PATH)
    artifact = private_artifact(marker, session)
    assert artifact.is_file() and not artifact.parent.stat().st_mode & 0o077, artifact
    assert not (workspace / ".antimatter").exists()
    assert breakpoint in session.state["resolved"], session.state
    session.command("continue")
    frame = paused_at(session, "breakpoint", NY_PATH, line)
    assert session.command("evaluate", {"expression": "count", "frameId": frame["id"]})["value"] == "7"
    session.command("next")
    paused_at(session, "step", NY_PATH, line + 1)
    session.command("continue")
    session.wait(lambda: ROOT_MESSAGE in session.output, "workspace-relative read")
    assert "Wrong working directory" not in session.output, session.output
    session.command("pause")
    session.wait(lambda: session.state["phase"] == "paused" and session.state["reason"] == "pause",
                 "pause while loose Ny is running")
    source_frame = next((frame for frame in session.state["frames"] if frame["file"] == NY_PATH), None)
    assert source_frame and source_frame["line"] > line, session.state
    assert session.command("selectFrame", source_frame["id"])["value"]["selectedFrameId"] == source_frame["id"]
    (workspace / "release-debug").touch()
    session.command("continue")
    session.wait(lambda: session.done, "normal loose Ny exit")
    assert session.exit["code"] == 7 and session.state["error"] is None, (session.state, session.exit)
    assert not artifact.parent.exists() and not (workspace / ".antimatter").exists()


def verify_matrix(port, scope, workspace, marker):
    for entry in (MATRIX_PATH, MATRIX_ALIAS):
        line = pause_line(NY_DETAIL)
        breakpoint = {"file": DETAIL_PATH, "line": line}
        launch_path = workspace / entry if entry == MATRIX_PATH else entry
        session = DebugSession(port, scope, launch_path, [breakpoint])
        paused_at(session, "entry", entry)
        artifact = private_artifact(marker, session)
        assert artifact.is_file() and breakpoint in session.state["resolved"], session.state
        session.command("continue")
        frame = paused_at(session, "breakpoint", DETAIL_PATH, line)
        assert session.state["frames"][1]["file"] == entry, session.state
        variables = {item["name"]: item["value"] for item in session.state["variables"]}
        assert variables.get("seed") == "40" and variables.get("answer") == "42", variables
        assert session.command("evaluate", {"expression": "answer", "frameId": frame["id"]})["value"] == "42"
        session.command("next")
        paused_at(session, "step", DETAIL_PATH, line + 1)
        if entry == MATRIX_PATH:
            session.command("continue")
            session.wait(lambda: session.done, "mixed loose debug exit")
            assert session.exit["code"] == 7 and session.state["error"] is None, (session.state, session.exit)
            assert all(token in session.output for token in (ROOT_MESSAGE, "Matrix result 42", "Mixed standalone breakpoint")), session.output
        else:
            session.stop()
            assert "Matrix result" not in session.output, session.output
        assert not artifact.parent.exists() and not (workspace / ".antimatter").exists()


def verify_rejections(port, scope, workspace, outside):
    external = outside / "outside.ny"
    external.write_text(NY_SOURCE, encoding="utf-8")
    (workspace / "alias.ny").symlink_to(external)
    for path in (str(external), "../outside/outside.ny"):
        bridge(port, "nil-project:debug-start", path, *scope, [], status=422)
    bridge(port, "nil-project:debug-start", "standalone.nil", *scope, [], status=422)
    bridge(port, "nil-project:debug-start", NY_PATH, *scope[:2], "obsolete identity", [], status=422)
    try:
        linked = DebugSession(port, scope, "alias.ny")
    except AssertionError as error:
        # The workspace or builder can reject a symlink before allocating a receipt.
        assert error.args[0][0:2] == ("nil-project:debug-start", 422), error
    else:
        linked.wait(lambda: linked.done, "symlink rejected by debug build")
        assert linked.exit["code"] != 0 and linked.state["error"], (linked.state, linked.exit)
    assert list(outside.iterdir()) == [external]


def verify_failed_and_cancelled(port, scope, workspace, sdk, marker, scratch):
    published = run_project(port, scope, "build", MATRIX_PATH, "vm")
    assert published["success"] and published["artifact"], published
    artifact = Path(published["artifact"])
    original = artifact.read_bytes()
    entry = workspace / MATRIX_PATH
    entry.write_text(MATRIX_SOURCE.replace("give 7", "give missing-debug-local"), encoding="utf-8")
    try:
        failed = DebugSession(port, scope, MATRIX_PATH)
        failed.wait(lambda: failed.done, "rejected loose debug build")
        assert failed.exit["code"] != 0 and "missing_debug_local" in failed.state["error"], failed.state
        assert not private_artifact(marker, failed).parent.exists()
    finally:
        entry.write_text(MATRIX_SOURCE, encoding="utf-8")

    pid_marker = scratch / "slow debug compiler PID"
    compiler = sdk / "nilcompiler"
    compiler.unlink()
    install_sleeping_tool(compiler, pid_marker)
    waiting = DebugSession(port, scope, MATRIX_PATH)
    pid = wait_for_pid(pid_marker)
    assert bridge(port, "setup:get")["showOnStartup"] is True
    waiting.stop()
    assert waiting.exit["code"] != 0 and not private_artifact(marker, waiting).parent.exists(), waiting.exit
    verify_gone(pid, "Cancelled loose debugger compiler")
    assert artifact.read_bytes() == original, "Debug build replaced the ordinary VM artifact"
    assert list(artifact.parent.iterdir()) == [artifact]
    assert not list(workspace.rglob("nil.project.*"))


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--package", type=Path, help="Test an extracted ELF bundle")
    options = parser.parse_args()
    with tempfile.TemporaryDirectory(prefix="antimatter-standalone-debug-") as scratch:
        root = Path(scratch)
        sdk = root / "trusted SDK Ω"
        workspace = root / "standalone workspace # Ω"
        cwd = root / "unrelated cwd"
        outside = root / "outside"
        cwd.mkdir()
        outside.mkdir()
        prepare_standalone_debug_workspace(workspace)
        prepare_debug_sdk(sdk, sdk_tool("nildebugger", "NIL_DEBUGGER"))
        (sdk / "nilbuild").write_text("#!/bin/sh\nprintf 'This SDK driver predates standalone debug builds.\\n' >&2\nexit 79\n",
                                    encoding="utf-8")
        compiler = sdk / "nilcompiler"
        real_compiler = sdk / "real compiler"
        compiler.rename(real_compiler)
        session_marker = root / "private session path"
        compiler.write_text(
            f'#!/bin/sh\nprintf "%s\\n" "$ANTIMATTER_SESSION_DIR" > {quote(str(session_marker))}\n'
            f'exec {quote(str(real_compiler))} "$@"\n', encoding="utf-8")
        compiler.chmod(0o755)
        overrides = {"NIL_SDK_PATH": str(sdk)}
        if options.package:
            host = packaged_server(options.package.resolve(), cwd, private_env(root / "runtime") | overrides)
        else:
            host = serve(root / "profile", overrides)
        with host as port:
            scope = make_workspace(port, workspace)
            assert bridge(port, "ny:status")["standaloneDebug"]
            assert run_project(port, scope, "describe", MATRIX_PATH) is None
            verify_ny(port, scope, workspace, session_marker)
            verify_matrix(port, scope, workspace, session_marker)
            verify_rejections(port, scope, workspace, outside)
            verify_failed_and_cancelled(port, scope, workspace, sdk, session_marker, root)

    print("Standalone Ny and Matrix debug verified breakpoints, stepping, evaluation, pause, private cleanup, and cancellation.")


if __name__ == "__main__":
    main()
