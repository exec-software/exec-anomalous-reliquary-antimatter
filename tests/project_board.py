#!/usr/bin/env python3
"""Verify v55 Code Board storage, source links, and workspace boundaries."""

import argparse
from concurrent.futures import ThreadPoolExecutor
from hashlib import sha256
import json
import os
from pathlib import Path
import shutil
import subprocess
import tempfile

from elf_package import SYSTEM_PATH, packaged_server, private_env
from native_project_tools import Build, success
from project_workflow import make_workspace
from smoke import bridge, serve


BOARD = ".antimatter/project-board.json"
EMPTY = sha256(b"").hexdigest()


def call(port, scope, operation, request=None, *, status=200):
    root, thread, identity = scope
    input_value = root if request is None else {"root": root, **request}
    return bridge(port, f"native-project:{operation}", input_value, thread, identity, status=status)


def info(port, scope):
    return call(port, scope, "board")


def card(identifier, path, label=None, x=40, y=40):
    return {"id": identifier, "path": path, "label": label or identifier, "x": x, "y": y}


def link(source, dependency):
    return {"from": source, "to": dependency}


def snapshot(port, scope, path):
    return bridge(port, "env:read", path, *scope)


def board_edit(board, **items):
    return {"expectedRevision": board["revision"], "cards": board["cards"], "edges": board["edges"], **items}


def saved(port, scope, board, **items):
    result = call(port, scope, "save-board", board_edit(board, **items))
    assert result["saved"], result
    return result["board"]


def create_source(port, scope, path, name, language, *, status=200):
    response = call(port, scope, "create-source", {"path": path, "name": name, "language": language}, status=status)
    if status == 200:
        assert response == {"path": path}, response
    return response


def connect(port, scope, board, source, dependency, *, revision=None, status=200, **items):
    request = board_edit(board, **items)
    request["sourceRevision"] = revision if revision is not None else snapshot(port, scope, source["path"])["revision"]
    request["edge"] = link(source["id"], dependency["id"])
    return call(port, scope, "connect-cards", request, status=status)


def expect_model(path, board):
    data = path.read_bytes()
    assert board["revision"] == sha256(data).hexdigest()
    assert json.loads(data) == {"version": 1, "cards": board["cards"], "edges": board["edges"]}


def verify_initial_conflicts(port, scope, workspace):
    start = info(port, scope)
    assert start == {"root": str(workspace), "revision": EMPTY, "cards": [], "edges": []}
    (workspace / "main.rs").write_text("fn main() {}\n", encoding="utf-8")
    (workspace / ".antimatter").mkdir()
    (workspace / ".antimatter/keep.txt").write_text("keep", encoding="utf-8")
    with ThreadPoolExecutor(max_workers=2) as executor:
        tasks = [executor.submit(call, port, scope, "save-board", board_edit(start, cards=[
            card("entry", "main.rs", label=label, x=38.5, y=72.25)
        ])) for label in ("Edition A", "Edition B")]
    first, second = (task.result() for task in tasks)
    assert sorted((first["saved"], second["saved"])) == [False, True], (first, second)
    assert first["board"] == second["board"] == info(port, scope), (first, second)
    current = first["board"]
    assert current["cards"][0]["x"] == 38.5 and current["cards"][0]["y"] == 72.25, current
    expect_model(workspace / BOARD, current)
    assert (workspace / ".antimatter/keep.txt").read_text(encoding="utf-8") == "keep"
    assert {entry.name for entry in (workspace / ".antimatter").iterdir()} == {"project-board.json", "keep.txt"}
    return current


def verify_invalid_boards(port, scope, workspace, outside, current):
    (workspace / "escape.rs").symlink_to(outside / "outside.rs")
    (workspace / "escaped").symlink_to(outside, target_is_directory=True)
    main = current["cards"][0]
    helper = card("helper", "new-module.rs")
    good_pair = [main, helper]
    previous = (workspace / BOARD).read_bytes()
    cases = [
        {"cards": [main, card("entry", "other.rs")]},
        {"cards": [main, card("duplicate-path", "main.rs")]},
        {"cards": [card("slash/id", "main.rs")]},
        {"cards": [card("invalid-x", "main.rs", x=-5)]},
        {"cards": [card("invalid-y", "main.rs", y=20001)]},
        {"cards": [card(f"card-{index}", f"file-{index}.rs") for index in range(501)]},
        {"cards": good_pair, "edges": [link("entry", "helper")] * 2001},
        {"cards": [card("outside", "../outside/outside.rs")]},
        {"cards": [card("escape", "escape.rs")]},
        {"cards": [card("escaped-dir", "escaped/outside.rs")]},
        {"edges": [link("entry", "entry")]},
        {"edges": [link("entry", "unknown")]},
        {"cards": good_pair, "edges": [link("entry", "helper"), link("entry", "helper")]},
        {"cards": good_pair, "edges": [link("entry", "helper"), link("helper", "entry")]},
    ]
    for fields in cases:
        call(port, scope, "save-board", board_edit(current, **fields), status=422)
    call(port, (*scope[:2], "stale"), "board", status=422)
    call(port, (str(outside), *scope[1:]), "save-board", board_edit(current), status=422)
    call(port, (scope[0], "other-chat", scope[2]), "board", status=422)
    assert (workspace / BOARD).read_bytes() == previous
    assert not (outside / ".antimatter").exists()
    assert info(port, scope) == current


