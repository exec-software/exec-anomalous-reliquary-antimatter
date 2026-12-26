#!/usr/bin/env python3
"""Exercise debugger snapshots of existing text and binary NIL artifacts."""

import argparse
import json
from pathlib import Path
from shlex import quote
import shutil
import tempfile

from elf_package import packaged_server, private_env
from project_debug import DebugSession
from project_inspector import compile_fixture
from project_standalone_debug import (
    DETAIL_PATH,
    MATRIX_PATH,
    MATRIX_SOURCE,
    NY_DETAIL,
    ROOT_MESSAGE,
    pause_line,
    paused_at,
    prepare_standalone_debug_workspace,
    private_artifact,
)
from project_workflow import make_workspace, manifest, sdk_tool
from smoke import bridge, serve


ARTIFACT_DIRECTORY = "compiled programs Ω"
BINARY_PATH = f"{ARTIFACT_DIRECTORY}/selected # Ω.nil"
TEXT_PATH = f"{ARTIFACT_DIRECTORY}/selected text.nil"
UNMAPPED_PATH = f"{ARTIFACT_DIRECTORY}/without source maps.nil"
LIBRARY_PATH = f"{ARTIFACT_DIRECTORY}/library.nil"
MALFORMED_PATH = f"{ARTIFACT_DIRECTORY}/malformed.nil"
MARKER_PATH = "must-not-execute.txt"


def prepare_artifact_debug_workspace(workspace):
    prepare_standalone_debug_workspace(workspace)
    artifacts = workspace / ARTIFACT_DIRECTORY
    artifacts.mkdir()
    # A valid project beside the artifact must not redirect artifact debugging to its entry.
    (artifacts / "decoy.ny").write_text('fn main() -> i32\n    println("decoy entry")\n    return 99\nend fn\n',
                                       encoding="utf-8")
    manifest(artifacts / "nil.project.json", "decoy.ny", "decoy")
    imports = ("-I", str((workspace / MATRIX_PATH).parent))
    compile_fixture(workspace, BINARY_PATH, MATRIX_PATH, *imports, "--debug-info", "--emit-binary-nil")
    compile_fixture(workspace, TEXT_PATH, MATRIX_PATH, *imports, "--debug-info")
    assert (workspace / BINARY_PATH).read_bytes().startswith(b"NIL\x00")
    assert "function main" in (workspace / TEXT_PATH).read_text(encoding="utf-8")


def prepare_invalid_artifacts(workspace):
    source = f"{ARTIFACT_DIRECTORY}/unmapped.ny"
    (workspace / source).write_text(f'''module unmapped

import nil.std.io

fn main() -> i32
    nil::std::io::write_text("{MARKER_PATH}", "unexpected execution").unwrap()
    return 0
end fn
''', encoding="utf-8")
    compile_fixture(workspace, UNMAPPED_PATH, source, "--emit-binary-nil")
    source = f"{ARTIFACT_DIRECTORY}/library.ny"
    (workspace / source).write_text("module artifact_library\n\npub fn helper() -> i32\n    return 1\nend fn\n",
                                    encoding="utf-8")
    compile_fixture(workspace, LIBRARY_PATH, source, "--emit-library", "--emit-binary-nil")
    (workspace / MALFORMED_PATH).write_bytes(b"NIL\x00\x05")


def prepare_artifact_debug_sdk(sdk, session_marker=None):
    binaries = sdk / "bin"
    binaries.mkdir(parents=True)
    debugger = sdk_tool("nildebugger", "NIL_DEBUGGER")
    if session_marker is None:
        shutil.copy2(debugger, binaries / "nildebugger")
        return
    adapter = binaries / "nildebugger"
    adapter.write_text(
        f'#!/bin/sh\nprintf "%s\\n" "$ANTIMATTER_SESSION_DIR" > {quote(str(session_marker))}\n'
        f'exec {quote(str(debugger))} "$@"\n', encoding="utf-8")
    adapter.chmod(0o755)


def assert_snapshot_removed(snapshot):
    assert not snapshot.parent.exists(), snapshot.parent


