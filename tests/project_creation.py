#!/usr/bin/env python3
"""Qualify New Project through the ELF app's Code folder picker."""

import argparse
import json
from pathlib import Path
from shlex import quote
import tempfile

from elf_package import packaged_server, private_env
from project_run import install_sleeping_tool, start, verify_gone, wait_for_pid
from project_workflow import finish, prepare_sdk, run_project
from smoke import bridge, request, serve
from workspace_bridge import create_threads, pick


STARTERS = (
    ("Matrix  project", "matrix", "src/main.matrix", "Hello from Matrix"),
    ("Ny project", "ny", "src/main.ny", "Hello from Ny"),
    ("Mixed project", "mixed", "src/main.matrix", "Hello from Ny and Matrix"),
)


def picker(port, mode="path"):
    ticket = bridge(port, "workspace:begin-pick", None, "project")
    assert ticket["mode"] == mode, ticket
    return ticket["id"]


def choose_parent(port, parent):
    ticket = picker(port)
    assert bridge(port, "workspace:finish-pick", ticket, str(parent)) == str(parent)
    return ticket


def begin_create(port, ticket, name, language):
    operation = bridge(port, "nil-project:create", ticket, name, language)
    assert operation["done"] is False and operation["receipt"], operation
    return operation


def refuse_create(port, ticket, name, language):
    headers = {"Origin": f"http://127.0.0.1:{port}", "Content-Type": "application/json"}
    body = json.dumps({"channel": "nil-project:create", "args": [ticket, name, language]})
    status, raw = request(port, "POST", "/api/bridge", headers, body)
    response = json.loads(raw)
    if status == 422:
        assert response["ok"] is False and response["error"], response
        return response["error"]
    assert status == 200 and response["ok"] and response["result"]["done"] is False, (status, response)
    return finish(port, response["result"], status=422)


def verify_created_project(port, parent, thread, created, name, language, entry, greeting):
    root = parent / name
    manifest = root / "nil.project.json"
    artifact_name = "-".join(name.split())
    assert created["root"] == str(root) and created["entry"] == entry, created
    assert {path.name for path in root.iterdir()} == {
        "nil.project.json", "src", "tests", ".gitignore", "README.md",
    }
    assert (root / entry).is_file()
    assert (root / "src/greeting.ny").is_file() is (language == "mixed")
    assert (root / "tests/nil.project.json").is_file()
    assert (root / "tests/smoke.ny").is_file()

    opened = bridge(port, "env:open", str(root), thread)
    assert opened["root"] == str(root)
    scope = (str(root), thread or "", opened["identity"])
    described = run_project(port, scope, "describe", entry)
    assert described["projectFile"] == str(manifest)
    assert described["name"] == artifact_name and described["entry"] == str(root / entry)
    assert described["language"] == ("ny" if language == "ny" else "matrix")
    assert described["includePaths"] == [str(root), str(root / "src")], described
    assert described["analysis"] == {"disabledRules": [], "warningsAsErrors": False}
    checked = run_project(port, scope, "check", entry)
    assert checked["success"] and checked["artifact"] is None, checked
    assert not (root / "build").exists()
    built = run_project(port, scope, "build", entry, "vm")
    assert built["success"] and built["artifact"] == str(root / "build" / f"{artifact_name}.nil")
    assert Path(built["artifact"]).is_file()
    run = start(port, scope, manifest)
    assert run.wait_for_exit()["code"] == 0, (run.stdout, run.stderr)
    assert run.stdout.strip() == greeting, (run.stdout, run.stderr)

    if language == "mixed":
        smoke_test = root / "tests/smoke.ny"
        smoke = start(port, scope, smoke_test)
        assert smoke.wait_for_exit()["code"] == 0, (smoke.stdout, smoke.stderr)
        assert smoke.stdout.strip() == "Smoke test passed", (smoke.stdout, smoke.stderr)
        assert (root / "build/tests" / f"{artifact_name}-smoke.nil").is_file()


