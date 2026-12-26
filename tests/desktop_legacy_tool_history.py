#!/usr/bin/env python3
"""Select a v55 profile in the real native folder dialog and restore its tool history."""

import argparse
import json
import os
from pathlib import Path
import subprocess
from tempfile import TemporaryDirectory
from urllib.parse import quote

from chat_imports import fixture
from desktop_about_window import xprop
from desktop_catalog_location import choose_folder, desktop
from desktop_file_picker import select_path
from desktop_window_actions import reject, until
from elf_package import bridge, packaged_server, private_env
from movie_media import private_dir, put_private


TITLE = "Choose an Antimatter v55 profile folder"
START = "chat-import:legacy-folder-start"
POLL = "chat-import:legacy-folder-poll"


def write_json(path, value):
    original = json.dumps(value, ensure_ascii=False).encode()
    put_private(path, original)
    return original


def verify(bundle, root, env):
    folder = private_dir(root / "Legacy v55 profile")
    activity = private_dir(folder / "tool-activity")
    identifier = "folder%/path! π"
    result = "Saved tool result 🧪\n" + "Exact private β data" * 30000
    records = [
        {"id": identifier, "title": "Exact native history", "messages": [
            {"role": "user", "content": "Use a saved fixture."},
            {"role": "assistant", "content": "First 🧪 second", "meta": {"tools": [
                {"toolName": "read_file", "activityId": "read", "status": "done", "contentOffset": 8,
                 "args": "FORBIDDEN-stale-inline", "approvalId": "FORBIDDEN-approval"},
                {"toolName": "write_file", "activityId": "pending", "status": "running", "args": "FORBIDDEN-running"},
            ]}},
        ]},
        {"id": "linked", "title": "Matched name on a symbolic link", "messages": [
            {"role": "assistant", "content": "Preserve the visible reply.", "meta": {"tools": [
                {"toolName": "read_file", "activityId": "read", "status": "denied", "args": "{}"},
            ]}},
        ]},
    ]
    snapshot = folder / "conversations.json"
    saved_activity = activity / (quote(identifier, safe="!'()*") + ".json")
    credentials = folder / "sources.json"
    outside = root / "outside.json"
    originals = {
        snapshot: write_json(snapshot, {"version": 2, "threads": records}),
        saved_activity: write_json(saved_activity, {"version": 1, "entries": {
            "read": {"args": '{"path":"notes-π.txt"}', "result": result},
            "pending": {"result": "FORBIDDEN-pending"}, "orphan": {"result": "FORBIDDEN-unmatched"},
        }}),
        credentials: write_json(credentials, {"token": "FORBIDDEN-credential"}),
        outside: write_json(outside, {"version": 1, "entries": {"read": {"result": "FORBIDDEN-outside-root"}}}),
    }
    linked = activity / "linked.json"
    linked.symlink_to(outside)

    with packaged_server(bundle, root, env) as port:
        bridge(port, "setup:complete")

    with desktop(bundle, root, env) as (port, owner, window):
        before = bridge(port, "mcp:workspaceState")
        reject(port, START, 403, "a" * 48)

        def completed(receipt):
            answer = bridge(port, POLL, receipt, owner)
            return answer if answer["done"] else None

        cancelled = bridge(port, START, owner)
        select_path(TITLE, None, window)
        assert until(lambda: completed(cancelled), "native folder selection cancelled")["preview"] is None
        reject(port, POLL, 422, cancelled, owner)

        receipt = bridge(port, START, owner)
        assert len(receipt) == 48
        reject(port, POLL, 403, receipt, "a" * 48)
        reject(port, "workspace:begin-pick", 422)
        reject(port, "workspace:poll-pick", 422, receipt)
        assert bridge(port, POLL, receipt, owner) == {"done": False}
        choose_folder(folder, window, title=TITLE)
        preview = until(lambda: completed(receipt), "native profile reviewed", timeout=22)["preview"]
        assert preview["fileCount"] == 1 and len(preview["candidates"]) == 2, preview
        assert all(row["toolCount"] == 1 for row in preview["candidates"])
        assert "tool history could not be read" in " ".join(preview["warnings"])
        assert "FORBIDDEN" not in json.dumps(preview)
        reject(port, POLL, 422, receipt, owner)
        result_receipt = bridge(port, "chat-import:commit", {"batchId": preview["batchId"],
            "ids": [row["id"] for row in preview["candidates"]], "projectId": "inbox"})
        assert len(result_receipt["importedThreadIds"]) == 2 and bridge(port, "mcp:workspaceState") == before

    with packaged_server(bundle, root, env) as port:
        state = bridge(port, "conversations:load")
        imported = {row["importedFrom"]["externalId"]: row for row in state["threads"] if row.get("importedFrom")}
        read, = imported[identifier]["messages"][1]["meta"]["tools"]
        denied, = imported["linked"]["messages"][0]["meta"]["tools"]
        assert (read["args"], read["result"], read["contentOffset"], read["status"]) == (
            '{"path":"notes-π.txt"}', result, 8, "done")
        assert (denied["args"], denied["result"], denied["status"]) == ("{}", "", "denied")
        assert all(not tool["awaitingApproval"] and "approvalId" not in tool for tool in (read, denied))
        assert "FORBIDDEN" not in json.dumps(imported)
    assert all(path.read_bytes() == content for path, content in originals.items())
    assert linked.is_symlink() and linked.readlink() == outside


