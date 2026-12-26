#!/usr/bin/env python3
"""Exercise installed Rust and C++ tools through Code on the ELF interpreter."""

import argparse
import os
from pathlib import Path
import shutil
import subprocess
import tempfile
import time

from elf_package import SYSTEM_PATH, packaged_server, private_env
from project_run import Run
from project_workflow import make_workspace
from smoke import bridge, serve


GREETING = "native output from the project folder λ"
RUST = r"""use std::{env, fs};
fn main() {
    println!("{}", fs::read_to_string("greeting.txt").unwrap());
    for arg in env::args().skip(1) {
        println!("arg=[{}]", arg);
    }
    eprintln!("native stderr");
    if std::path::Path::new("interactive").exists() {
        println!("native input ready");
        let mut reply = String::new();
        std::io::stdin().read_line(&mut reply).unwrap();
        println!("native reply=[{}]", reply.trim_end());
    }
    if std::path::Path::new("wait").exists() {
        std::thread::sleep(std::time::Duration::from_secs(45));
    }
    std::process::exit(7);
}
#[test]
fn sample() { assert_eq!(2 + 2, 4); }
"""
CPP = r"""#include <fstream>
#include <iostream>
#include <string>
int main() {
    std::string message;
    std::getline(std::ifstream("greeting.txt"), message);
    std::cout << message << '\n';
    return 0;
}
"""
CMAKE = """cmake_minimum_required(VERSION 3.20)
project(native_sample LANGUAGES CXX)
add_executable(sample main.cpp)
add_executable(second other.cpp)
enable_testing()
add_test(NAME sample COMMAND sample)
set_tests_properties(sample PROPERTIES WORKING_DIRECTORY "${CMAKE_SOURCE_DIR}")
"""


def inspect(port, scope, source="", **options):
    return bridge(port, "native-project:inspect", source, *scope, **options)


def start(port, scope, mode, **options):
    status = options.pop("status", 200)
    terminal = options.pop("terminal", None)
    payload = {"root": scope[0], "action": "build" if mode == "run" else mode, "profile": "debug", **options}
    args = (mode, payload, scope[1], scope[2])
    if terminal is not None:
        args += (terminal,)
    return bridge(port, "native-project:start", *args, status=status)


class Build:
    def __init__(self, port, scope, mode, **options):
        self.port = port
        self.receipt = start(port, scope, mode, **options)["receipt"]
        self.output = ""
        self.offset = 0

    def wait(self):
        deadline = time.monotonic() + 45
        while time.monotonic() < deadline:
            update = bridge(self.port, "native-project:poll", self.receipt, self.offset)
            assert update["outputNext"] >= self.offset, update
            self.output += update["output"]
            self.offset = update["outputNext"]
            if update["done"]:
                return update["result"]
            time.sleep(0.035)
        raise AssertionError(self.output)

    def cancel(self):
        bridge(self.port, "native-project:cancel", self.receipt)


def success(result):
    assert result["success"] and not result["cancelled"] and result["exitCode"] == 0, result
    return result


def program(port, build):
    success(build["build"])
    return Run(port, {"receipt": build["receipt"], "run": build["run"], "done": False})


def verify_scope(port, scope, outside):
    inspect(port, scope, "../outside/main.rs", status=422)
    inspect(port, (*scope[:2], "stale"), status=422)
    inspect(port, (str(outside), *scope[1:]), status=422)
    inspect(port, scope, "link.rs", status=422)
    start(port, scope, "run", target="--help", status=400)
    start(port, scope, "run", args=["nul\x00suffix"], status=400)
    start(port, scope, "run", args=[3], status=400)
    start(port, scope, "run", args=[""] * 129, status=400)
    start(port, scope, "run", profile="other", status=400)
    start(port, scope, "build", action="run", status=400)
    start(port, scope, "check", terminal={"columns": 92, "rows": 29}, status=400)
    start(port, scope, "run", terminal={"columns": 5000, "rows": 29}, status=400)


