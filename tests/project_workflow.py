#!/usr/bin/env python3
"""Exercise the Code project bridge with an actual NIL SDK and a cancellable fixture."""

from pathlib import Path
import json
import os
import shutil
import subprocess
import tempfile
import time

from smoke import ROOT, bridge, request, serve


def sdk_tool(name, override):
    if os.environ.get(override):
        return Path(os.environ[override]).resolve()
    sdk = Path(os.environ.get("NIL_SDK", ROOT / "build/nil-sdk"))
    return next(path for path in (sdk / "bin" / name, sdk / name) if path.is_file())


def prepare_sdk(sdk, builder=None):
    sdk.mkdir()
    for name in ("nilcompiler", "nilbuild", "nilinterpreter"):
        source = builder if name == "nilbuild" and builder else sdk_tool(name, {
            "nilcompiler": "NIL_COMPILER", "nilbuild": "NIL_BUILDER", "nilinterpreter": "NIL_INTERPRETER",
        }[name])
        shutil.copy2(source, sdk / name)
    shutil.copytree(Path(os.environ.get("NIL_STD", ROOT / "build/deps/nil/nilstd/src")), sdk / "nilstd")


def make_workspace(port, folder):
    thread = "project-fixture"
    bridge(port, "conversations:save", {"version": 1, "threads": [
        {"id": thread, "title": "Code project", "createdAt": 1, "messages": []},
    ], "activeThreadId": thread})
    intent = bridge(port, "workspace:begin-pick", thread)
    assert bridge(port, "workspace:finish-pick", intent["id"], str(folder)) == str(folder)
    opened = bridge(port, "env:open", None, thread)
    return str(folder), thread, opened["identity"]


def begin(port, workspace, mode, source="", target=""):
    return bridge(port, "nil-project:start", mode, source, *workspace, target)


def finish(port, started, *, status=200):
    if started["done"]:
        assert status == 200
        return started["result"]
    end = time.monotonic() + 15
    while time.monotonic() < end:
        body = json.dumps({"channel": "nil-project:poll", "args": [started["receipt"]]})
        actual, raw = request(port, "POST", "/api/bridge", {
            "Origin": f"http://127.0.0.1:{port}",
            "Content-Type": "application/json",
        }, body)
        result = json.loads(raw)
        if actual == 200 and not result.get("result", {}).get("done", False):
            time.sleep(0.03)
            continue
        assert actual == status, (status, actual, result)
        return result["result"]["result"] if status == 200 else result["error"]
    raise AssertionError("Code project operation did not finish")


def run_project(port, workspace, mode, source="", target="", *, status=200):
    return finish(port, begin(port, workspace, mode, source, target), status=status)


def manifest(path, entry, name, **fields):
    path.write_text(json.dumps({
        "schema": "nil.project.v1", "name": name, "entry": entry, "outputDirectory": "build", **fields,
    }), encoding="utf-8")


