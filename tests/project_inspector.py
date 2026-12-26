#!/usr/bin/env python3
"""Exercise Code's read-only NIL inspector with the pinned compiler."""

import argparse
from hashlib import sha256
import json
import os
from pathlib import Path
import shutil
import struct
import subprocess
import tempfile
import time

from elf_package import packaged_server, private_env
from project_workflow import make_workspace, sdk_tool
from smoke import ROOT, bridge, request, serve


TEXT_PATH = "readable Ω.nil"
BINARY_PATH = "compiled # é🧪.nil"
LIBRARY_PATH = "library Ω.nil"
LARGE_PATH = "large artifact.nil"
SOURCE_PATH = "source Ω.ny"
SIDE_EFFECT_PATH = "runtime side effect.nil"
MARKER = "must-not-execute"
GREETING = "hello, é🧪"
SOURCE = """module inspector_fixture

pub struct InspectionPoint
    count: i32
end struct

fn main() -> i32
    let point = InspectionPoint {{ count: 42 }}
    println("{greeting}")
    println(point.count)
{padding}    return 0
end fn
"""


def compile_fixture(workspace, path, source, *flags):
    compiler = sdk_tool("nilcompiler", "NIL_COMPILER")
    stdlib = os.environ.get("NIL_STD", ROOT / "build/deps/nil/nilstd/src")
    result = subprocess.run([compiler, "--quiet", "--no-bundle", "-I", str(stdlib), *flags,
                             "-o", workspace / path, workspace / source], cwd=workspace,
                            capture_output=True, text=True, timeout=30)
    assert result.returncode == 0, (result.stdout, result.stderr)


def prepare_inspection_workspace(workspace, *, multichunk=False):
    workspace.mkdir()
    padding = "".join(f'    println("chunk {index:04d} é🧪")\n' for index in range(360)) if multichunk else ""
    (workspace / SOURCE_PATH).write_text(SOURCE.format(
        greeting=GREETING, padding=padding,
    ), encoding="utf-8")
    compile_fixture(workspace, TEXT_PATH, SOURCE_PATH, "--debug-info")
    compile_fixture(workspace, BINARY_PATH, SOURCE_PATH, "--debug-info", "--emit-binary-nil")


def prepare_extended_fixtures(workspace):
    (workspace / "inspectlib.ny").write_text(
        "module inspectlib\n\npub fn library_value() -> i32\n    return 11\nend fn\n", encoding="utf-8",
    )
    compile_fixture(workspace, LIBRARY_PATH, "inspectlib.ny", "--emit-binary-nil", "--emit-library")
    with (workspace / LARGE_PATH).open("wb") as artifact:
        artifact.write((workspace / TEXT_PATH).read_bytes())
        for _ in range(4600):
            artifact.write(b"# " + b"padding " * 128 + b"\n")
    (workspace / SIDE_EFFECT_PATH).write_text(f"""module no_execution
const S1 = {json.dumps(str(workspace / MARKER), ensure_ascii=False)}
const S2 = "unexpected execution"
function main -> i32:
    PUSH_CONST_STR S1
    PUSH_CONST_STR S2
    INTEROP_CALL intrinsic file.write_text 2 nil::std::core::Result<bool,text>
    STORE_LOCAL discarded
    PUSH_CONST 0
    RET
end function
""", encoding="utf-8")


def inspect_request(port, channel, *arguments):
    headers = {"Origin": f"http://127.0.0.1:{port}", "Content-Type": "application/json"}
    status, body = request(port, "POST", "/api/bridge", headers,
                           json.dumps({"channel": channel, "args": arguments}))
    return status, json.loads(body)


def start_inspection(port, workspace, path, *, expected=200):
    status, payload = inspect_request(port, "nil-inspect:start", *workspace, path)
    assert status == expected, (path, status, payload)
    if status == 200:
        result = payload["result"]
        assert isinstance(result, str) and result, payload
        return result
    return payload["error"]


def poll_inspection(port, receipt, *, expected=200):
    deadline = time.monotonic() + 20
    offset = 0
    chunks = []
    while time.monotonic() < deadline:
        status, payload = inspect_request(port, "nil-inspect:poll", receipt, offset)
        if status != 200:
            assert status == expected, (status, payload)
            assert payload["error"], payload
            return payload["error"]
        result = payload["result"]
        if "chunk" not in result:
            assert not result["done"], result
            time.sleep(0.025)
            continue
        assert expected == 200, result
        text = result["chunk"]
        assert isinstance(text, str) and text, result
        assert 0 < len(text.encode("utf-8")) <= 65536
        assert result["next"] == offset + len(text.encode("utf-8")), (offset, result["next"])
        offset = result["next"]
        chunks.append(text)
        if result["done"]:
            return json.loads("".join(chunks)), len(chunks)
    raise AssertionError(f"NIL inspection timed out after {offset} bytes")


def inspect(port, scope, path):
    return poll_inspection(port, start_inspection(port, scope, path))


