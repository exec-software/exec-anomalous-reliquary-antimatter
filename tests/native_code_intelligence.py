#!/usr/bin/env python3
"""Exercise Code with real native language servers and the LLDB DAP adapter."""

import argparse
from pathlib import Path
import os
import shutil
import subprocess
import tempfile
import time
from urllib.parse import unquote, urlsplit

from elf_package import SYSTEM_PATH, packaged_server, private_env
from native_project_tools import Build, success
from project_debug import DebugSession
from project_language import position
from project_workflow import make_workspace
from smoke import bridge, serve


CPP = """#include <cstdio>

static int shade(int base) { return base + 2; }

int main(int argc, char** argv) {
    int amount = shade(40);
    std::printf("Native C++ %d [%s]\\n", amount, argc > 1 ? argv[1] : "");
    amount += 1;
    return amount - 36;
}
"""
CMAKE = """cmake_minimum_required(VERSION 3.20)
project(native_debug LANGUAGES CXX)
add_executable(native_sample main.cpp)
"""
RUST = """fn shade(base: i32) -> i32 { base + 2 }

fn main() {
    let amount = shade(40);
    let argument = std::env::args().nth(1).unwrap_or_default();
    println!("Native Rust {} [{}]", amount, argument);
    std::process::exit(amount - 35);
}
"""
CARGO = """[package]
name = "native_sample"
version = "0.1.0"
edition = "2021"
"""


def native_language(port, scope, method, document, *, status=200):
    receipt = bridge(port, "native-project:language-start", method, document, *scope, status=status)
    if status != 200:
        return
    assert isinstance(receipt, str) and receipt
    deadline = time.monotonic() + 25
    while time.monotonic() < deadline:
        update = bridge(port, "native-project:language-poll", receipt)
        if update["done"]:
            return update["result"]
        time.sleep(0.04)
    raise AssertionError((method, receipt))


def settled(query, predicate):
    result = None
    deadline = time.monotonic() + 38
    while time.monotonic() < deadline:
        result = query()
        if predicate(result):
            return result
        time.sleep(0.3)
    raise AssertionError(result)


def languages(port, scope, source, name):
    offset = source.index("shade(40)")
    document = {"path": name, "text": source, **position(source, offset + 2)}
    hover = settled(lambda: native_language(port, scope, "hover", document), lambda value: value and "shade" in str(value))
    assert hover and hover["contents"], hover
    locations = settled(lambda: native_language(port, scope, "definition", document), bool)
    target = next(item for item in locations if item.get("path") == name)
    uri = urlsplit(target["uri"])
    assert uri.scheme == "file" and unquote(uri.path) == str(Path(scope[0]) / name), target
    assert target["range"]["start"] == position(source, source.index("shade")), target

    partial = source[:offset] + source[offset:].replace("shade(40)", "sha", 1)
    completion = {"path": name, "text": partial, **position(partial, offset + 3)}
    matches = lambda candidates: candidates and any("shade" in item["label"] for item in candidates)
    settled(lambda: native_language(port, scope, "completion", completion), matches)

    rust = name.endswith(".rs")
    invalid = source[:offset] + source[offset:].replace("shade(40)", "" if rust else "unknown_antimatter_name(40)", 1)
    diagnostics = {"path": name, "text": invalid, **position(invalid, offset)}
    expected_problem = "expected expression" if rust else "unknown_antimatter_name"
    problems = lambda items: items and any(expected_problem in item["message"].lower() for item in items)
    settled(lambda: native_language(port, scope, "diagnostics", diagnostics), problems)
    assert (Path(scope[0]) / name).read_text(encoding="utf-8") == source
    bridge(port, "native-project:language-restart", *scope)
    settled(lambda: native_language(port, scope, "hover", document), lambda value: value and "shade" in str(value))


class NativeDebugSession(DebugSession):
    def __init__(self, port, scope, source, breakpoints, arguments=(), **options):
        request = {"root": scope[0], "source": source, "action": "build", "profile": "release", "args": list(arguments), **options}
        started = bridge(port, "native-project:debug", request, breakpoints, *scope[1:])
        self.port = port
        self.receipt = started["receipt"]
        self.state = started["state"]
        self.cursor = 0
        self.output = ""
        self.commands = {}
        self.done = False
        self.exit = None
        assert self.receipt and self.state["phase"] == "starting", started


