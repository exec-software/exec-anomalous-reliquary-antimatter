#!/usr/bin/env python3
"""Drive owned Node.js debugging through the packaged Code workspace bridge."""

import argparse
from pathlib import Path
from tempfile import TemporaryDirectory

from elf_package import bridge, packaged_server, private_env
from project_debug import DebugSession
from project_workflow import make_workspace


SOURCE = """function inner(seed) {
  const answer = seed + 2;
  return answer;
}
function outer(seed) {
  const answer = inner(seed);
  console.log('JavaScript result ' + answer + ' from ' + process.cwd());
  console.log('Runtime ' + process.execPath);
  console.log('Terminal ' + process.stdin.isTTY + ' ' + process.stdout.columns + 'x' + process.stdout.rows);
  return answer;
}
outer(40);
process.exitCode = 7;
"""
CHANNEL = "env:debugStart"


def source_frame(session, file, line):
    frame = session.state["frames"][0] if session.state["frames"] else {}
    return session.state["phase"] == "paused" and frame.get("file") == file and frame.get("line") == line


def debug_program(port, scope, file, workspace, expected_node):
    point = {"file": file, "line": 3}
    session = DebugSession(port, scope, file, [point], channel=CHANNEL)
    session.wait(lambda: source_frame(session, file, 3) and any(item["name"] == "answer" for item in session.state["variables"]),
                 "breakpoint in owned Node.js process with locals available")
    assert point in session.state["resolved"], session.state
    frame, caller = session.state["frames"][:2]
    assert frame["name"] == "inner" and caller["name"] == "outer" and caller["file"] == file, session.state
    assert session.command("evaluate", {"expression": "answer + 1", "frameId": frame["id"]})["value"] == "43"
    assert session.command("selectFrame", caller["id"])["value"]["selectedFrameId"] == caller["id"]
    assert session.command("setBreakpoints", [{"file": file, "line": 7}])["value"] == [{"file": file, "line": 7}]
    session.command("stepOut")
    session.wait(lambda: source_frame(session, file, 7), "step out returned to the owning file")
    session.command("setBreakpoints", [])
    session.command("continue")
    session.wait(lambda: session.done, "Node.js target finished and the inspector disconnected")
    assert session.exit["code"] == 7 and not session.state["error"], (session.state, session.output)
    assert f"JavaScript result 42 from {workspace}" in session.output
    assert f"Runtime {expected_node}" in session.output and "ws://127.0.0.1:" not in session.output
    assert "Terminal true 120x30" in session.output


def verify(port, workspace, root, expected_node):
    scope = make_workspace(port, workspace)
    outside = root / "outside.js"
    outside.write_text(SOURCE, encoding="utf-8")
    (workspace / "outside-link.js").symlink_to(outside)
    (workspace / "unrelated.txt").write_text(SOURCE, encoding="utf-8")
    for invalid in ("outside-link.js", str(outside), "unrelated.txt", "ws://127.0.0.1:9229/from-test"):
        assert bridge(port, "env:debuggable", invalid, *scope) is False
        bridge(port, CHANNEL, invalid, *scope, [], status=422)
    for ext in (".js", ".mjs", ".cjs"):
        file = "script #+ Ω" + ext
        (workspace / file).write_text(SOURCE, encoding="utf-8")
        assert bridge(port, "env:debuggable", file, *scope) is True
        debug_program(port, scope, file, workspace, expected_node)
    bridge(port, CHANNEL, file, *scope[:2], "displaced workspace", [], status=422)
    (workspace / "wait.cjs").write_text("debugger;\nsetInterval(() => {}, 1000);\n", encoding="utf-8")
    waiting = DebugSession(port, scope, "wait.cjs", channel=CHANNEL)
    waiting.wait(lambda: waiting.state["phase"] == "paused", "explicit debugger statement")
    waiting.stop()
    assert waiting.exit["code"] != 0 and not waiting.state["error"]

    (workspace / "pause.cjs").write_text(
        "console.log('ready to pause');\nsetInterval(() => { Math.sqrt(42); }, 40);\n", encoding="utf-8")
    running = DebugSession(port, scope, "pause.cjs", channel=CHANNEL)
    running.wait(lambda: "ready to pause" in running.output and running.state["phase"] == "running",
                 "owned Node.js program is running after its initial entry")
    running.command("pause")
    assert running.state["phase"] == "paused" and running.state["frames"]
    running.stop()


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--package", required=True, type=Path)
    parser.add_argument("--node", type=Path, help="Verify the installed Node.js fallback when the package omits its runtime")
    options = parser.parse_args()
    with TemporaryDirectory(prefix="antimatter-js-debug-") as temporary:
        root = Path(temporary)
        workspace = root / "owned scripts Ω"
        workspace.mkdir()
        runtime = root / "trusted-node-path"
        runtime.mkdir()
        package = options.package.resolve(strict=True)
        bundled_node = package / "vendor" / "nodejs" / "bin" / "node"
        if options.node:
            assert not bundled_node.exists(), "Use a bundle without Node.js to test the installed runtime"
            expected_node = options.node.resolve(strict=True)
            (runtime / "node").symlink_to(expected_node)
        else:
            expected_node = bundled_node.resolve(strict=True)
            fallback = runtime / "node"
            fallback.write_text("#!/bin/sh\nexit 75\n", encoding="utf-8")
            fallback.chmod(0o700)
        environment = private_env(root / "profile")
        environment["PATH"] = f"{runtime}:{environment['PATH']}"
        with packaged_server(package, root, environment) as port:
            verify(port, workspace, root, expected_node)
    print("Standalone JavaScript debugging verified breakpoints, scopes, evaluation, stepping, exit, and cancellation.")
