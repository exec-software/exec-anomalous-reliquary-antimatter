#!/usr/bin/env python3
"""Run a mixed Matrix and Ny project through the standalone Code bridge."""

import argparse
import os
from pathlib import Path
from shlex import quote
import tempfile
import time

from elf_package import packaged_server, private_env
from project_workflow import make_workspace, manifest, prepare_sdk
from smoke import bridge, serve


MATRIX_ENTRY = '''book application

read everything from fixture

main returns override integer begin paragraph
    evaluate run-fixture with nothing
    give 7
end paragraph
'''

NY_FIXTURE = '''module fixture

import nil.std.datetime
import nil.std.io

pub fn run_fixture()
    let greeting = nil::std::io::read_text("greeting.txt").unwrap()
    nil::std::io::writeln(greeting)
    nil::std::io::flush()
    nil::std::io::write_error("Ny stderr λ 🧪\\n")
    while not nil::std::io::exists("continue-run")
        nil::std::datetime::sleep(20)
    end while
    if nil::std::io::exists("large-output") then
        let mut lines = 0
        while lines < 2000
            nil::std::io::writeln("A longer line of UTF-8 output λ 🧪")
            lines = lines + 1
        end while
    end if
    nil::std::io::writeln("Final stdout")
    nil::std::io::write_error("Final stderr\\n")
    nil::std::io::write_text("finished-run", "finished").unwrap()
end fn
'''

GREETING = "Matrix and Ny from the project directory 🧪"
FIRST_ERROR = "Ny stderr λ 🧪"
LARGE_LINE = "A longer line of UTF-8 output λ 🧪\n"


def prepare_project(workspace):
    project = workspace / "nested project"
    source_dir = project / "src"
    source_dir.mkdir(parents=True)
    source = source_dir / "main.matrix"
    source.write_text(MATRIX_ENTRY, encoding="utf-8")
    (source_dir / "fixture.ny").write_text(NY_FIXTURE, encoding="utf-8")
    (project / "greeting.txt").write_text(GREETING, encoding="utf-8")
    (workspace / "greeting.txt").write_text("Wrong working directory", encoding="utf-8")
    manifest(project / "nil.project.json", "src/main.matrix", "mixed-run", includePaths=["src"])
    return project, source


def start(port, workspace, path):
    return Run(port, bridge(port, "nil-project:start", "run", str(path), *workspace, "vm"))


class Run:
    def __init__(self, port, response):
        self.port = port
        self.receipt = response["receipt"]
        self.state = response["run"]
        assert not response["done"] and self.state["id"] == self.receipt and self.state["exit"] is None, response
        self.stdout = ""
        self.stderr = ""
        self.offsets = (0, 0)
        self.exit = None

    def wait(self, condition):
        deadline = time.monotonic() + 15
        while time.monotonic() < deadline:
            update = bridge(self.port, "nil-project:read-run", self.receipt, *self.offsets)
            offsets = (update["stdoutNext"], update["stderrNext"])
            assert offsets[0] >= self.offsets[0] and offsets[1] >= self.offsets[1], update
            self.stdout += update["stdout"]
            self.stderr += update["stderr"]
            self.offsets = offsets
            self.exit = update["exit"]
            if condition():
                return
            if self.exit is not None:
                break
            time.sleep(0.03)
        raise AssertionError((self.stdout, self.stderr, self.exit))

    def wait_for_program(self):
        self.wait(lambda: GREETING in self.stdout and FIRST_ERROR in self.stderr)
        assert self.exit is None, self.exit

    def wait_for_exit(self):
        self.wait(lambda: self.exit is not None)
        return self.exit

    def cancel(self):
        bridge(self.port, "nil-project:cancel", self.receipt)


def verify_run(port, workspace, project, source):
    tools = bridge(port, "ny:status")
    assert tools["available"] and tools["canRun"], tools
    bridge(port, "nil-project:start", "run", str(source), *workspace, "native", status=422)
    bridge(port, "nil-project:start", "run", str(source), *workspace[:2], "stale", "vm", status=422)

    release = project / "continue-run"
    finished = project / "finished-run"
    run = start(port, workspace, source)
    assert run.state["spec"]["cwd"] == str(project), run.state
    run.wait_for_program()
    assert run.stdout == GREETING + "\n", run.stdout
    assert run.stdout.count(GREETING) == run.stderr.count(FIRST_ERROR) == 1
    repeated = bridge(port, "nil-project:read-run", run.receipt, 0, 0)
    assert (repeated["stdout"], repeated["stderr"], repeated["exit"]) == (run.stdout, run.stderr, None)
    bridge(port, "nil-project:read-run", run.receipt, -1, 0, status=400)
    assert not finished.exists()
    assert bridge(port, "setup:get")["showOnStartup"] is True
    release.touch()
    assert run.wait_for_exit()["code"] == 7, run.exit
    assert run.stdout == GREETING + "\nFinal stdout\n", run.stdout
    assert "Final stderr" in run.stderr and run.stderr.count(FIRST_ERROR) == 1, run.stderr
    assert run.offsets == (len(run.stdout.encode()), len(run.stderr.encode())), run.offsets
    assert finished.read_text(encoding="utf-8") == "finished"

    artifact = project / "build" / "mixed-run.nil"
    previous_build = artifact.read_bytes()
    finished.unlink()
    source.write_text(MATRIX_ENTRY.replace("give 7", "give unknown-fixture-value"), encoding="utf-8")
    failed = start(port, workspace, project / "nil.project.json")
    assert failed.wait_for_exit()["code"] != 0, failed.exit
    assert "main.matrix" in failed.stderr and "unknown_fixture_value" in failed.stderr, failed.stderr
    assert GREETING not in failed.stdout and not finished.exists()
    assert artifact.read_bytes() == previous_build

    release.unlink()
    source.write_text(MATRIX_ENTRY.replace("give 7", "give 0"), encoding="utf-8")
    cancelled = start(port, workspace, source)
    cancelled.wait_for_program()
    cancelled.cancel()
    exit_status = cancelled.wait_for_exit()
    assert exit_status["code"] != 0 or exit_status.get("signal"), exit_status
    assert "Final stdout" not in cancelled.stdout and not finished.exists()

    release.touch()
    (project / "large-output").touch()
    recovered = start(port, workspace, source)
    assert recovered.wait_for_exit()["code"] == 0, recovered.exit
    assert recovered.stdout == GREETING + "\n" + LARGE_LINE * 2000 + "Final stdout\n"
    assert recovered.offsets == (len(recovered.stdout.encode()), len(recovered.stderr.encode())), recovered.offsets
    assert finished.exists()


