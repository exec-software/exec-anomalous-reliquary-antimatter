#!/usr/bin/env python3
"""Exercise interactive NIL project Run through the Code bridge."""

import argparse
from pathlib import Path
import signal
import sys
import tempfile

from elf_package import packaged_server, private_env
from project_run import Run, install_sleeping_tool, verify_gone, wait_for_pid
from project_workflow import make_workspace, manifest, prepare_sdk
from smoke import bridge, serve


PROMPT = "Type a greeting> "
GREETING = "résumé λ 🧪"
TERMINAL_PROJECT = '''module terminal_fixture

import nil.std.datetime
import nil.std.io

fn main() -> i32
    if nil::std::io::exists("hold-prompt") then
        nil::std::io::writeln("Waiting before the prompt")
        nil::std::io::flush()
        while not nil::std::io::exists("release-prompt")
            nil::std::datetime::sleep(20)
        end while
    end if
    nil::std::io::write("Type a greeting> ")
    nil::std::io::flush()
    let greeting = nil::std::io::read_line()
    nil::std::io::writeln("NIL received [" + greeting + "]")
    nil::std::io::write_text("received-input", greeting).unwrap()
    return 0
end fn
'''

TERMINAL_PROBE = r'''
import os
from pathlib import Path
import signal
import sys
import termios
import tty

def report(message, fd=1):
    os.write(fd, message.encode("utf-8"))

def report_size(label):
    size = os.get_terminal_size(0)
    report(f"{label} {size.columns}x{size.lines}\n")

assert all(os.isatty(fd) for fd in (0, 1, 2))
assert os.tcgetpgrp(0) == os.getpgrp()
assert os.environ.get("TERM") == "xterm-256color"
assert os.environ["TERM"] == "xterm-256color"
Path("terminal-process").write_text(str(os.getpid()), encoding="utf-8")
signal.signal(signal.SIGWINCH, lambda *_: report_size("Resized to"))
signal.signal(signal.SIGINT, signal.SIG_DFL)
report_size("TTY ready at")
report("\x1b[32mstdout first λ\x1b[0m\n")
report("stderr second 🧪\n", 2)
report("stdout third\n")
report("Line input> ")
line = sys.stdin.readline()
assert line == "résumé λ 🧪\n", repr(line)
report("Probe received [" + line.rstrip("\n") + "]\n")
previous = termios.tcgetattr(0)
tty.setraw(0)
try:
    report("Binary ready> ")
    payload = b""
    while len(payload) < 3:
        part = os.read(0, 3 - len(payload))
        assert part
        payload += part
finally:
    termios.tcsetattr(0, termios.TCSANOW, previous)
report("\nProbe received bytes " + payload.hex() + "\n")
report("Ready for Ctrl+C\n")
while True:
    signal.pause()
'''


def prepare_terminal_project(workspace):
    project = workspace / "interactive project"
    project.mkdir(parents=True)
    source = project / "main.ny"
    source.write_text(TERMINAL_PROJECT, encoding="utf-8")
    manifest(project / "nil.project.json", "main.ny", "interactive-run")
    return project, source


def start_terminal(port, workspace, source, columns=91, rows=29):
    started = bridge(port, "nil-project:start", "run", str(source), *workspace, "vm",
                     {"columns": columns, "rows": rows})
    run = Run(port, started)
    assert run.state.get("terminal") is True, run.state
    return run


def write_terminal(run, payload):
    assert bridge(run.port, "nil-project:write-terminal", run.receipt, payload.hex()) == len(payload)


def verify_line_input(port, workspace, project, source):
    bridge(port, "nil-project:start", "check", str(source), *workspace, "",
           {"columns": 90, "rows": 30}, status=400)
    bridge(port, "nil-project:start", "run", str(source), *workspace, "vm",
           {"columns": 90}, status=400)
    bridge(port, "nil-project:write-terminal", "invalid receipt", "78", status=422)

    (project / "hold-prompt").touch()
    run = start_terminal(port, workspace, source)
    run.wait(lambda: "Waiting before the prompt" in run.stdout)
    assert PROMPT not in run.stdout and run.exit is None, run.stdout
    write_terminal(run, (GREETING + "\r").encode("utf-8"))
    (project / "release-prompt").touch()
    assert run.wait_for_exit()["code"] == 0, (run.exit, run.stdout, run.stderr)
    assert PROMPT in run.stdout and f"NIL received [{GREETING}]" in run.stdout, run.stdout
    assert (project / "received-input").read_text(encoding="utf-8") == GREETING
    assert not run.stderr and run.offsets == (len(run.stdout.encode("utf-8")), 0), run.offsets
    bridge(port, "nil-project:write-terminal", run.receipt, "78", status=422)
    bridge(port, "nil-project:resize-terminal", run.receipt, 100, 30, status=422)

    (project / "release-prompt").unlink()
    capture = Run(port, bridge(port, "nil-project:start", "run", str(source), *workspace, "vm"))
    capture.wait(lambda: "Waiting before the prompt" in capture.stdout)
    bridge(port, "nil-project:write-terminal", capture.receipt, "78", status=422)
    bridge(port, "nil-project:resize-terminal", capture.receipt, 100, 30, status=422)
    capture.cancel()
    capture.wait_for_exit()