def verify_project(root, sdk):
    folder = root / "confirmed workspace"
    folder.mkdir()
    src = folder / "src"
    src.mkdir()
    source = src / "main.matrix"
    source.write_text(
        'book fixture\n\nread everything from greeting\n\n'
        'main returns override integer begin paragraph\n'
        '    say greeting with "Matrix and Ny"\n    give 0\nend paragraph\n',
        encoding="utf-8",
    )
    (src / "greeting.ny").write_text(
        'module greeting\n\npub fn greeting(name: text) -> text\n'
        '    return "Built " + name\nend fn\n',
        encoding="utf-8",
    )
    project = folder / "nil.project.json"
    manifest(project, "src/main.matrix", "mixed-project", includePaths=["src"])
    ambiguous = folder / "nil.project.yml"
    ambiguous.write_text("ignored lower priority manifest\n", encoding="utf-8")

    with serve(root / "profile", {"NIL_SDK_PATH": str(sdk)}) as port:
        tools = bridge(port, "ny:status")
        assert tools["available"] and tools["compiler"] and tools["builder"], tools
        assert tools["sdkPath"] == str(sdk) and tools["canRun"] is True
        workspace = make_workspace(port, folder)
        bridge(port, "nil-project:start", "build", "", workspace[0], workspace[1], "stale", "", status=422)
        bridge(port, "nil-project:start", "check", "", *workspace, "native", status=422)
        bridge(port, "nil-project:poll", "invalid receipt", status=422)
        described = run_project(port, workspace, "describe", "src/main.matrix")
        assert described["schema"] == "nil.project.description.v1"
        assert described["projectFile"] == str(project)
        assert described["entry"] == str(source) and described["language"] == "matrix"
        assert described["vmOutput"] == str(folder / "build" / "mixed-project.nil")

        checked = run_project(port, workspace, "check", str(project))
        assert checked["success"] and checked["artifact"] is None, checked
        assert not (folder / "build").exists()
        built = run_project(port, workspace, "build", str(project), "vm")
        assert built["success"] and built["artifact"] == described["vmOutput"], built
        artifact = Path(built["artifact"])
        compiled = artifact.read_bytes()
        output = subprocess.check_output([sdk / "nilinterpreter", "--no-ai", artifact], text=True, timeout=15)
        assert output.strip() == "Built Matrix and Ny", output

        source.write_text(
            'book fixture\nmain returns override integer begin paragraph\n'
            '    say "λ 🧪" plus unknown-word\n    give 0\nend paragraph\n',
            encoding="utf-8",
        )
        failed = run_project(port, workspace, "check", "src/main.matrix")
        assert not failed["success"] and failed["artifact"] is None, failed
        errors = [item for item in failed["diagnostics"] if item.get("path") == "src/main.matrix"]
        assert errors and errors[0]["range"]["start"]["line"] == 2, failed
        failed_build = run_project(port, workspace, "build", str(project))
        assert not failed_build["success"] and failed_build["artifact"] is None
        assert artifact.read_bytes() == compiled

        outside = root / "outside"
        manifest(project, "src/main.matrix", "mixed-project", outputDirectory=str(outside))
        assert "workspace" in run_project(port, workspace, "describe", status=422).lower()
        refused = run_project(port, workspace, "build")
        assert not refused["success"] and "workspace" in refused["output"].lower() and not outside.exists(), refused

    with serve(root / "headless-profile", {"NIL_SDK_PATH": ""}) as port:
        tools = bridge(port, "ny:status")
        assert not tools["available"] and not tools["builder"] and "NIL_SDK_PATH" in tools["message"], tools
        workspace = make_workspace(port, folder)
        assert run_project(port, workspace, "describe") is None
        bridge(port, "nil-project:start", "build", "", *workspace, "", status=422)


def verify_cancel(root):
    folder = root / "cancellable project"
    folder.mkdir()
    manifest(folder / "nil.project.json", "main.ny", "cancellable")
    (folder / "main.ny").write_text("fn main() -> i32\n    return 0\nend fn\n", encoding="utf-8")
    fake = root / "slow-tool"
    fake.write_text('#!/bin/sh\nprintf "%s\\n" "$$" > marker\nexec sleep 120\n', encoding="utf-8")
    fake.chmod(0o755)
    sdk = root / "cancellable SDK"
    prepare_sdk(sdk, builder=fake)
    marker = folder / "marker"

    def child_pid():
        deadline = time.monotonic() + 8
        while time.monotonic() < deadline:
            if marker.exists():
                recorded = marker.read_text(encoding="utf-8").strip()
                if recorded.isdigit():
                    return int(recorded)
            time.sleep(0.025)
        raise AssertionError("The compiler fixture did not start")

    with serve(root / "cancel-profile", {"NIL_SDK_PATH": str(sdk)}) as port:
        workspace = make_workspace(port, folder)
        request = begin(port, workspace, "check")
        child_pid()
        assert bridge(port, "setup:get")["showOnStartup"] is True
        bridge(port, "nil-project:start", "build", "", *workspace, "", status=422)
        bridge(port, "nil-project:cancel", request["receipt"])
        assert "cancelled" in finish(port, request, status=422)
        marker.unlink()
        begin(port, workspace, "check")
        child = child_pid()
    try:
        os.kill(child, 0)
    except ProcessLookupError:
        return
    raise AssertionError("A project tool survived normal Antimatter shutdown")


def main():
    with tempfile.TemporaryDirectory(prefix="antimatter-project-workflow-") as scratch:
        root = Path(scratch)
        sdk = root / "trusted SDK"
        prepare_sdk(sdk)
        verify_project(root, sdk)
        verify_cancel(root)
    print("NIL project detection, checks, VM builds, workspace limits and cancellation passed.")


if __name__ == "__main__":
    main()