def verify_rust(port, scope, workspace, outside):
    current = info(port, scope)
    assert current["cards"] == [card("entry", "src/main.rs", "BoardRust")], current
    source = current["cards"][0]
    helper = card("helper", "src/helper.rs")
    child = card("child", "src/helper/child.rs")
    for item in (helper, child):
        create_source(port, scope, item["path"], item["label"], "rust")
        name = item["label"]
        content = f"pub fn {name}() -> &'static str {{\n    \"{name}\"\n}}\n"
        assert (workspace / item["path"]).read_text(encoding="utf-8") == content
    create_source(port, scope, helper["path"], "overwrite", "rust", status=422)
    create_source(port, scope, "src/while.rs", "while", "rust", status=422)
    create_source(port, scope, "src/wrong.hpp", "wrong", "rust", status=422)
    create_source(port, scope, "../outside/file.rs", "file", "rust", status=422)
    original = (workspace / source["path"]).read_bytes()
    stale = snapshot(port, scope, source["path"])["revision"]
    (workspace / source["path"]).write_bytes(original + b"\n// external source edit\n")
    cards = [source, helper, child]
    current = saved(port, scope, current, cards=cards)
    connect(port, scope, current, source, helper, revision=stale, status=422)
    connect(port, scope, current, source, child, status=422)
    assert b"mod " not in (workspace / source["path"]).read_bytes().split(b"// external source edit")[1]

    connected = connect(port, scope, current, source, helper)
    assert connected["saved"] and connected["sourceApplied"] and connected["board"]["edges"] == [link("entry", "helper")], connected
    assert (workspace / source["path"]).read_bytes().endswith(b"\nmod helper;\n")
    assert b"// external source edit" in (workspace / source["path"]).read_bytes()
    before = (workspace / source["path"]).read_bytes()
    stale_board = connect(port, scope, current, source, helper)
    assert not stale_board["saved"] and not stale_board["sourceApplied"] and stale_board["board"] == connected["board"], stale_board
    again = connect(port, scope, connected["board"], source, helper)
    assert again["saved"] and (workspace / source["path"]).read_bytes() == before, again

    nested = connect(port, scope, again["board"], helper, child)
    assert nested["saved"] and (workspace / helper["path"]).read_bytes().endswith(b"\nmod child;\n"), nested
    connect(port, scope, nested["board"], child, helper, status=422)
    assert nested["board"] == info(port, scope)
    kept = saved(port, scope, nested["board"], edges=[link("helper", "child")])
    assert (workspace / source["path"]).read_bytes() == before
    assert kept["edges"] == [link("helper", "child")]
    expect_model(workspace / BOARD, kept)
    assert sorted(path.name for path in outside.iterdir()) == ["outside.rs"]
    return kept


def verify_cpp(port, scope, workspace):
    current = info(port, scope)
    assert current["cards"] == [card("entry", "main.cpp", "BoardCpp")], current
    source = current["cards"][0]
    helper = card("helper", "include/helper.hpp")
    bad = card("bad", 'include/quote".hpp')
    create_source(port, scope, helper["path"], "helper", "cpp")
    assert (workspace / helper["path"]).read_text(encoding="utf-8") == (
        '#pragma once\n\ninline const char* helper() {\n    return "helper";\n}\n'
    )
    create_source(port, scope, "include/types.cpp", "types", "cpp", status=422)
    (workspace / bad["path"]).write_text("#pragma once\n", encoding="utf-8")
    connect(port, scope, current, source, bad, cards=[source, bad], status=422)
    result = connect(port, scope, current, source, helper, cards=[source, helper])
    assert result["saved"] and result["board"]["edges"] == [link("entry", "helper")], result
    content = (workspace / source["path"]).read_bytes()
    assert content.startswith(b'#include "include/helper.hpp"\n'), content
    again = connect(port, scope, result["board"], source, helper)
    assert again["saved"] and (workspace / source["path"]).read_bytes() == content, again
    nested = card("nested", "src/other.CPP")
    (workspace / "src").mkdir()
    (workspace / nested["path"]).write_text("int example() { return 1; }\r\n", encoding="utf-8")
    nested_result = connect(port, scope, again["board"], nested, helper, cards=[source, helper, nested])
    assert nested_result["saved"]
    assert (workspace / nested["path"]).read_bytes().startswith(b'#include "../include/helper.hpp"\n')
    return nested_result["board"]