def verify_browser(port, root):
    parent = root / "project parent 🧪"
    parent.mkdir()
    existing = root / "existing Code workspace"
    existing.mkdir()
    create_threads(port, "first", "second")
    assert pick(port, str(existing), "first") == str(existing)
    assert bridge(port, "ny:status")["canCreate"] is True

    ticket = picker(port)
    bridge(port, "nil-project:create", ticket, "Before choice", "matrix", status=422)
    assert bridge(port, "workspace:finish-pick", ticket, None) is None
    bridge(port, "nil-project:create", ticket, "After cancel", "matrix", status=422)
    bridge(port, "nil-project:create", "forged permit", "Forged", "matrix", status=422)

    other = bridge(port, "workspace:begin-pick", None)["id"]
    assert bridge(port, "workspace:finish-pick", other, str(parent)) == str(parent)
    bridge(port, "nil-project:create", other, "Wrong purpose", "matrix", status=422)
    superseded = choose_parent(port, parent)
    ticket = picker(port)
    bridge(port, "nil-project:create", superseded, "Superseded choice", "matrix", status=422)
    assert bridge(port, "workspace:finish-pick", ticket, None) is None
    assert list(parent.iterdir()) == []

    for starter in STARTERS:
        name, language, _, _ = starter
        old_workspace = bridge(port, "mcp:workspaceState", "first")
        ticket = choose_parent(port, parent)
        bridge(port, "workspace:finish-pick", ticket, str(existing), status=422)
        bridge(port, "env:open", str(parent), status=422)
        assert not (parent / name).exists()
        created = finish(port, begin_create(port, ticket, name, language))
        assert bridge(port, "mcp:workspaceState", "first") == old_workspace
        bridge(port, "nil-project:create", ticket, "Replay", "matrix", status=422)
        bridge(port, "env:open", str(parent), status=422)
        thread = None if language == "ny" else "first"
        if thread:
            assert bridge(port, "workspace:set-directory", thread, created["root"]) == created["root"]
        verify_created_project(port, parent, thread, created, *starter)
        assert not bridge(port, "mcp:workspaceState", "second")["available"]

    assert {path.name for path in parent.iterdir()} == {starter[0] for starter in STARTERS}
    occupied = parent / "Occupied"
    occupied.mkdir()
    sentinel = occupied / "Keep my work.txt"
    sentinel.write_text("preserve this", encoding="utf-8")
    other_file = parent / "Already a file"
    other_file.write_text("preserve this too", encoding="utf-8")
    outside = root / "outside"
    outside.mkdir()
    link = parent / "Link"
    link.symlink_to(outside, target_is_directory=True)
    dangling = parent / "Dangling"
    dangling.symlink_to(root / "missing", target_is_directory=True)
    before = set(parent.iterdir())
    for name in ("Occupied", "Already a file", "Link", "Dangling"):
        ticket = choose_parent(port, parent)
        assert refuse_create(port, ticket, name, "ny")
        bridge(port, "nil-project:create", ticket, "Retry without picking", "matrix", status=422)
    assert set(parent.iterdir()) == before
    assert list(occupied.iterdir()) == [sentinel] and sentinel.read_text(encoding="utf-8") == "preserve this"
    assert other_file.read_text(encoding="utf-8") == "preserve this too"
    assert list(outside.iterdir()) == [] and not (root / "missing").exists()

    for name, language in (("../escape", "matrix"), ("Sub/folder", "ny"), ("x" * 81, "ny"),
                           ("Unsupported", "rust")):
        assert refuse_create(port, choose_parent(port, parent), name, language)
    assert set(parent.iterdir()) == before and not (root / "escape").exists()

    stale = root / "stale parent"
    stale.mkdir()
    ticket = choose_parent(port, stale)
    original = root / "moved parent"
    stale.rename(original)
    stale.mkdir()
    assert refuse_create(port, ticket, "Wrong inode", "mixed")
    assert list(original.iterdir()) == list(stale.iterdir()) == []


def verify_native(port, root, exchange):
    parent = root / "native chooser project parent"
    parent.mkdir()
    ticket = picker(port, "native")
    assert json.loads((exchange / "folder-request").read_text(encoding="utf-8")) == {
        "id": ticket, "title": "Choose parent folder for the new NIL Framework project",
    }
    bridge(port, "workspace:finish-pick", ticket, str(parent), status=422)
    assert bridge(port, "workspace:poll-pick", ticket) == {"done": False, "path": None}
    reply = exchange / "folder-reply"
    reply.write_text(json.dumps({"id": "wrong receipt", "path": str(parent), "error": ""}), encoding="utf-8")
    reply.chmod(0o600)
    assert bridge(port, "workspace:poll-pick", ticket) == {"done": False, "path": None}
    reply.write_text(json.dumps({"id": ticket, "path": str(parent), "error": ""}), encoding="utf-8")
    assert bridge(port, "workspace:poll-pick", ticket) == {"done": True, "path": str(parent)}
    bridge(port, "workspace:poll-pick", ticket, status=422)
    created = finish(port, begin_create(port, ticket, "Native choice", "ny"))
    assert created == {"root": str(parent / "Native choice"), "entry": "src/main.ny"}, created
    assert (parent / "Native choice/src/main.ny").is_file()
    bridge(port, "env:open", str(parent), status=422)