def verify_artifact(port, scope, workspace, marker, path, finish):
    artifact = workspace / path
    original = artifact.read_bytes()
    original_mtime = artifact.stat().st_mtime_ns
    line = pause_line(NY_DETAIL)
    breakpoint = {"file": DETAIL_PATH, "line": line}
    session = DebugSession(port, scope, path, [breakpoint])
    paused_at(session, "entry", MATRIX_PATH)
    snapshot = private_artifact(marker, session)
    assert snapshot != artifact and snapshot.read_bytes() == original, snapshot
    assert snapshot.stat().st_mode & 0o077 == 0 and snapshot.parent.stat().st_mode & 0o077 == 0
    assert breakpoint in session.state["resolved"], session.state
    session.command("continue")
    frame = paused_at(session, "breakpoint", DETAIL_PATH, line)
    assert session.state["frames"][1]["file"] == MATRIX_PATH, session.state
    variables = {item["name"]: item["value"] for item in session.state["variables"]}
    assert variables.get("seed") == "40" and variables.get("answer") == "42", variables
    assert session.command("evaluate", {"expression": "answer", "frameId": frame["id"]})["value"] == "42"
    session.command("next")
    paused_at(session, "step", DETAIL_PATH, line + 1)
    if finish:
        session.command("continue")
        session.wait(lambda: session.done, "prebuilt program exit")
        assert session.exit["code"] == 7 and session.state["error"] is None, (session.state, session.exit)
        assert all(token in session.output for token in (ROOT_MESSAGE, "Matrix result 42")), session.output
    else:
        session.stop()
        assert "Matrix result" not in session.output, session.output
    assert "decoy entry" not in session.output, session.output
    assert_snapshot_removed(snapshot)
    assert artifact.read_bytes() == original and artifact.stat().st_mtime_ns == original_mtime


def debug_failure(port, scope, path, marker):
    try:
        session = DebugSession(port, scope, path)
    except AssertionError as error:
        channel, status, raw = error.args[0]
        assert (channel, status) == ("nil-project:debug-start", 422), error
        return json.loads(raw)["error"]
    session.wait(lambda: session.done, f"rejected artifact {path}")
    assert session.state["phase"] == "stopped" and session.exit["code"] != 0, (session.state, session.exit)
    assert session.state["error"], session.state
    assert_snapshot_removed(private_artifact(marker, session))
    return session.state["error"]


def verify_rejected_artifacts(port, scope, workspace, outside, marker):
    outside_file = outside / "outside.nil"
    shutil.copy2(workspace / BINARY_PATH, outside_file)
    alias = workspace / "linked module.nil"
    alias.symlink_to(outside_file)
    for path in (str(outside_file), "../outside/outside.nil"):
        bridge(port, "nil-project:debug-start", path, *scope, [], status=422)
    bridge(port, "nil-project:debug-start", BINARY_PATH, *scope[:2], "old identity", [], status=422)
    for path in (alias.name, LIBRARY_PATH, MALFORMED_PATH):
        assert debug_failure(port, scope, path, marker)
    unmapped = debug_failure(port, scope, UNMAPPED_PATH, marker).lower()
    assert any(message in unmapped for message in ("source map", "source-map", "debug info", "debug-info")), unmapped
    assert not (workspace / MARKER_PATH).exists() and not (workspace / ARTIFACT_DIRECTORY / MARKER_PATH).exists()
    assert outside_file.read_bytes() == (workspace / BINARY_PATH).read_bytes()


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--package", type=Path, help="Test an extracted ELF bundle")
    options = parser.parse_args()
    with tempfile.TemporaryDirectory(prefix="antimatter-artifact-debug-") as scratch:
        root = Path(scratch)
        sdk = root / "debugger-only SDK Ω"
        workspace = root / "artifact workspace # Ω"
        cwd = root / "unrelated cwd"
        outside = root / "outside"
        cwd.mkdir()
        outside.mkdir()
        prepare_artifact_debug_workspace(workspace)
        prepare_invalid_artifacts(workspace)
        session_marker = root / "private session path"
        prepare_artifact_debug_sdk(sdk, session_marker)
        overrides = {"NIL_SDK_PATH": str(sdk)}
        if options.package:
            host = packaged_server(options.package.resolve(), cwd, private_env(root / "runtime") | overrides)
        else:
            host = serve(root / "profile", overrides)
        with host as port:
            scope = make_workspace(port, workspace)
            status = bridge(port, "ny:status")
            assert status["artifactDebug"] and not status["standaloneDebug"] and not status["compiler"], status
            verify_artifact(port, scope, workspace, session_marker, BINARY_PATH, finish=True)
            verify_artifact(port, scope, workspace, session_marker, TEXT_PATH, finish=False)
            verify_rejected_artifacts(port, scope, workspace, outside, session_marker)
            assert not (workspace / ".antimatter").exists()
            assert not (workspace / ARTIFACT_DIRECTORY / "build").exists()

    print("Compiled NIL debugging verified exact private snapshots, text and binary source maps, locals, stepping, and rejection guards.")


if __name__ == "__main__":
    main()
