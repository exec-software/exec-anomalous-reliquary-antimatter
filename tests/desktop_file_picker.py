#!/usr/bin/env python3
"""Exercise the packaged GTK file picker and its scoped selection receipt."""

import argparse
import json
import os
import re
import shutil
import subprocess
import tempfile
from pathlib import Path

from desktop_about_window import windows_named, xprop
from desktop_window_actions import authority, reject, until
from elf_package import DEFAULT_PACKAGE, bridge, launch, packaged_server, private_env, request, require_port_closed, unused_port
from movie_media import private_dir, put_private
from movie_workbench import OWNER


def dialog_named(title):
    process = subprocess.run(["xdotool", "search", "--onlyvisible", "--name", f"^{re.escape(title)}$"],
                             capture_output=True, text=True, timeout=3)
    return process.stdout.splitlines()[-1] if process.returncode == 0 else None


def select_path(title, path, parent):
    dialog = until(lambda: dialog_named(title), f"The native {title!r} dialog did not open", timeout=20)
    assert parent in xprop("-id", hex(int(dialog)), "WM_TRANSIENT_FOR")
    subprocess.run(["xdotool", "windowactivate", "--sync", dialog], check=True, timeout=5)
    if path is None:
        subprocess.run(["xdotool", "key", "Escape"], check=True, timeout=5)
    else:
        # Paste the literal path in one operation. GTK can autocomplete each
        # separately simulated keystroke and append part of a filename twice.
        subprocess.run(["xsel", "--clipboard", "--input"], input=str(path), text=True, check=True, timeout=5)
        try:
            subprocess.run(["xdotool", "key", "--clearmodifiers", "--delay", "220",
                            "ctrl+l", "ctrl+a", "ctrl+v", "Return"], check=True, timeout=6)
        finally:
            subprocess.run(["xsel", "--clipboard", "--clear"], check=True, timeout=5)


def selection(port, channel, *args):
    def ready():
        answer = bridge(port, channel, *args)
        return answer if answer["done"] else None

    return until(ready, "The native selection did not complete", timeout=20)["path"]


def verify(bundle, root):
    port = unused_port()
    env = private_env(root / "native")
    env.update({key: os.environ[key] for key in ("DISPLAY", "XAUTHORITY", "DBUS_SESSION_BUS_ADDRESS") if key in os.environ})
    env.update({"ANTIMATTER_PORT": str(port), "GDK_BACKEND": "x11", "GTK_USE_PORTAL": "0",
                "GIO_USE_VFS": "local", "GSETTINGS_BACKEND": "memory"})
    folder = root / "fixtures"
    folder.mkdir()
    file = folder / "sample file.JSON"
    file.write_text('{"sample": true}', encoding="utf-8")
    workspace = root / "chosen workspace"
    workspace.mkdir()
    with launch([bundle / "antimatter"], root, env) as (app, log):
        token = until(lambda: authority(Path(env["TMPDIR"])), "native window authority", timeout=35)
        parent = until(lambda: windows_named("Antimatter"), "main Antimatter window")[0]
        original_workspace = bridge(port, "mcp:workspaceState")
        reject(port, "workspace:choose-file", 403, None)
        reject(port, "workspace:choose-file", 403, None, "a" * 48)
        reject(port, "workspace:choose-file", 422, {"title": "x" * 257}, token)
        reject(port, "workspace:choose-file", 422, {"filters": "json"}, token)

        options = {"title": "Choose config fixture", "filters": [
            {"name": "JSON", "extensions": ["json"]}, {"name": "All files", "extensions": ["*"]},
        ]}
        receipt = bridge(port, "workspace:choose-file", options, token)
        assert len(receipt) == 48
        reject(port, "workspace:poll-file", 403, receipt, "a" * 48)
        reject(port, "workspace:poll-file", 403, receipt)
        reject(port, "workspace:poll-pick", 422, receipt)
        reject(port, "workspace:begin-pick", 422)
        assert bridge(port, "workspace:poll-file", receipt, token) == {"done": False, "path": None}
        select_path(options["title"], file, parent)
        selected = selection(port, "workspace:poll-file", receipt, token)
        assert selected == str(file), selected
        assert bridge(port, "mcp:workspaceState") == original_workspace
        reject(port, "workspace:poll-file", 422, receipt, token)

        cancel = bridge(port, "workspace:choose-file", None, token)
        select_path("Choose a file", None, parent)
        assert selection(port, "workspace:poll-file", cancel, token) is None

        bad = bridge(port, "workspace:choose-file", {"filters": [{"name": "Bad", "extensions": ["../json"]}]}, token)
        def invalid_filter():
            status, body = request(port, "POST", "/api/bridge",
                                   headers={"Origin": f"http://127.0.0.1:{port}", "Content-Type": "application/json"},
                                   body=json.dumps({"channel": "workspace:poll-file", "args": [bad, token]}))
            return body if status == 422 else None

        assert b"Invalid file chooser" in until(invalid_filter, "The provider did not reject an invalid extension")

        folder_pick = bridge(port, "workspace:begin-pick")
        assert folder_pick["mode"] == "native"
        reject(port, "workspace:choose-file", 422, None, token)
        reject(port, "workspace:poll-file", 422, folder_pick["id"], token)
        select_path("Choose working directory", workspace, parent)
        assert selection(port, "workspace:poll-pick", folder_pick["id"]) == str(workspace)

        reject(port, "workspace:begin-pick", 403, None, "code")
        reject(port, "workspace:begin-pick", 403, None, "code", "a" * 48)
        reject(port, "workspace:begin-pick", 422, "foreign-conversation", "code", token)
        code = bridge(port, "workspace:begin-pick", None, "code", token)
        assert code["mode"] == "native"
        receipt = code["id"]
        reject(port, "workspace:poll-file", 422, receipt, token)
        reject(port, "workspace:poll-pick", 422, receipt)
        reject(port, "workspace:poll-pick", 422, receipt, "project", token)
        reject(port, "workspace:poll-pick", 403, receipt, "code", "a" * 48)
        reject(port, "workspace:poll-pick", 422, folder_pick["id"], "code", token)
        assert bridge(port, "workspace:poll-pick", receipt, "code", token) == {"done": False, "path": None}
        select_path("Choose working directory", workspace, parent)
        assert selection(port, "workspace:poll-pick", receipt, "code", token) == str(workspace)
        reject(port, "workspace:poll-pick", 422, receipt, "code", token)
        opened = bridge(port, "env:open", str(workspace))
        assert bridge(port, "mcp:workspaceState") == {
            "path": str(workspace), "identity": opened["identity"], "confirmed": True, "available": True,
        }

        assert bridge(port, "desktop:window-action", "close", token)["platform"] == "linux"
        result = app.wait(timeout=12)
        assert result == 0, (result, log.read().decode(errors="replace"))
    require_port_closed(port)