def verify_rust(port, scope, root):
    project = inspect(port, scope, "src/main.rs")
    assert project["kind"] == "cargo" and project["source"] == "src/main.rs", project
    assert project["tools"]["cargo"], project
    cache = Path(project["buildDirectory"])
    assert not cache.is_relative_to(root)
    success(Build(port, scope, "check").wait())
    tests = Build(port, scope, "test")
    success(tests.wait())
    assert "1 passed" in tests.output, tests.output

    build = Build(port, scope, "build", target="starter").wait()
    artifact = next(item for item in success(build)["artifacts"] if item["name"] == "starter")
    assert Path(artifact["path"]).is_relative_to(cache) and artifact["executable"]
    arguments = ["one value", "", "'literal' $HOME"]
    run = program(port, Build(port, scope, "run", target="starter", args=arguments).wait())
    assert run.state["spec"]["cwd"] == str(root)
    assert run.wait_for_exit()["code"] == 7
    assert GREETING in run.stdout and "native stderr" in run.stderr, (run.stdout, run.stderr)
    assert run.stdout.splitlines()[1:] == [f"arg=[{arg}]" for arg in arguments], run.stdout

    (root / "wait").touch()
    waiting = program(port, Build(port, scope, "run").wait())
    waiting.wait(lambda: GREETING in waiting.stdout)
    waiting.cancel()
    assert waiting.wait_for_exit()["code"] != 0 or waiting.exit.get("signal"), waiting.exit
    (root / "wait").unlink()

    (root / "interactive").touch()
    terminal = program(port, Build(port, scope, "run", terminal={"columns": 92, "rows": 29}).wait())
    assert terminal.state["terminal"]
    terminal.wait(lambda: "native input ready" in terminal.stdout)
    bridge(port, "nil-project:resize-terminal", terminal.receipt, 84, 28)
    bridge(port, "nil-project:write-terminal", terminal.receipt, "interactive λ\n".encode().hex())
    assert terminal.wait_for_exit()["code"] == 7
    assert "native reply=[interactive λ]" in terminal.stdout and "native stderr" in terminal.stdout, terminal.stdout
    (root / "interactive").unlink()

    source = root / "src/main.rs"
    source.write_text(RUST.replace("println!", "unknown_macro!", 1), encoding="utf-8")
    failed = Build(port, scope, "run").wait()
    assert not failed["build"]["success"] and not failed.get("run"), failed
    assert "unknown_macro" in failed["build"]["output"], failed
    assert any(item.get("path") == "src/main.rs" for item in failed["build"]["diagnostics"]), failed
    source.write_text(RUST, encoding="utf-8")


def verify_cpp(port, scope, root):
    project = inspect(port, scope)
    assert project["kind"] == "cmake" and project["source"] is None, project
    assert project["tools"]["cmake"] and project["tools"]["ctest"], project
    build = Build(port, scope, "test", target="sample", profile="release")
    success(build.wait())
    assert "100% tests passed" in build.output, build.output
    run = program(port, Build(port, scope, "run", target="sample", profile="release").wait())
    assert run.wait_for_exit()["code"] == 0 and GREETING in run.stdout, (run.exit, run.stdout)

    source = root / "main.cpp"
    source.write_text(CPP + "\ninvalid declaration!\n", encoding="utf-8")
    failed = Build(port, scope, "check", target="sample").wait()
    assert not failed["success"] and "main.cpp" in failed["output"], failed
    assert any(item.get("path") == "main.cpp" for item in failed["diagnostics"]), failed
    source.write_text(CPP, encoding="utf-8")


def verify_build_cancel(port, scope, root):
    manifest = root / "CMakeLists.txt"
    manifest.write_text(CMAKE + """
file(WRITE "${CMAKE_BINARY_DIR}/started" "true")
execute_process(COMMAND "${CMAKE_COMMAND}" -E sleep 40)
""", encoding="utf-8")
    location = Path(inspect(port, scope)["buildDirectory"])
    build = Build(port, scope, "build", target="sample")
    deadline = time.monotonic() + 15
    while time.monotonic() < deadline and not list(location.rglob("started")):
        time.sleep(0.04)
    assert list(location.rglob("started")), location
    build.cancel()
    result = build.wait()
    assert result["cancelled"] and not result["success"], result
    manifest.write_text(CMAKE, encoding="utf-8")
    success(Build(port, scope, "build", target="sample").wait())


