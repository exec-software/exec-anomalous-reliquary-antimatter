#!/usr/bin/env python3
"""Verify v55 Rust and C++ starters through Antimatter's Code bridge."""

import argparse
from concurrent.futures import ThreadPoolExecutor
import json
import os
from pathlib import Path
import subprocess
import tempfile

from elf_package import packaged_server, private_env
from project_workflow import make_workspace
from smoke import bridge, request, serve


CHANNEL = "native-project:create"
RUST_ENTRY = "src/main.rs"
CPP_ENTRY = "main.cpp"


def creation_input(workspace, name, language, **overrides):
    return {"root": str(workspace), "directory": name, "name": name, "language": language} | overrides


def create(port, scope, name, language, *, status=200, **overrides):
    return bridge(port, CHANNEL, creation_input(scope[0], name, language, **overrides),
                  scope[1], scope[2], status=status)


def verify_files(project, entry, name, language):
    manifest = "Cargo.toml" if language == "rust" else "CMakeLists.txt"
    board = ".antimatter/project-board.json"
    assert {path.relative_to(project).as_posix() for path in project.rglob("*") if path.is_file()} == {manifest, entry, board}
    assert json.loads((project / board).read_text(encoding="utf-8")) == {
        "version": 1,
        "cards": [{"id": "entry", "path": entry, "label": name, "x": 40, "y": 40}],
        "edges": [],
    }
    assert f"Hello from {name}" in (project / entry).read_text(encoding="utf-8")
    if language == "rust":
        assert (project / manifest).read_text(encoding="utf-8") == (
            f'[package]\nname = "{name}"\nversion = "0.1.0"\nedition = "2021"\n'
        )
        assert "fn greeting_is_present()" in (project / entry).read_text(encoding="utf-8")
    else:
        contents = (project / manifest).read_text(encoding="utf-8")
        assert f"project({name} LANGUAGES CXX)" in contents
        assert "set(CMAKE_CXX_STANDARD 20)" in contents
        assert f"add_test(NAME smoke COMMAND {name})" in contents


def verify_open(port, thread, parent, child, entry):
    assert bridge(port, "workspace:set-directory", thread, str(child)) == str(child)
    opened = bridge(port, "env:open", None, thread)
    assert opened["root"] == str(child)
    file = bridge(port, "env:read", entry, str(child), thread, opened["identity"])
    assert file["text"] == (child / entry).read_text(encoding="utf-8")
    assert bridge(port, "workspace:set-directory", thread, str(parent)) == str(parent)
    assert bridge(port, "env:open", None, thread)["root"] == str(parent)


def verify_rejections(port, scope, workspace, outside):
    for name in ("_not_valid", "1not_valid", "a-b", "a b", "a/b", 'a"b', "a" * 65):
        create(port, scope, name, "rust", status=422)
    create(port, scope, "disabled_language", "ny", status=422)
    create(port, scope, "escape", "cpp", directory="../outside", status=422)
    create(port, scope, "different", "cpp", directory="unselected", status=422)
    create(port, scope, "unconfirmed", "cpp", root=str(outside), status=422)
    bridge(port, CHANNEL, creation_input(workspace, "old_scope", "cpp"), scope[1], "old identity", status=422)
    bridge(port, CHANNEL, creation_input(workspace, "missing_chat", "cpp"), "missing-thread", scope[2], status=422)

    occupied = workspace / "occupied"
    occupied.mkdir()
    (occupied / "keep.txt").write_text("keep\n", encoding="utf-8")
    (workspace / "linked").symlink_to(outside, target_is_directory=True)
    (workspace / "file_here").write_text("existing regular file\n", encoding="utf-8")
    for name in ("occupied", "linked", "file_here"):
        create(port, scope, name, "rust", status=422)
    assert list(occupied.iterdir()) == [occupied / "keep.txt"]
    assert (workspace / "linked").resolve() == outside and list(outside.iterdir()) == []
    assert (workspace / "file_here").read_text(encoding="utf-8") == "existing regular file\n"


def verify_concurrent_creation(port, scope, workspace):
    payload = json.dumps({"channel": CHANNEL, "args": [creation_input(workspace, "simultaneous", "cpp"), *scope[1:]]})
    headers = {"Origin": f"http://127.0.0.1:{port}", "Content-Type": "application/json"}
    with ThreadPoolExecutor(max_workers=2) as executor:
        requests = [executor.submit(request, port, "POST", "/api/bridge", headers, payload) for _ in range(2)]
        results = [item.result() for item in requests]
    assert sorted(status for status, _ in results) == [200, 422], results
    verify_files(workspace / "simultaneous", CPP_ENTRY, "simultaneous", "cpp")


def verify_toolchains(rust, cpp, temporary):
    rust_env = os.environ | {"CARGO_TARGET_DIR": str(temporary / "cargo target")}
    subprocess.run(["cargo", "test", "--offline", "--quiet"], cwd=rust, env=rust_env, check=True, timeout=45)
    printed = subprocess.check_output(["cargo", "run", "--offline", "--quiet"], cwd=rust,
                                      env=rust_env, text=True, timeout=30)
    assert printed.strip() == "Hello from hello_rust", printed
    build = temporary / "cmake build"
    subprocess.run(["cmake", "-S", cpp, "-B", build], check=True, stdout=subprocess.DEVNULL, timeout=30)
    subprocess.run(["cmake", "--build", build], check=True, stdout=subprocess.DEVNULL, timeout=45)
    subprocess.run(["ctest", "--test-dir", build, "--output-on-failure"], check=True, timeout=30)
    printed = subprocess.check_output([build / "hello_cpp"], text=True, timeout=15)
    assert printed.strip() == "Hello from hello_cpp", printed


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--package", type=Path, help="Test a relocated standalone ELF bundle")
    parser.add_argument("--toolchains", action="store_true", help="Also build, test and run the starters with Cargo and CMake")
    arguments = parser.parse_args()
    with tempfile.TemporaryDirectory(prefix="antimatter-native-starters-") as scratch:
        root = Path(scratch)
        workspace, outside, cwd = root / "Code workspace Ω", root / "outside", root / "unrelated cwd"
        for directory in (workspace, outside, cwd):
            directory.mkdir()
        environment = {"NIL_SDK_PATH": "", "ANTIMATTER_STATE_DIR": str(root / "profile")}
        host = (packaged_server(arguments.package.resolve(), cwd, private_env(root / "runtime") | environment)
                if arguments.package else serve(root / "profile", environment))
        with host as port:
            status = bridge(port, "ny:status")
            assert status["nativeCreate"] and not status["nativeBuild"], status
            scope = make_workspace(port, workspace)
            verify_rejections(port, scope, workspace, outside)
            for name, language, entry in (("hello_rust", "rust", RUST_ENTRY), ("hello_cpp", "cpp", CPP_ENTRY)):
                project = workspace / name
                assert create(port, scope, name, language) == {"root": str(project), "entry": entry}
                verify_files(project, entry, name, language)
                verify_open(port, scope[1], workspace, project, entry)
            verify_concurrent_creation(port, scope, workspace)
            assert sorted(path.name for path in workspace.iterdir()) == [
                "file_here", "hello_cpp", "hello_rust", "linked", "occupied", "simultaneous",
            ]
        if arguments.toolchains:
            verify_toolchains(workspace / "hello_rust", workspace / "hello_cpp", root)
    print("Rust and C++ starters verified existing files, atomic creation, workspace reopening, and board metadata.")


if __name__ == "__main__":
    main()