def verify_code_folder_witness(bundle, root):
    profile = private_dir(root / "profile")
    exchange = private_dir(root / "exchange")
    workspace = private_dir(root / "selected")
    window = exchange / "window-authority"
    put_private(window, OWNER.encode())
    env = private_env(root / "fixture") | {
        "ANTIMATTER_STATE_DIR": str(profile), "ANTIMATTER_FOLDER_EXCHANGE": str(exchange),
    }
    with packaged_server(bundle, root, env, use_fixture_exchange=True) as port:
        def pick():
            return bridge(port, "workspace:begin-pick", None, "code", OWNER)["id"]

        def reply(receipt, kind, identity):
            put_private(exchange / "folder-reply", json.dumps({
                "id": receipt, "kind": kind, "path": str(workspace), "identity": identity, "error": "",
            }).encode())

        stat = workspace.stat()
        identity = f"{stat.st_dev}:{stat.st_ino}"
        wrong_kind = pick()
        reply(wrong_kind, "file", identity)
        reject(port, "workspace:poll-pick", 422, wrong_kind, "code", OWNER)
        reject(port, "workspace:poll-pick", 422, wrong_kind, "code", OWNER)
        reject(port, "env:open", 422, str(workspace))

        replaced = pick()
        reply(replaced, "verified-directory", identity)
        workspace.rename(root / "former-selected")
        workspace.mkdir(mode=0o700)
        reject(port, "workspace:poll-pick", 422, replaced, "code", OWNER)
        reject(port, "env:open", 422, str(workspace))

        displaced = pick()
        stat = workspace.stat()
        reply(displaced, "verified-directory", f"{stat.st_dev}:{stat.st_ino}")
        other_owner = "f" * 48
        put_private(window, other_owner.encode())
        reject(port, "workspace:poll-pick", 403, displaced, "code", OWNER)
        reject(port, "workspace:poll-pick", 422, displaced, "code", other_owner)
        reject(port, "env:open", 422, str(workspace))
        assert not (profile / "default-workspace").exists()


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--package", type=Path, default=DEFAULT_PACKAGE)
    parser.add_argument("--window-manager", type=Path, required=True)
    args = parser.parse_args()
    if not os.environ.get("DISPLAY") or not os.environ.get("DBUS_SESSION_BUS_ADDRESS"):
        parser.error("Run on an isolated X11 display with a private D-Bus session.")
    if shutil.which("xsel") is None:
        parser.error("xsel is required to paste the literal fixture path on the private X11 display.")
    with tempfile.TemporaryDirectory(prefix="antimatter-native-file-") as directory:
        root = Path(directory)
        env = private_env(root / "manager")
        for key in ("DISPLAY", "XAUTHORITY", "DBUS_SESSION_BUS_ADDRESS", "LD_LIBRARY_PATH", "XDG_DATA_DIRS"):
            if key in os.environ:
                env[key] = os.environ[key]
        manager = subprocess.Popen([args.window_manager], env=env, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
        try:
            until(lambda: "window id" in xprop("-root", "_NET_SUPPORTING_WM_CHECK"), "X11 window manager")
            verify(args.package.resolve(), root)
            verify_code_folder_witness(args.package.resolve(), private_dir(root / "witness"))
        finally:
            manager.terminate()
            manager.wait(timeout=5)
    print("Native file and Code folder selection verified ownership, receipt purpose, and physical workspace identity.")


if __name__ == "__main__":
    main()
