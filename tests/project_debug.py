#!/usr/bin/env python3
"""Exercise the ELF Code debugger through the actual NIL SDK and DAP adapter."""

import argparse
from pathlib import Path
from shlex import quote
import shutil
import tempfile
import time

from elf_package import packaged_server, private_env
from project_run import install_sleeping_tool, verify_gone, wait_for_pid
from project_workflow import make_workspace, manifest, prepare_sdk, run_project, sdk_tool
from smoke import bridge, serve


MATRIX_ENTRY = """book application

read everything from fixture

main returns override integer begin paragraph
    value result-value is add-and-report with 40
    say "Matrix result " plus (result-value becomes text)
    give 7
end paragraph
"""

NY_MODULE = """module fixture

pub fn add_and_report(seed: i32) -> i32
    let step: i32 = 2
    let answer: i32 = seed + step
    println("NIL breakpoint 🧪")
    return answer
end fn
"""

MODULE_PATH = "nested project/src/fixture.ny"
MAIN_PATH = "nested project/src/main.matrix"
BREAK_LINE = NY_MODULE[:NY_MODULE.index("    println")].count("\n") + 1
BREAKPOINT = {"file": MODULE_PATH, "line": BREAK_LINE}


def prepare_debug_project(workspace):
    project = workspace / "nested project"
    sources = project / "src"
    sources.mkdir(parents=True)
    entry = sources / "main.matrix"
    entry.write_text(MATRIX_ENTRY, encoding="utf-8")
    (sources / "fixture.ny").write_text(NY_MODULE, encoding="utf-8")
    manifest(project / "nil.project.json", "src/main.matrix", "debug-project", includePaths=["src"])
    return project, entry


def prepare_debug_sdk(sdk, debugger=None):
    prepare_sdk(sdk)
    if debugger:
        shutil.copy2(debugger, sdk / "nildebugger")


class DebugSession:
    def __init__(self, port, workspace, source, breakpoints=(), *, channel="nil-project:debug-start"):
        launched = bridge(port, channel, str(source), *workspace, list(breakpoints))
        self.port = port
        self.receipt = launched["receipt"]
        self.state = launched["state"]
        self.cursor = 0
        self.output = ""
        self.commands = {}
        self.done = False
        self.exit = None
        assert self.receipt and self.state["phase"] == "starting", launched

    def poll(self):
        update = bridge(self.port, "nil-project:debug-poll", self.receipt, self.cursor)
        assert update["next"] >= self.cursor, update
        self.cursor = update["next"]
        self.state = update["state"]
        self.done = update["done"]
        self.exit = update["exit"]
        for event in update["events"]:
            if event["type"] == "output":
                self.output += event["data"]
            else:
                assert event["type"] == "command", event
                assert event["ticket"] not in self.commands, event
                self.commands[event["ticket"]] = event

    def wait(self, predicate, description):
        deadline = time.monotonic() + 18
        while time.monotonic() < deadline:
            self.poll()
            if predicate():
                return
            if self.done:
                break
            time.sleep(0.025)
        raise AssertionError((description, self.state, self.exit, self.output, self.commands))

    def command(self, action, data=None, *, ok=True):
        ticket = bridge(self.port, "nil-project:debug-command", self.receipt, action, data)
        assert isinstance(ticket, str) and ticket
        self.wait(lambda: ticket in self.commands, action)
        reply = self.commands.pop(ticket)
        assert reply["ok"] is ok, reply
        return reply

    def stop(self):
        assert bridge(self.port, "nil-project:debug-stop", self.receipt) is None
        self.wait(lambda: self.done, "debugger shutdown")
        assert self.state["phase"] == "stopped", self.state


def wait_for_entry(session):
    session.wait(lambda: session.state["phase"] == "paused" and bool(session.state["frames"]),
                 "entry breakpoint")
    frame = session.state["frames"][0]
    assert session.state["reason"] == "entry" and frame["file"] == MAIN_PATH, session.state
    assert session.state["selectedFrameId"] == frame["id"], session.state