def debug(port, scope, source, name, language, *, cancel=False):
    row = next(index for index, line in enumerate(source.splitlines(), 1) if f"Native {language}" in line)
    breakpoint = {"file": name, "line": row}
    session = NativeDebugSession(port, scope, name, [breakpoint], ["one argument $HOME"])
    session.wait(lambda: session.state["phase"] == "paused" and bool(session.state["frames"]), "initial native pause")
    if session.state["reason"] == "entry" and session.state["frames"][0].get("line") != row:
        session.command("continue")
        session.wait(lambda: session.state["phase"] == "paused" and session.state["reason"] == "breakpoint"
                     and bool(session.state["frames"]), "native source breakpoint")
    frame = session.state["frames"][0]
    assert (frame["file"], frame["line"]) == (name, row), session.state
    assert breakpoint in session.state["resolved"], session.state
    observed = session.command("evaluate", {"expression": "amount", "frameId": frame["id"]})
    assert observed["value"] == "42", observed
    if cancel:
        session.stop()
        return
    session.command("setBreakpoints", [])
    session.command("next")
    session.wait(lambda: session.state["phase"] == "paused" and session.state["reason"] == "step", "native next")
    session.command("continue")
    session.wait(lambda: session.done, "native exit")
    assert session.state["error"] is None and session.exit == {"code": 7}, (session.state, session.exit)
    assert f"Native {language} 42 [one argument $HOME]" in session.output, session.output


def verify_scope(port, scope, outside):
    valid = {"path": "main.cpp", "text": CPP, "line": 2, "character": 11}
    native_language(port, (*scope[:2], "obsolete identity"), "hover", valid, status=422)
    native_language(port, scope, "unavailable", valid, status=400)
    native_language(port, scope, "hover", {**valid, "path": str(outside / "outside.cpp")}, status=422)
    native_language(port, scope, "hover", {**valid, "path": "link.cpp"}, status=422)
    bridge(port, "native-project:language-restart", scope[0], "missing-thread", scope[2], status=422)
    request = {"root": scope[0], "source": "main.cpp", "action": "build", "profile": "debug"}
    bridge(port, "native-project:debug", request, [], scope[1], "obsolete identity", status=422)
    bridge(port, "native-project:debug", {**request, "target": "--invalid"}, [], *scope[1:], status=400)
    bridge(port, "native-project:debug", {**request, "source": "link.cpp"}, [], *scope[1:], status=422)
    bridge(port, "native-project:debug", request, [{}] * 4097, *scope[1:], status=422)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--package", type=Path, help="Test an extracted standalone ELF bundle")
    parser.add_argument("--tools", type=Path, action="append", default=[], help="Add a tool directory to the test PATH")
    parser.add_argument("--only", choices=("language", "debug"), help="Limit the check to one native Code workflow")
    options = parser.parse_args()
    rustup = shutil.which("rustup")
    cargo = (subprocess.check_output([rustup, "which", "cargo"], text=True).strip() if rustup else shutil.which("cargo"))
    if not cargo:
        parser.error("Cargo and rustc are required for the native fixtures")
    test_path = os.pathsep.join([*(str(tool.resolve()) for tool in options.tools), str(Path(cargo).parent), SYSTEM_PATH])
    required = ["cmake"]
    if options.only != "debug":
        required.extend(["clangd", "rust-analyzer"])
    if options.only != "language":
        required.append("lldb-dap" if shutil.which("lldb-dap", path=test_path) else "lldb-vscode")
    for tool in required:
        if not shutil.which(tool, path=test_path):
            parser.error(f"{tool} must be on the test PATH. Use --tools to add its directory.")
    with tempfile.TemporaryDirectory(prefix="antimatter-native-intelligence-") as scratch:
        root = Path(scratch)
        cpp, rust, outside = root / "C++ Tools", root / "Rust λ Code", root / "outside"
        for folder in (cpp, rust, outside):
            folder.mkdir()
        (cpp / "main.cpp").write_text(CPP, encoding="utf-8")
        (cpp / "CMakeLists.txt").write_text(CMAKE, encoding="utf-8")
        (rust / "src").mkdir()
        (rust / "src/main.rs").write_text(RUST, encoding="utf-8")
        (rust / "Cargo.toml").write_text(CARGO, encoding="utf-8")
        (outside / "outside.cpp").write_text(CPP, encoding="utf-8")
        (cpp / "link.cpp").symlink_to(outside / "outside.cpp")
        profile = root / "profile"
        environment = {
            "ANTIMATTER_STATE_DIR": str(profile),
            "NIL_SDK_PATH": "",
            "PATH": test_path,
            "CARGO_HOME": str(root / "cargo-home"),
            "CARGO_NET_OFFLINE": "true",
        }
        host = (packaged_server(options.package.resolve(), outside, private_env(root / "runtime") | environment)
                if options.package else serve(profile, environment))
        with host as port:
            status = bridge(port, "ny:status")
            assert status["nativeLanguage"] and status["nativeDebug"], status
            scope = make_workspace(port, cpp)
            if not options.only:
                verify_scope(port, scope, outside)
            if options.only != "debug":
                success(Build(port, scope, "build").wait())
                languages(port, scope, CPP, "main.cpp")
            if options.only != "language":
                debug(port, scope, CPP, "main.cpp", "C++")
            scope = make_workspace(port, rust)
            if options.only != "debug":
                languages(port, scope, RUST, "src/main.rs")
            if options.only != "language":
                debug(port, scope, RUST, "src/main.rs", "Rust")
                debug(port, scope, RUST, "src/main.rs", "Rust", cancel=True)
    print("Native Code tools verified language queries and debugging through the scoped ELF bridge.")


if __name__ == "__main__":
    main()