def verify_terminal_controls(port, workspace, project, source):
    run = start_terminal(port, workspace, source)
    pid = wait_for_pid(project / "terminal-process")
    run.wait(lambda: "Line input> " in run.stdout)
    assert run.exit is None and not run.stderr, (run.exit, run.stderr)
    assert "TTY ready at 91x29\r\n" in run.stdout, run.stdout
    events = ["\x1b[32mstdout first λ\x1b[0m", "stderr second 🧪", "stdout third"]
    positions = [run.stdout.index(item) for item in events]
    assert positions == sorted(positions), run.stdout
    bridge(port, "nil-project:write-terminal", run.receipt, "gg", status=422)
    bridge(port, "nil-project:write-terminal", run.receipt, bytes(4097).hex(), status=422)
    bridge(port, "nil-project:resize-terminal", run.receipt, "wide", 31, status=400)
    bridge(port, "nil-project:resize-terminal", run.receipt, 1, 31, status=400)
    assert bridge(port, "nil-project:resize-terminal", run.receipt, 108, 37) is None
    run.wait(lambda: "Resized to 108x37" in run.stdout)
    write_terminal(run, (GREETING + "\r").encode("utf-8"))
    run.wait(lambda: "Binary ready> " in run.stdout)
    assert f"Probe received [{GREETING}]" in run.stdout, run.stdout
    write_terminal(run, b"\x00\xff\x04")
    run.wait(lambda: "Ready for Ctrl+C" in run.stdout)
    assert "Probe received bytes 00ff04" in run.stdout, run.stdout
    write_terminal(run, b"\x03")
    assert run.wait_for_exit().get("signal") == signal.SIGINT, (run.exit, run.stdout)
    verify_gone(pid, "Interrupted terminal process")

    (project / "terminal-process").unlink()
    run = start_terminal(port, workspace, source)
    pid = wait_for_pid(project / "terminal-process")
    run.wait(lambda: "Line input> " in run.stdout)
    run.cancel()
    status = run.wait_for_exit()
    assert status.get("signal") == signal.SIGTERM, (status, run.stdout)
    verify_gone(pid, "Stopped terminal process")


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--package", type=Path, help="Test an extracted ELF bundle")
    options = parser.parse_args()

    with tempfile.TemporaryDirectory(prefix="antimatter-project-terminal-") as scratch:
        root = Path(scratch)
        sdk = root / "trusted SDK"
        prepare_sdk(sdk)
        workspace = root / "confirmed workspace"
        project, source = prepare_terminal_project(workspace)
        cwd = root / "unrelated cwd"
        cwd.mkdir()
        env = private_env(root / "runtime environment")

        def server(profile):
            overrides = {"NIL_SDK_PATH": str(sdk)}
            if not options.package:
                return serve(profile, overrides)
            return packaged_server(options.package.resolve(), cwd, env | overrides | {
                "ANTIMATTER_STATE_DIR": str(profile),
            })

        with server(root / "project profile") as port:
            scope = make_workspace(port, workspace)
            verify_line_input(port, scope, project, source)

        # The real driver builds the project, then this trusted test interpreter probes the TTY.
        interpreter = sdk / "nilinterpreter"
        interpreter.write_text("#!" + sys.executable + "\n" + TERMINAL_PROBE, encoding="utf-8")
        with server(root / "terminal profile") as port:
            scope = make_workspace(port, workspace)
            verify_terminal_controls(port, scope, project, source)
            (project / "terminal-process").unlink()
            run = start_terminal(port, scope, source)
            pid = wait_for_pid(project / "terminal-process")
            run.wait(lambda: "Line input> " in run.stdout)
        verify_gone(pid, "Terminal process after Antimatter shutdown")

        compiler = sdk / "nilcompiler"
        compiler.unlink()
        compiler_pid = root / "compiler-process"
        install_sleeping_tool(compiler, compiler_pid)
        with server(root / "slow compiler profile") as port:
            scope = make_workspace(port, workspace)
            run = start_terminal(port, scope, source)
            pid = wait_for_pid(compiler_pid)
            run.cancel()
            assert run.wait_for_exit().get("signal") == signal.SIGTERM, run.exit
            assert "TTY ready" not in run.stdout, run.stdout
            verify_gone(pid, "Stopped compiler under a terminal Run")

    print("Interactive Run verified input, output order, resize, Ctrl+C, and cleanup during compilation and execution.")


if __name__ == "__main__":
    main()