def verify_unsafe_and_existing(port, scope, workspace, outside):
    directory = workspace / ".antimatter"
    directory.symlink_to(outside, target_is_directory=True)
    call(port, scope, "board", status=422)
    call(port, scope, "save-board", {"expectedRevision": EMPTY, "cards": [], "edges": []}, status=422)
    directory.unlink()
    directory.mkdir()
    (workspace / BOARD).symlink_to(outside / "outside.rs")
    call(port, scope, "board", status=422)
    call(port, scope, "save-board", {"expectedRevision": EMPTY, "cards": [], "edges": []}, status=422)
    (workspace / BOARD).unlink()
    (workspace / BOARD).write_text('{"version":9,"cards":[],"edges":[]}', encoding="utf-8")
    call(port, scope, "board", status=422)
    call(port, scope, "save-board", {"expectedRevision": EMPTY, "cards": [], "edges": []}, status=422)
    original = json.dumps({"version": 1, "cards": [card("legacy", "deleted/old.cpp", "v55 board λ")], "edges": []},
                          indent=2, ensure_ascii=False).encode() + b"\n"
    (workspace / BOARD).write_bytes(original)
    old = info(port, scope)
    assert old["revision"] == sha256(original).hexdigest()
    assert old["cards"][0]["label"] == "v55 board λ"
    assert (outside / "outside.rs").read_text(encoding="utf-8") == "outside"


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--package", type=Path, help="Test a relocated standalone ELF bundle")
    parser.add_argument("--toolchains", action="store_true", help="Test the connected Rust and C++ projects in Code")
    options = parser.parse_args()
    with tempfile.TemporaryDirectory(prefix="antimatter-project-board-") as scratch:
        root = Path(scratch)
        parent, outside, profile = root / "workspace Ω", root / "outside", root / "profile"
        parent.mkdir()
        outside.mkdir()
        (outside / "outside.rs").write_text("outside", encoding="utf-8")
        environment = {"ANTIMATTER_STATE_DIR": str(profile), "NIL_SDK_PATH": ""}
        if options.toolchains:
            rustup = shutil.which("rustup")
            cargo = subprocess.check_output([rustup, "which", "cargo"], text=True).strip() if rustup else shutil.which("cargo")
            if not cargo or not shutil.which("cmake") or not shutil.which("ctest"):
                parser.error("--toolchains requires Cargo, CMake, and CTest")
            environment |= {
                "PATH": str(Path(cargo).parent) + os.pathsep + SYSTEM_PATH,
                "CARGO_HOME": str(root / "cargo-home"),
                "CARGO_NET_OFFLINE": "true",
            }

        def server():
            if options.package:
                return packaged_server(options.package.resolve(), outside, private_env(root / "runtime") | environment)
            return serve(profile, environment)

        with server() as port:
            assert bridge(port, "ny:status")["projectBoard"]
            scope = make_workspace(port, parent)
            board = verify_initial_conflicts(port, scope, parent)
            verify_invalid_boards(port, scope, parent, outside, board)
            for name, language in (("BoardRust", "rust"), ("BoardCpp", "cpp")):
                call(port, scope, "create", {"name": name, "directory": name, "language": language})

            rust, cpp = parent / "BoardRust", parent / "BoardCpp"
            rust_scope = make_workspace(port, rust)
            verify_rust(port, rust_scope, rust, outside)
            if options.toolchains:
                success(Build(port, rust_scope, "test").wait())
            cpp_scope = make_workspace(port, cpp)
            after = verify_cpp(port, cpp_scope, cpp)
            if options.toolchains:
                success(Build(port, cpp_scope, "test").wait())
            call(port, rust_scope, "board", status=422)

        with server() as port:
            reopened = bridge(port, "env:open", None, cpp_scope[1])
            assert info(port, (str(cpp), cpp_scope[1], reopened["identity"])) == after
            unsafe = parent / "unsafe"
            unsafe.mkdir()
            verify_unsafe_and_existing(port, make_workspace(port, unsafe), unsafe, outside)
            fresh = parent / "first save"
            fresh.mkdir()
            fresh_scope = make_workspace(port, fresh)
            blank = info(port, fresh_scope)
            assert not (fresh / ".antimatter").exists()
            created = saved(port, fresh_scope, blank, cards=[card("new", "src/later.rs")])
            expect_model(fresh / BOARD, created)
    print("Code Board verified v55 files, revision conflicts, Rust and C++ source links, and persistence after restart.")


if __name__ == "__main__":
    main()
