#!/usr/bin/env python3
"""Exercise the Matrix and Ny language bridges with the pinned NIL SDK."""

import argparse
import json
from pathlib import Path
from shlex import quote
import shutil
import tempfile
import time
from urllib.parse import unquote, urlsplit

from elf_package import packaged_server, private_env
from project_run import process_running, verify_gone, wait_for_pid
from project_workflow import make_workspace, manifest, prepare_sdk, sdk_tool
from smoke import bridge, request, serve


MATRIX_ENTRY = """book language_demo

read everything from helper

main returns override integer begin paragraph
    value matrix-count as number is (greeting-count with 40) becomes number
    say "é🧪" plus (matrix-count becomes text)
    give 0
end paragraph
"""

NY_MODULE = """module helper

pub fn greeting_count(seed: i32) -> i32
    let ny_answer: i32 = seed + 2
    println("é🧪"); println(ny_answer)
    return ny_answer
end fn
"""

PROJECT_PATH = Path("mixed # project")
MATRIX_PATH = (PROJECT_PATH / "src/main.matrix").as_posix()
NY_PATH = (PROJECT_PATH / "src/helper.ny").as_posix()


def prepare_language_project(workspace):
    project = workspace / PROJECT_PATH
    (project / "src").mkdir(parents=True)
    (workspace / MATRIX_PATH).write_text(MATRIX_ENTRY, encoding="utf-8")
    (workspace / NY_PATH).write_text(NY_MODULE, encoding="utf-8")
    manifest(project / "nil.project.json", "src/main.matrix", "language-demo", includePaths=["src"])
    return project


def prepare_language_sdk(destination, language_server=None):
    prepare_sdk(destination)
    if language_server is not None:
        shutil.copy2(language_server, destination / "nillsp")


def position(text, offset):
    before = text[:offset]
    column = len(before.rsplit("\n", 1)[-1].encode("utf-16-le")) // 2
    return {"line": before.count("\n"), "character": column}


def token_range(text, start, token):
    return {"start": position(text, start), "end": position(text, start + len(token))}


def query_document(path, text, token=None, after=None):
    document = {"path": path, "text": text}
    if token is not None:
        start = text.index(token, text.index(after)) if after else text.index(token)
        document.update(position(text, start + 2))
    return document


def language_request(port, channel, *arguments):
    headers = {"Origin": f"http://127.0.0.1:{port}", "Content-Type": "application/json"}
    status, body = request(port, "POST", "/api/bridge", headers,
                           json.dumps({"channel": channel, "args": arguments}))
    return status, json.loads(body)


def poll_language(port, method, receipt, expected=200):
    deadline = time.monotonic() + 15
    while time.monotonic() < deadline:
        status, payload = language_request(port, "nil-language:poll", method, receipt)
        if status == 200 and not payload["result"]["done"]:
            time.sleep(0.025)
            continue
        assert status == expected, (method, status, payload)
        return payload["result"]["result"] if status == 200 else payload["error"]
    raise AssertionError(f"Code language request timed out: {method}")


def start_language(port, workspace, method, document, expected=200):
    status, payload = language_request(port, "nil-language:start", method, *workspace, document)
    assert status == expected, (method, status, payload)
    if status != 200:
        return payload["error"]
    receipt = payload["result"]
    assert isinstance(receipt, str) and receipt, payload
    return receipt


def language(port, workspace, method, document, expected=200):
    started = start_language(port, workspace, method, document, expected)
    return poll_language(port, method, started, expected) if expected == 200 else started


def flatten(symbols):
    return [name for symbol in symbols
            for name in [symbol["name"], *flatten(symbol.get("children", []))]]


def verify_definition(port, workspace, folder, document, path, text, name, declaration, method="definition"):
    definitions = language(port, workspace, method, document)
    assert len(definitions) == 1, definitions
    location = definitions[0]
    assert location["path"] == path, location
    uri = urlsplit(location["uri"])
    assert uri.scheme == "file" and not uri.query and not uri.fragment, location
    assert unquote(uri.path) == str(folder / path), location
    assert location["range"] == token_range(text, text.index(name, text.index(declaration)), name), location


def verify_document_tools(port, workspace, folder, path, text, name, focus, declaration, outline):
    document = query_document(path, text, name, focus)
    completed = language(port, workspace, "completion", document)
    occurrence = text.index(name, text.index(focus))
    local = language(port, workspace, "completion-local", document)
    for candidates in (completed, local):
        item = next((item for item in candidates if item["label"] == name), None)
        assert item is not None, candidates
        assert item["textEdit"] == {"newText": name, "range": token_range(text, occurrence, name)}, item
    hovered = language(port, workspace, "hover", document)
    assert name in hovered["contents"]["value"], hovered
    verify_definition(port, workspace, folder, document, path, text, name, declaration)
    verify_definition(port, workspace, folder, document, path, text, name, declaration, "definition-local")
    symbols = language(port, workspace, "symbols", query_document(path, text))
    assert outline <= set(flatten(symbols)), symbols