def verify_export_folders(bundle, root, env):
    formats = fixture()
    long_result = "Saved native folder output π 🧪.\n" + "Retained β data " * 80000
    cases = {
        "claude": ("code", "Choose a Claude Code session folder", "claude-code", "Current Code branch"),
        "codex": ("codex", "Choose a Codex session folder", "codex-rollout", "Codex reply"),
        "opencode": ("opencode", "Choose an OpenCode export folder", "opencode-export", "OpenCode response"),
    }
    selector, poll = "chat-import:folder-start", "chat-import:folder-poll"
    with packaged_server(bundle, root, env) as port:
        bridge(port, "setup:complete")

    with desktop(bundle, root, env) as (port, owner, window):
        before = bridge(port, "mcp:workspaceState")
        reject(port, selector, 403, "codex", "a" * 48)
        reject(port, selector, 422, "wrong source", owner)
        saved = {}
        for source, (key, title, expected_format, content) in cases.items():
            selected = private_dir(root / source)
            nested = private_dir(selected / "nested sessions")
            filename, contents = formats[key]
            if source == "codex":
                records = [json.loads(line) for line in contents.splitlines()]
                output, = (row for row in records if row["payload"].get("type") == "function_call_output")
                output["payload"]["output"] = long_result
                contents = "\n".join(json.dumps(row, ensure_ascii=False) for row in records)
            extension = Path(filename).suffix
            valid = nested / filename
            put_private(valid, contents.encode())
            put_private(nested / ("unreadable" + extension), b"\xff invalid UTF-8")
            outside = root / (f"outside-{source}" + extension)
            put_private(outside, b"FORBIDDEN-outside-selection")
            (nested / ("outside" + extension)).symlink_to(outside)
            put_private(nested / "unrelated.txt", b"FORBIDDEN-different-extension")
            receipt = bridge(port, selector, source, owner)
            reject(port, poll, 403, receipt, "a" * 48)
            reject(port, "workspace:poll-pick", 422, receipt)
            choose_folder(selected, window, title=title)

            def ready():
                answer = bridge(port, poll, receipt, owner)
                return answer if answer["done"] else None

            preview = until(ready, f"native {source} folder reviewed", timeout=22)["preview"]
            assert preview["fileCount"] == 2, preview
            assert "unreadable" in " ".join(preview["warnings"]).lower() and "outside" not in json.dumps(preview)
            entry, = preview["candidates"]
            assert (entry["source"], entry["format"]) == (source, expected_format)
            reject(port, poll, 422, receipt, owner)
            receipt = bridge(port, "chat-import:commit", {"batchId": preview["batchId"],
                "ids": [entry["id"]], "projectId": "inbox"})
            saved[source], = receipt["importedThreadIds"]
            assert valid.read_bytes() == contents.encode()
        assert bridge(port, "mcp:workspaceState") == before

    with packaged_server(bundle, root, env) as port:
        state = bridge(port, "conversations:load")
        for source, thread in saved.items():
            conversation, = (entry for entry in state["threads"] if entry["id"] == thread)
            assert conversation["importedFrom"]["source"] == source
            assert cases[source][3] in [message["content"] for message in conversation["messages"]]
            assert "FORBIDDEN" not in json.dumps(conversation)
            if source == "codex":
                tool, = (tool for message in conversation["messages"] for tool in message["meta"].get("tools", []))
                assert tool["result"] == long_result


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--package", type=Path, required=True)
    parser.add_argument("--window-manager", type=Path, required=True)
    parser.add_argument("--exports", action="store_true", help="Verify selected third-party export folders instead.")
    args = parser.parse_args()
    display = {key: os.environ[key] for key in ("DISPLAY", "XAUTHORITY", "DBUS_SESSION_BUS_ADDRESS")}
    with TemporaryDirectory(prefix="am-native-history-") as directory:
        root = Path(directory)
        manager_env = private_env(root / "manager") | {key: display[key] for key in ("DISPLAY", "XAUTHORITY")}
        with subprocess.Popen([args.window_manager], env=manager_env, stdout=subprocess.DEVNULL,
                              stderr=subprocess.DEVNULL) as manager:
            try:
                until(lambda: "_NET_WM_STATE_SKIP_TASKBAR" in xprop("-root", "_NET_SUPPORTED"), "private window manager")
                env = private_env(root / "runtime") | display | {"ANTIMATTER_STATE_DIR": str(root / "profile"),
                      "GDK_BACKEND": "x11", "GTK_USE_PORTAL": "0", "GIO_USE_VFS": "local", "GSETTINGS_BACKEND": "memory"}
                check = verify_export_folders if args.exports else verify
                check(args.package.resolve(strict=True), root, env)
            finally:
                manager.terminate()
                manager.wait(timeout=5)
    if args.exports:
        print("Packaged GTK imported selected Claude Code, Codex and OpenCode folders and ignored symbolic links.")
    else:
        print("Packaged GTK restored exact v55 tool data across restart and refused replay and symbolic-link sidecars.")


if __name__ == "__main__":
    main()
