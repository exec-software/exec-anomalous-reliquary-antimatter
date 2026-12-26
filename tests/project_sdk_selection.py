"""Exercise Code's native SDK chooser and real Matrix/Ny tools in a disposable profile."""

import argparse
from contextlib import contextmanager
import json
from pathlib import Path
import shutil
from tempfile import TemporaryDirectory

from desktop_window_actions import reject
from elf_package import bridge, packaged_server, private_env
from image_preview import choose
from movie_media import private_dir, put_private
from movie_workbench import OWNER
from project_language import poll_language, start_language
from project_run import GREETING, prepare_project, start
from project_workflow import run_project
from workspace_bridge import create_threads


def install_sdk(root, binaries, stdlib, layout="bin"):
    bin_dir = root / layout
    bin_dir.mkdir(parents=True)
    for executable in ("nilcompiler", "nilbuild", "nilinterpreter", "nillsp", "nildebugger"):
        shutil.copy2(binaries / executable, bin_dir)
    shutil.copytree(stdlib, root / "nilstd/src")
    return bin_dir


def verify(bundle, binaries, stdlib, root):
    exchange = private_dir(root / "exchange")
    profile = private_dir(root / "profile")
    put_private(exchange / "window-authority", OWNER.encode())
    env = private_env(root / "runtime") | {
        "ANTIMATTER_STATE_DIR": str(profile),
        "ANTIMATTER_FOLDER_EXCHANGE": str(exchange),
        "ANTIMATTER_NIL_INTERPRETER": str(bundle / "bin/nilinterpreter"),
        "ANTIMATTER_NIL_BUILDER": str(bundle / "bin/nilbuild"),
    }
    first = root / "NIL SDK 🧪"
    first_bin = install_sdk(first, binaries, stdlib)
    other = root / "NIL SDK repository"
    other_bin = install_sdk(other, binaries, stdlib, "build/cmake/bin")
    folder = private_dir(root / "confirmed workspace")
    project, source = prepare_project(folder)
    settings = profile / "ny-tools.json"
    thread = "sdk-chooser-fixture"

    @contextmanager
    def application(*, sdk_env=None):
        selected_env = env | ({"NIL_SDK_PATH": str(sdk_env)} if sdk_env else {})
        with packaged_server(bundle, root, selected_env, use_fixture_exchange=True) as port:
            yield port

    def pick(port, selection, status=200, *, identity=None):
        receipt = bridge(port, "ny:chooseSdk", OWNER)
        assert bridge(port, "ny:pollSdk", OWNER, receipt) == {"done": False, "root": None}
        reject(port, "ny:pollSdk", 403, "0" * 48, receipt)
        info = selection.stat() if selection else None
        put_private(exchange / "folder-reply", json.dumps({
            "kind": "verified-directory", "id": receipt, "path": str(selection) if selection else None,
            "identity": identity or (f"{info.st_dev}:{info.st_ino}" if info else ""),
        }).encode())
        result = bridge(port, "ny:pollSdk", OWNER, receipt, status=status)
        reject(port, "ny:pollSdk", 422, OWNER, receipt)
        return result["root"] if result else None

    def open_workspace(port, select=False):
        if select:
            create_threads(port, thread)
            choose(port, exchange, thread, folder)
        opened = bridge(port, "env:open", None, thread)
        return str(folder), thread, opened["identity"]

    with application() as port:
        state = bridge(port, "ny:status")
        assert state["canSelectSdk"] and not state["compiler"] and not settings.exists(), state
        assert "Choose a NIL Framework SDK" in state["message"], state
        reject(port, "ny:chooseSdk", 403)
        reject(port, "ny:chooseSdk", 403, str(first))
        reject(port, "ny:chooseSdk", 400, OWNER, str(first))
        assert pick(port, None) is None and not settings.exists()
        assert pick(port, first, 422, identity="10:20") is None and not settings.exists()

        debugger = first_bin / "nildebugger"
        debugger.chmod(0o644)
        assert pick(port, first, 422) is None
        debugger.unlink()
        debugger.symlink_to(binaries / "nildebugger")
        assert pick(port, first, 422) is None and not settings.exists()
        debugger.unlink()
        shutil.copy2(binaries / "nildebugger", debugger)

        selected = pick(port, first)
        assert selected["configuredPath"] == str(first) and selected["sdkPath"] == str(first_bin)
        assert all(selected[key] for key in ("compiler", "lsp", "debugger", "builder", "canRun", "standaloneRun"))
        recorded = json.loads(settings.read_text())
        assert set(recorded) == {"version", "sdkPath", "rootIdentity"} and recorded["sdkPath"] == str(first)
        assert settings.stat().st_mode & 0o777 == 0o600
        scope = open_workspace(port, select=True)
        checked = run_project(port, scope, "check", str(source))
        assert checked["success"] and not checked["diagnostics"], checked
        built = run_project(port, scope, "build", str(source), "vm")
        assert built["success"] and Path(built["artifact"]).is_file(), built
        run = start(port, scope, source)
        run.wait_for_program()
        assert run.state["spec"]["command"] == str(first_bin / "nilbuild")
        assert str(first_bin / "nilinterpreter") in run.state["spec"]["args"]
        reject(port, "ny:chooseSdk", 409, OWNER)
        (project / "continue-run").touch()
        assert run.wait_for_exit()["code"] == 7 and GREETING in run.stdout
        (folder / "continue-run").touch()
        artifact = start(port, scope, Path(built["artifact"]))
        assert str(first_bin / "nilinterpreter") in artifact.state["spec"]["args"]
        assert artifact.wait_for_exit()["code"] == 7

        request = start_language(port, scope, "symbols", {
            "path": str(source), "text": source.read_text(), "line": 0, "character": 0,
        })
        symbols = poll_language(port, "symbols", request)
        assert "main" in json.dumps(symbols), symbols

        selected = pick(port, other)
        assert selected["configuredPath"] == str(other) and selected["sdkPath"] == str(other_bin)
        assert bridge(port, "ny:restart")["configuredPath"] == str(other)
        run = start(port, scope, source)
        assert str(other_bin / "nilinterpreter") in run.state["spec"]["args"]
        assert run.wait_for_exit()["code"] == 7
        assert "Final stdout" in run.stdout

    with application(sdk_env=first) as port:
        assert bridge(port, "ny:status")["sdkPath"] == str(other_bin)
        scope = open_workspace(port)
        assert run_project(port, scope, "check", str(source))["success"]
        other.rename(root / "old SDK repository")
        install_sdk(other, binaries, stdlib, "build/cmake/bin")
        stale = bridge(port, "ny:status")
        assert not stale["compiler"] and "folder changed" in stale["message"]
        reject(port, "nil-project:start", 422, "check", str(source), *scope, "")
        reject(port, "nil-language:start", 422, "hover", *scope,
               {"path": str(source), "text": source.read_text(), "line": 0, "character": 0})
        restored = pick(port, other)
        assert restored["sdkPath"] == str(other_bin) and restored["compiler"]

    put_private(settings, json.dumps({"version": 1, "sdkPath": str(first)}).encode())
    with application() as port:
        state = bridge(port, "ny:status")
        assert not state["compiler"] and "again" in state["message"]
        assert pick(port, first)["sdkPath"] == str(first_bin)


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--package", type=Path, required=True)
    parser.add_argument("--sdk", type=Path, required=True, help="Folder with genuine NIL SDK binaries or a bin subfolder.")
    parser.add_argument("--stdlib", type=Path, required=True)
    options = parser.parse_args()
    binaries = options.sdk.resolve(strict=True)
    if (binaries / "bin").is_dir():
        binaries = binaries / "bin"
    with TemporaryDirectory(prefix="antimatter-sdk-picker-") as directory:
        verify(options.package.resolve(strict=True), binaries, options.stdlib.resolve(strict=True), Path(directory))
    print("Native SDK chooser passed verified selection, persistence, live SDK switching, Code tools, and replaced-root rejection.")