def verify_standalone(port, scope):
    assert inspect(port, scope) is None
    for name, kind in (("main.rs", "rust-file"), ("main.cpp", "cpp-file")):
        project = inspect(port, scope, name)
        assert project["kind"] == kind and project["source"] == name, project
        success(Build(port, scope, "check", source=name).wait())
        run = program(port, Build(port, scope, "run", source=name).wait())
        expected = 7 if kind == "rust-file" else 0
        assert run.wait_for_exit()["code"] == expected and GREETING in run.stdout, (run.exit, run.stdout)


def verify_cache_boundary(port, scope, outside):
    cache = Path(inspect(port, scope)["buildDirectory"])
    archive = cache.with_name(cache.name + "-saved")
    cache.rename(archive)
    cache.symlink_to(outside, target_is_directory=True)
    try:
        start(port, scope, "build", status=422)
        assert [path.name for path in outside.iterdir()] == ["main.rs"]
    finally:
        cache.unlink()
        archive.rename(cache)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--package", type=Path, help="Test a relocated standalone ELF bundle")
    options = parser.parse_args()
    rustup = shutil.which("rustup")
    cargo = Path(subprocess.check_output([rustup, "which", "cargo"], text=True).strip()) if rustup else Path(shutil.which("cargo"))
    with tempfile.TemporaryDirectory(prefix="antimatter-native-tools-") as scratch:
        root = Path(scratch)
        rust, cpp, outside, single, profile = (root / folder for folder in ("Rust workspace Ω", "C++ workspace", "outside", "plain sources", "profile"))
        for directory in (rust, cpp, outside, single):
            directory.mkdir()
        (rust / "src").mkdir()
        (rust / "src/main.rs").write_text(RUST, encoding="utf-8")
        (rust / "Cargo.toml").write_text('[package]\nname = "starter"\nversion = "0.1.0"\nedition = "2021"\n', encoding="utf-8")
        (cpp / "main.cpp").write_text(CPP, encoding="utf-8")
        (cpp / "other.cpp").write_text("int main() { return 1; }\n", encoding="utf-8")
        (cpp / "CMakeLists.txt").write_text(CMAKE, encoding="utf-8")
        (single / "main.rs").write_text(RUST, encoding="utf-8")
        (single / "main.cpp").write_text(CPP, encoding="utf-8")
        (outside / "main.rs").write_text(RUST, encoding="utf-8")
        (rust / "link.rs").symlink_to(outside / "main.rs")
        for directory in (rust, cpp, single):
            (directory / "greeting.txt").write_text(GREETING, encoding="utf-8")
        overrides = {
            "ANTIMATTER_STATE_DIR": str(profile),
            "NIL_SDK_PATH": "",
            "PATH": str(cargo.parent) + os.pathsep + SYSTEM_PATH,
            "CARGO_HOME": str(root / "cargo-home"),
            "CARGO_NET_OFFLINE": "true",
        }
        host = (packaged_server(options.package.resolve(), outside, private_env(root / "runtime") | overrides)
                if options.package else serve(profile, overrides))
        with host as port:
            status = bridge(port, "ny:status")
            assert status["nativeProjects"] and not status["nativeBuild"], status
            scope = make_workspace(port, rust)
            verify_scope(port, scope, outside)
            verify_rust(port, scope, rust)
            verify_cache_boundary(port, scope, outside)
            cpp_scope = make_workspace(port, cpp)
            inspect(port, scope, status=422)
            verify_cpp(port, cpp_scope, cpp)
            verify_build_cancel(port, cpp_scope, cpp)
            verify_standalone(port, make_workspace(port, single))
    print("Native project and standalone tools verified detection, real builds and tests, arguments, output, cancellation, and workspace boundaries.")


if __name__ == "__main__":
    main()