def verify_tools(port, workspace, folder):
    status = bridge(port, "ny:status")
    assert status["compiler"] and status["lsp"], status
    verify_document_tools(port, workspace, folder, MATRIX_PATH, MATRIX_ENTRY, "matrix-count",
                          'say "é', "value ", {"language_demo", "main", "matrix-count"})
    verify_document_tools(port, workspace, folder, NY_PATH, NY_MODULE, "ny_answer", 'println("é',
                          "let ", {"helper", "greeting_count", "seed", "ny_answer"})

    imported = query_document(MATRIX_PATH, MATRIX_ENTRY, "greeting-count")
    verify_definition(port, workspace, folder, imported, NY_PATH, NY_MODULE, "greeting_count", "pub fn ")
    changed_matrix = MATRIX_ENTRY.replace("greeting-count", "revised-count")
    changed_ny = NY_MODULE.replace("greeting_count", "revised_count")
    changed_import = query_document(MATRIX_PATH, changed_matrix, "revised-count") | {
        "documents": [{"path": NY_PATH, "text": changed_ny}],
    }
    verify_definition(port, workspace, folder, changed_import, NY_PATH, changed_ny, "revised_count", "pub fn ")

    incomplete = changed_matrix.replace("revised-count", "revised-co")
    lower = incomplete.index("revised-co")
    request_completion = query_document(MATRIX_PATH, incomplete) | {
        **position(incomplete, lower + len("revised-co")), "documents": changed_import["documents"],
    }
    completed = language(port, workspace, "completion", request_completion)
    candidate = next((item for item in completed if item["label"] == "revised_count"), None)
    assert candidate is not None, completed
    assert candidate["textEdit"] == {
        "newText": "revised_count", "range": token_range(incomplete, lower, "revised-co"),
    }, candidate
    assert all(item["label"] != "revised_count" for item in
               language(port, workspace, "completion-local", request_completion))

    changed = MATRIX_ENTRY.replace("matrix-count", "editor-only-count")
    verify_document_tools(port, workspace, folder, MATRIX_PATH, changed, "editor-only-count",
                          'say "é', "value ", {"language_demo", "main", "editor-only-count"})
    assert "matrix-count" not in flatten(language(port, workspace, "symbols", query_document(MATRIX_PATH, changed)))
    assert (folder / MATRIX_PATH).read_text(encoding="utf-8") == MATRIX_ENTRY

    # The compiler receives the editor buffer, and its byte ranges become UTF-16
    # coordinates without writing the unsaved source back to disk.
    invalid = MATRIX_ENTRY.replace("(matrix-count becomes text)", "missing-answer")
    diagnostics = language(port, workspace, "diagnostics", query_document(MATRIX_PATH, invalid))
    error = next(item for item in diagnostics if "missing_answer" in item["message"])
    assert error["path"] == MATRIX_PATH and error["severity"] == 1, error
    from_offset = invalid.index("    say")
    to_offset = invalid.index("\n", from_offset)
    assert error["range"] == {"start": position(invalid, from_offset),
                              "end": position(invalid, to_offset)}, error
    assert language(port, workspace, "diagnostics", query_document(MATRIX_PATH, MATRIX_ENTRY)) == []

    companion = NY_MODULE.replace("return ny_answer", "return missing_helper_value")
    overlay = {"path": NY_PATH, "text": companion}
    request_with_overlay = query_document(MATRIX_PATH, MATRIX_ENTRY) | {"documents": [overlay]}
    diagnostics = language(port, workspace, "diagnostics", request_with_overlay)
    assert any(item["path"] == NY_PATH and "missing_helper_value" in item["message"]
               for item in diagnostics), diagnostics
    assert (folder / NY_PATH).read_text(encoding="utf-8") == NY_MODULE
    assert language(port, workspace, "diagnostics", query_document(MATRIX_PATH, MATRIX_ENTRY)) == []
    assert not (folder / PROJECT_PATH / "build").exists()

    unclosed = NY_MODULE.removesuffix("end fn\n")
    local = language(port, workspace, "diagnostics-local", query_document(NY_PATH, unclosed))
    assert any(item["source"] == "nillsp" and "Unclosed block" in item["message"] for item in local), local
    assert language(port, workspace, "diagnostics-local", query_document(NY_PATH, NY_MODULE)) == []

    assert language(port, workspace, "symbols", query_document("../outside.ny", NY_MODULE), expected=422)
    assert language(port, workspace, "symbols", query_document(str(folder.parent / "outside.ny"), NY_MODULE), expected=422)
    assert language(port, workspace, "symbols", query_document("escaped.ny", NY_MODULE), expected=422)
    assert language(port, (*workspace[:2], "obsolete identity"), "hover",
                    query_document(MATRIX_PATH, MATRIX_ENTRY, "matrix-count"), expected=422)
    assert language(port, workspace, "diagnostics", request_with_overlay | {
        "documents": [{"path": "../outside.ny", "text": companion}],
    }, expected=422)
    assert language(port, workspace, "hover", {"path": NY_PATH, "text": 42}, expected=400)
    assert language(port, workspace, "hover", query_document(NY_PATH, NY_MODULE) | {"line": -1}, expected=400)
    bridge(port, "nil-language:poll", "hover", "invalid receipt", status=422)