def wait_for_pid(started):
    deadline = time.monotonic() + 8
    while time.monotonic() < deadline:
        if started.is_file():
            pid = started.read_text(encoding="utf-8").strip()
            if pid.isdigit():
                return int(pid)
        time.sleep(0.025)
    raise AssertionError(f"The process did not write its PID to {started}")


def verify_gone(pid, task):
    assert not process_running(pid), f"{task} process {pid} survived"


def process_running(pid):
    try:
        os.kill(pid, 0)
    except ProcessLookupError:
        return False
    return True


def install_sleeping_tool(tool, marker):
    tool.write_text(f'#!/bin/sh\nprintf "%s\\n" "$$" > {quote(str(marker))}\nexec sleep 120\n', encoding="utf-8")
    tool.chmod(0o755)


def verify_compiler_cancel(port, workspace, source, started):
    run = start(port, workspace, source)
    pid = wait_for_pid(started)
    run.cancel()
    exit_status = run.wait_for_exit()
    assert exit_status["code"] != 0 or exit_status.get("signal"), exit_status
    assert not run.stdout and GREETING not in run.stderr, (run.stdout, run.stderr)
    verify_gone(pid, "Cancelled compiler")


def verify_repeat_runs(port, workspace, source, started):
    for _ in range(18):
        run = start(port, workspace, source)
        assert run.wait_for_exit()["code"] == 0 and run.stdout == "Short run\n", (run.exit, run.stderr)

    # A client may stop reading before collecting the final output.
    for _ in range(6):
        started.unlink(missing_ok=True)
        run = start(port, workspace, source)
        pid = wait_for_pid(started)
        deadline = time.monotonic() + 5
        while process_running(pid) and time.monotonic() < deadline:
            time.sleep(0.025)
        verify_gone(pid, "Short interpreter")
    assert run.wait_for_exit()["code"] == 0 and run.stdout == "Short run\n", (run.exit, run.stderr)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--package", type=Path, help="Test an extracted ELF bundle")
    options = parser.parse_args()

    with tempfile.TemporaryDirectory(prefix="antimatter-project-run-") as scratch:
        root = Path(scratch)
        sdk = root / "trusted SDK"
        prepare_sdk(sdk)
        workspace = root / "confirmed workspace"
        project, source = prepare_project(workspace)
        cwd = root / "unrelated cwd"
        cwd.mkdir()
        env = private_env(root / "runtime environment")

        def server(profile, selected_sdk):
            overrides = {"NIL_SDK_PATH": str(selected_sdk)}
            if not options.package:
                return serve(profile, overrides)
            return packaged_server(options.package.resolve(), cwd, env | overrides | {
                "ANTIMATTER_STATE_DIR": str(profile),
            })

        with server(root / "profile", sdk) as port:
            scope = make_workspace(port, workspace)
            verify_run(port, scope, project, source)

        started = root / "compiler pid"
        compiler = sdk / "nilcompiler"
        compiler.rename(sdk / "real-nilcompiler")
        install_sleeping_tool(compiler, started)
        with server(root / "slow compiler profile", sdk) as port:
            scope = make_workspace(port, workspace)
            verify_compiler_cancel(port, scope, source, started)

        compiler.unlink()
        (sdk / "real-nilcompiler").rename(compiler)
        interpreter = sdk / "nilinterpreter"
        interpreter.unlink()
        started = root / "interpreter pid"
        install_sleeping_tool(interpreter, started)
        with server(root / "slow interpreter profile", sdk) as port:
            scope = make_workspace(port, workspace)
            start(port, scope, source)
            pid = wait_for_pid(started)
        verify_gone(pid, "Interpreter after Antimatter shutdown")

        quick_project = workspace / "short project"
        quick_project.mkdir()
        quick_source = quick_project / "main.ny"
        quick_source.write_text('fn main() -> i32\n    return 0\nend fn\n', encoding="utf-8")
        manifest(quick_project / "nil.project.json", "main.ny", "short-run")
        interpreter.write_text(f'#!/bin/sh\nprintf "%s\\n" "$$" > {quote(str(started))}\nprintf "Short run\\n"\n', encoding="utf-8")
        with server(root / "repeated runs profile", sdk) as port:
            scope = make_workspace(port, workspace)
            verify_repeat_runs(port, scope, quick_source, started)

        interpreter.unlink()
        with server(root / "build-only profile", sdk) as port:
            tools = bridge(port, "ny:status")
            assert tools["available"] and tools["builder"] and not tools["canRun"], tools
            scope = make_workspace(port, workspace)
            bridge(port, "nil-project:start", "run", str(source), *scope, "vm", status=422)

    print("NIL project Run streamed output, resolved the project directory, reported exit, and stopped cleanly.")


if __name__ == "__main__":
    main()