def verify_executable(workspace, result, path, *, binary):
    assert result["path"] == path, result["path"]
    assert result["format"] == ("binary" if binary else "text"), result["format"]
    assert result["version"] == (5 if binary else None), result["version"]
    assert result["moduleName"] == "root", result["moduleName"]
    assert not result["library"] and result["debugInfo"], result
    observed = (workspace / path).stat()
    assert result["byteLength"] == observed.st_size, result["byteLength"]
    assert abs(result["modified"] - observed.st_mtime_ns / 1_000_000) < 2
    kinds = {(item["kind"], item["name"].split("::")[-1]) for item in result["types"]}
    assert ("struct", "InspectionPoint") in kinds, kinds
    assert any(item["value"] == GREETING and item["encoding"] == "utf8" for item in result["constants"])
    main = next(fn for fn in result["functions"] if fn["name"] == "main")
    opcodes = [item["opcode"] for item in main["instructions"]]
    assert "RET" in opcodes and "CALL" in opcodes, opcodes[:40]
    assert [item["offset"] for item in main["instructions"]] == list(range(len(opcodes)))
    assert any(item.get("source", {}).get("workspacePath") == SOURCE_PATH
               and item["source"]["line"] >= 7 for item in main["instructions"])
    assert any(local["name"] == "point" for item in main["instructions"] for local in item.get("locals", []))


def verify_rejections(port, workspace, scope):
    start_inspection(port, scope, "../external.nil", expected=422)
    start_inspection(port, scope, str(workspace.parent / "external.nil"), expected=422)
    start_inspection(port, (*scope[:2], "obsolete identity"), BINARY_PATH, expected=422)
    for path in ("escaped.nil", "damaged.nil"):
        status, reply = inspect_request(port, "nil-inspect:start", *scope, path)
        if status == 200:
            assert poll_inspection(port, reply["result"], expected=422)
        else:
            assert status == 422 and reply["error"], reply
    assert inspect_request(port, "nil-inspect:poll", "missing receipt", 0)[0] == 422
    stale = start_inspection(port, scope, BINARY_PATH)
    assert inspect_request(port, "nil-inspect:poll", stale, -1)[0] in (400, 422)
    assert inspect_request(port, "nil-inspect:poll", stale, 1_048_577)[0] == 422


def verify(port, workspace, other):
    scope = make_workspace(port, workspace)
    status = bridge(port, "ny:status")
    assert not status["compiler"] and not status["lsp"], status
    for path in (TEXT_PATH, BINARY_PATH, LARGE_PATH):
        result, chunks = inspect(port, scope, path)
        verify_executable(workspace, result, path, binary=path == BINARY_PATH)
        assert chunks > 1, (path, chunks)
    assert (workspace / LARGE_PATH).stat().st_size > 4 * 1024 * 1024
    opened = bridge(port, "env:read", LARGE_PATH, *scope)
    assert opened["binary"] and opened["text"] == "" and "revision" not in opened, opened
    revision = {"root": scope[0], "revision": sha256((workspace / LARGE_PATH).read_bytes()).hexdigest()}
    status, rejected = inspect_request(port, "env:write", LARGE_PATH, *scope, "should not change\n", revision)
    assert status == 422 and "read-only" in rejected["error"], rejected

    library, _ = inspect(port, scope, LIBRARY_PATH)
    assert library["library"] and library["format"] == "binary" and library["moduleName"] == "inspectlib", library
    assert any(item["path"] == "inspectlib.ny" and item["byteLength"] > 0 for item in library["embeddedSources"]), library
    assert any(fn["name"].endswith("library_value") for fn in library["functions"]), library
    harmless, _ = inspect(port, scope, SIDE_EFFECT_PATH)
    assert harmless["moduleName"] == "no_execution" and harmless["functions"][0]["name"] == "main"
    assert not (workspace / MARKER).exists()
    verify_rejections(port, workspace, scope)

    old = start_inspection(port, scope, BINARY_PATH)
    new_scope = make_workspace(port, other)
    assert poll_inspection(port, old, expected=422)
    switched, _ = inspect(port, new_scope, BINARY_PATH)
    assert switched["moduleName"] == "root" and switched["path"] == BINARY_PATH
    assert all(not item.get("source", {}).get("workspacePath")
               for fn in switched["functions"] for item in fn["instructions"])


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--package", type=Path, help="Test a relocated Linux ELF bundle")
    arguments = parser.parse_args()

    with tempfile.TemporaryDirectory(prefix="antimatter-inspection-") as scratch:
        root = Path(scratch)
        workspace = root / "confirmed workspace # Ω"
        other = root / "second workspace"
        prepare_inspection_workspace(workspace, multichunk=True)
        prepare_extended_fixtures(workspace)
        other.mkdir()
        for path in (BINARY_PATH, SOURCE_PATH):
            shutil.copy2(workspace / path, other / path)
        shutil.copy2(workspace / BINARY_PATH, root / "external.nil")
        (workspace / "escaped.nil").symlink_to(root / "external.nil")
        damaged = bytearray((workspace / BINARY_PATH).read_bytes())
        struct.pack_into("<Q", damaged, 20, 4)
        (workspace / "damaged.nil").write_bytes(damaged)
        observed_paths = [workspace / path for path in
                          (TEXT_PATH, BINARY_PATH, LARGE_PATH, LIBRARY_PATH, SOURCE_PATH, SIDE_EFFECT_PATH)]
        before = {path: sha256(path.read_bytes()).digest() for path in observed_paths}
        env = {"NIL_SDK_PATH": ""}
        if arguments.package:
            profile = root / "profile"
            server = packaged_server(arguments.package.resolve(), root, private_env(root / "environment") | env | {
                "ANTIMATTER_STATE_DIR": str(profile),
            })
        else:
            server = serve(root / "profile", env)
        with server as port:
            verify(port, workspace, other)
        assert before == {path: sha256(path.read_bytes()).digest() for path in observed_paths}
        assert not (workspace / MARKER).exists()
        assert not (other / MARKER).exists()
    print("NIL inspection verified text, binary, libraries, chunked UTF-8, rooted source links, and workspace switches.")


if __name__ == "__main__":
    main()