def verify_restart(port, workspace, marker):
    document = query_document(NY_PATH, NY_MODULE)
    assert language(port, workspace, "symbols", document)
    first_pid = wait_for_pid(marker)
    marker.unlink()
    assert bridge(port, "ny:restart")["lsp"]
    deadline = time.monotonic() + 5
    while process_running(first_pid) and time.monotonic() < deadline:
        time.sleep(0.025)
    verify_gone(first_pid, "Restarted language server")
    assert language(port, workspace, "symbols", document)
    second_pid = wait_for_pid(marker)
    assert first_pid != second_pid
    return second_pid


def verify_scope_switch(port, workspace, next_folder):
    document = query_document(NY_PATH, NY_MODULE)
    outline = start_language(port, workspace, "symbols", document)
    diagnostics = start_language(port, workspace, "diagnostics", document)
    next_workspace = make_workspace(port, next_folder)
    assert next_workspace != workspace
    assert poll_language(port, "symbols", outline, expected=422)
    assert poll_language(port, "diagnostics", diagnostics, expected=422)
    assert language(port, next_workspace, "symbols", document)
    assert language(port, next_workspace, "diagnostics", document) == []


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--package", type=Path, help="Test a relocated Linux ELF bundle")
    arguments = parser.parse_args()
    executable = sdk_tool("nillsp", "NIL_LSP")

    with tempfile.TemporaryDirectory(prefix="antimatter-language-") as scratch:
        root = Path(scratch)
        sdk = root / "trusted SDK"
        folder = root / "confirmed workspace Ω"
        next_folder = root / "second workspace"
        prepare_language_sdk(sdk, executable)
        prepare_language_project(folder)
        prepare_language_project(next_folder)
        outside = root / "outside.ny"
        outside.write_text(NY_MODULE, encoding="utf-8")
        (folder / "escaped.ny").symlink_to(outside)
        cwd = root / "unrelated cwd"
        cwd.mkdir()
        environment = private_env(root / "runtime environment")

        def server(profile, installation):
            overrides = {"NIL_SDK_PATH": str(installation)}
            if arguments.package is None:
                return serve(profile, overrides)
            return packaged_server(arguments.package.resolve(), cwd, environment | overrides | {
                "ANTIMATTER_STATE_DIR": str(profile),
            })

        with server(root / "language profile", sdk) as port:
            scope = make_workspace(port, folder)
            verify_tools(port, scope, folder)
            verify_scope_switch(port, scope, next_folder)

        language_server = sdk / "nillsp"
        original = sdk / "real language server"
        language_server.rename(original)
        marker = root / "language server PID"
        language_server.write_text(
            f'#!/bin/sh\nprintf "%s\\n" "$$" > {quote(str(marker))}\nexec {quote(str(original))} "$@"\n',
            encoding="utf-8",
        )
        language_server.chmod(0o755)
        with server(root / "restart profile", sdk) as port:
            latest_pid = verify_restart(port, make_workspace(port, folder), marker)
        verify_gone(latest_pid, "Language server after Antimatter shutdown")

        language_server.unlink()
        with server(root / "compiler only profile", sdk) as port:
            status = bridge(port, "ny:status")
            assert status["compiler"] and not status["lsp"], status
            scope = make_workspace(port, folder)
            assert language(port, scope, "diagnostics", query_document(MATRIX_PATH, MATRIX_ENTRY)) == []
            assert language(port, scope, "symbols", query_document(MATRIX_PATH, MATRIX_ENTRY), expected=422)

    print("Matrix and Ny language tools verified UTF-16 ranges, unsaved analysis, workspace switches, and restart.")


if __name__ == "__main__":
    main()