def verify_debug(port, workspace, project, entry):
    status = bridge(port, "ny:status")
    assert status["available"] and status["debugger"], status
    bridge(port, "nil-project:debug-start", str(entry), *workspace[:2], "stale identity", [], status=422)
    bridge(port, "nil-project:debug-poll", "unknown receipt", 0, status=422)
    bridge(port, "nil-project:debug-command", "unknown receipt", "next", None, status=422)

    compiled = run_project(port, workspace, "build", str(entry), "vm")
    artifact = project / "build" / "debug-project.nil"
    assert compiled["success"] and compiled["artifact"] == str(artifact), compiled
    previous_build = artifact.read_bytes()

    session = DebugSession(port, workspace, entry, [BREAKPOINT])
    wait_for_entry(session)
    assert BREAKPOINT in session.state["resolved"], session.state
    bridge(port, "nil-project:debug-start", str(entry), *workspace, [], status=422)
    assert session.command("setBreakpoints", [])["value"] == [], session.state
    assert session.command("setBreakpoints", [BREAKPOINT])["value"] == [BREAKPOINT], session.state
    session.command("continue")
    session.wait(lambda: session.state["phase"] == "paused" and session.state["reason"] == "breakpoint",
                 "cross-language source breakpoint")
    top, caller, *_ = session.state["frames"]
    assert (top["file"], top["line"], caller["file"]) == (MODULE_PATH, BREAK_LINE, MAIN_PATH), session.state
    variables = {item["name"]: item["value"] for item in session.state["variables"]}
    assert variables.get("seed") == "40" and variables.get("answer") == "42", variables
    assert session.command("evaluate", {"expression": "answer", "frameId": top["id"]})["value"] == "42"
    assert session.command("selectFrame", caller["id"])["value"]["selectedFrameId"] == caller["id"]
    assert session.command("selectFrame", top["id"])["value"]["selectedFrameId"] == top["id"]
    session.command("next")
    session.wait(lambda: session.state["phase"] == "paused" and session.state["reason"] == "step",
                 "step over")
    assert session.state["frames"][0]["file"] == MODULE_PATH, session.state
    assert session.state["frames"][0]["line"] == BREAK_LINE + 1, session.state
    session.command("continue")
    session.wait(lambda: session.done, "completed debug run")
    assert session.state["phase"] == "stopped" and session.state["error"] is None, session.state
    assert session.exit["code"] == 7, session.exit
    assert "NIL breakpoint 🧪" in session.output and "Matrix result 42" in session.output, session.output
    assert artifact.read_bytes() == previous_build, "Debug replaced the ordinary VM artifact"

    stopped = DebugSession(port, workspace, entry)
    wait_for_entry(stopped)
    bridge(port, "nil-project:debug-poll", session.receipt, 0, status=422)
    stopped.stop()
    assert "Matrix result" not in stopped.output and artifact.read_bytes() == previous_build, stopped.output

    module = project / "src" / "fixture.ny"
    module.write_text(NY_MODULE.replace("return answer", "return unresolved_debug_value"), encoding="utf-8")
    try:
        failed = DebugSession(port, workspace, entry)
        failed.wait(lambda: failed.done, "rejected debug compilation")
        assert failed.state["phase"] == "stopped" and failed.exit["code"] != 0, (failed.state, failed.exit)
        assert "unresolved_debug_value" in failed.state["error"], failed.state
        assert "Matrix result" not in failed.output and artifact.read_bytes() == previous_build, failed.output
    finally:
        module.write_text(NY_MODULE, encoding="utf-8")


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--package", type=Path, help="Test an extracted ELF bundle")
    options = parser.parse_args()
    debugger = sdk_tool("nildebugger", "NIL_DEBUGGER")
    with tempfile.TemporaryDirectory(prefix="antimatter-project-debug-") as scratch:
        root = Path(scratch)
        sdk = root / "trusted SDK"
        prepare_debug_sdk(sdk, debugger)
        workspace = root / "confirmed workspace Ω"
        project, entry = prepare_debug_project(workspace)
        cwd = root / "unrelated cwd"
        cwd.mkdir()
        env = private_env(root / "runtime environment")

        def server(profile, selected_sdk=sdk):
            overrides = {"NIL_SDK_PATH": str(selected_sdk)}
            if not options.package:
                return serve(profile, overrides)
            return packaged_server(options.package.resolve(), cwd, env | overrides | {
                "ANTIMATTER_STATE_DIR": str(profile),
            })

        with server(root / "debug profile") as port:
            scope = make_workspace(port, workspace)
            verify_debug(port, scope, project, entry)

        debugger_shim = sdk / "nildebugger"
        real_debugger = sdk / "actual debugger"
        debugger_shim.rename(real_debugger)
        adapter_marker = root / "debugger PID"
        debugger_shim.write_text(
            f'#!/bin/sh\nprintf "%s\\n" "$$" > {quote(str(adapter_marker))}\n'
            f'exec {quote(str(real_debugger))} "$@"\n',
            encoding="utf-8",
        )
        debugger_shim.chmod(0o755)
        with server(root / "shutdown profile") as port:
            stopped = DebugSession(port, make_workspace(port, workspace), entry)
            wait_for_entry(stopped)
            adapter_pid = wait_for_pid(adapter_marker)
        verify_gone(adapter_pid, "Debug adapter after Antimatter shutdown")

        no_debugger = root / "check-build-only SDK"
        prepare_debug_sdk(no_debugger)
        with server(root / "missing debugger profile", no_debugger) as port:
            status = bridge(port, "ny:status")
            assert status["available"] and status["debugger"] is False, status
            scope = make_workspace(port, workspace)
            bridge(port, "nil-project:debug-start", str(entry), *scope, [], status=422)

        compiler_pid = root / "debug compiler PID"
        compiler = sdk / "nilcompiler"
        compiler.unlink()
        install_sleeping_tool(compiler, compiler_pid)
        with server(root / "slow compiler profile") as port:
            scope = make_workspace(port, workspace)
            session = DebugSession(port, scope, entry)
            pid = wait_for_pid(compiler_pid)
            assert bridge(port, "setup:get")["showOnStartup"] is True
            session.stop()
        verify_gone(pid, "Cancelled debug build compiler")

    print("Project debugging verified mixed source maps, locals, stepping, exit and cancellation.")


if __name__ == "__main__":
    main()