def untrusted_description_tool(tool, actual, expected_identity):
    tool.write_text(
        "#!/bin/sh\nprintf '%s\\n' " + quote(json.dumps({
            "schema": "nil.project.created.v1", "root": str(actual),
            "identity": expected_identity, "entry": "src/main.ny",
        })) + "\n",
        encoding="utf-8",
    )
    tool.chmod(0o755)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--package", type=Path, help="Test an extracted ELF bundle")
    options = parser.parse_args()

    with tempfile.TemporaryDirectory(prefix="antimatter-project-creation-") as scratch:
        root = Path(scratch)
        sdk = root / "trusted SDK"
        prepare_sdk(sdk)
        cwd = root / "unrelated cwd"
        cwd.mkdir()
        env = private_env(root / "runtime environment")

        def server(profile, selected_sdk="", **extra):
            overrides = {"NIL_SDK_PATH": str(selected_sdk), **extra}
            if not options.package:
                return serve(profile, overrides)
            return packaged_server(options.package.resolve(), cwd, env | overrides | {
                "ANTIMATTER_STATE_DIR": str(profile),
            })

        with server(root / "browser profile", sdk) as port:
            verify_browser(port, root)

        if not options.package:
            exchange = root / "folder exchange"
            exchange.mkdir(mode=0o700)
            with server(root / "desktop profile", sdk, ANTIMATTER_FOLDER_EXCHANGE=str(exchange)) as port:
                verify_native(port, root, exchange)

        parent = root / "tool availability parent"
        parent.mkdir()
        with server(root / "no SDK profile") as port:
            status = bridge(port, "ny:status")
            assert status["canCreate"] and not status["available"] and not status["canRun"], status
            created = finish(port, begin_create(port, choose_parent(port, parent), "Without an SDK", "matrix"))
            assert Path(created["root"], created["entry"]).is_file(), created
            opened = bridge(port, "env:open", created["root"], None)
            assert opened["root"] == created["root"]
            bridge(port, "nil-project:start", "build", created["entry"], opened["root"], "",
                   opened["identity"], "vm", status=422)

        (sdk / "nilinterpreter").unlink()
        with server(root / "check-build profile", sdk) as port:
            status = bridge(port, "ny:status")
            assert status["canCreate"] and not status["canRun"], status
            created = finish(port, begin_create(port, choose_parent(port, parent), "No interpreter", "matrix"))
            assert Path(created["root"], created["entry"]).is_file(), created

        legacy_builder = root / "old nilbuild"
        legacy_builder.write_text("#!/bin/sh\nprintf '%s\\n' 'Unsupported project initializer' >&2\nexit 2\n", encoding="utf-8")
        legacy_builder.chmod(0o755)
        legacy_sdk = root / "old SDK"
        prepare_sdk(legacy_sdk, builder=legacy_builder)
        with server(root / "old SDK profile", legacy_sdk) as port:
            status = bridge(port, "ny:status")
            assert status["available"] and status["canCreate"], status
            created = finish(port, begin_create(port, choose_parent(port, parent), "With an older SDK", "ny"))
            assert Path(created["root"], created["entry"]).is_file(), created

        unexpected_root = root / "project parent 🧪" / "Ny project"
        foreign_stat = unexpected_root.stat()
        false_initializer = root / "unexpected project report initializer"
        untrusted_description_tool(false_initializer, unexpected_root, f"{foreign_stat.st_dev}:{foreign_stat.st_ino}")
        with server(root / "unexpected report profile", sdk, ANTIMATTER_PROJECT_INITIALIZER=str(false_initializer)) as port:
            ticket = choose_parent(port, parent)
            assert refuse_create(port, ticket, unexpected_root.name, "ny")
            bridge(port, "env:open", str(unexpected_root), status=422)
            assert not (parent / unexpected_root.name).exists()

        pid_file = root / "initializer pid"
        slow_tool = root / "slow nilbuild"
        install_sleeping_tool(slow_tool, pid_file)
        with server(root / "cancellation profile", sdk, ANTIMATTER_PROJECT_INITIALIZER=str(slow_tool)) as port:
            pending = begin_create(port, choose_parent(port, parent), "Cancelled", "ny")
            pid = wait_for_pid(pid_file)
            assert bridge(port, "setup:get")["showOnStartup"] is True
            bridge(port, "nil-project:cancel", pending["receipt"])
            assert "cancel" in finish(port, pending, status=422).lower()
            verify_gone(pid, "Cancelled initializer")
            pid_file.unlink()
            begin_create(port, choose_parent(port, parent), "Interrupted", "ny")
            pid = wait_for_pid(pid_file)
        verify_gone(pid, "Initializer after Antimatter shutdown")
        assert {path.name for path in parent.iterdir()} == {"No interpreter", "Without an SDK", "With an older SDK"}

    print("New Project passed for Matrix, Ny, and Mixed, including picker scope, collisions, cancellation, and VM execution.")


if __name__ == "__main__":
    main()
