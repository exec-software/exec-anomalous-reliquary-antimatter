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
    records = [json.loads(line) for line in formats["codex"][1].splitlines()]
    output, = (row for row in records if row["payload"].get("type") == "function_call_output")
    output["payload"]["output"] = long_result

    def jsonl(*rows):
        return "\n".join(json.dumps(row, ensure_ascii=False) for row in rows)

    cursor = jsonl(
        {"role": "user", "message": {"content": "<user_info>FORBIDDEN-context</user_info><user_query>Shape?</user_query>"}},
        {"role": "assistant", "message": {"content": [{"type": "text", "text": "Triangle."},
             {"type": "tool_use", "input": {"hidden": "FORBIDDEN-tool"}}]}},
    )
    markdown = "# Shape notes\n_Exported on Monday from Cursor_\n---\n**User**\nColour?\n---\n**Cursor**\nGreen."
    gravity = jsonl(
        {"type": "USER_INPUT", "source": "USER_EXPLICIT", "content": "Location?"},
        {"type": "USER_INPUT", "source": "SYSTEM", "content": "FORBIDDEN-injected"},
        {"type": "PLANNER_RESPONSE", "source": "MODEL", "content": "North.", "thinking": "FORBIDDEN-thought"},
    )
    header = {"sessionId": "native-garden", "projectHash": "FORBIDDEN-project"}
    session = json.dumps({**header, "messages": [
        {"id": "a", "type": "user", "content": "Tree?"},
        {"id": "b", "type": "gemini", "content": "Oak.", "toolCalls": [{"result": "FORBIDDEN-result"}]},
    ]})
    journal = jsonl({**header, "sessionId": "native-weather"},
                    {"id": "a", "type": "user", "content": "Forecast?"},
                    {"id": "b", "type": "gemini", "content": "Rain."})
    cases = {
        "claude": ("Choose a Claude Code session folder", [(*formats["code"], "claude-code", "Current Code branch")]),
        "codex": ("Choose a Codex session folder", [(formats["codex"][0], jsonl(*records), "codex-rollout", "Codex reply")]),
        "opencode": ("Choose an OpenCode export folder", [(*formats["opencode"], "opencode-export", "OpenCode response")]),
        "cursor": ("Choose a Cursor transcript folder", [
            ("a123b456-ccdd-4eab-8910-0123456789af.jsonl", cursor, "cursor-jsonl", "Triangle."),
            ("notes.md", markdown, "cursor-markdown", "Green."),
        ]),
        "antigravity": ("Choose an Antigravity transcript folder", [
            ("transcript.jsonl", gravity, "antigravity-jsonl", "North."),
        ]),
        "gemini": ("Choose a Gemini CLI session folder", [
            ("session-tree.json", session, "gemini-session", "Oak."),
            ("session-rain.jsonl", journal, "gemini-session", "Rain."),
        ]),
    }
    text_only = {"cursor", "antigravity", "gemini"}
    selector, poll = "chat-import:folder-start", "chat-import:folder-poll"
    with packaged_server(bundle, root, env) as port:
        bridge(port, "setup:complete")

    with desktop(bundle, root, env) as (port, owner, window):
        before = bridge(port, "mcp:workspaceState")
        reject(port, selector, 403, "codex", "a" * 48)
        reject(port, selector, 422, "wrong source", owner)
        saved = {}
        for source, (title, exports) in cases.items():
            selected = private_dir(root / source)
            nested = private_dir(selected / "nested sessions")
            if source == "antigravity":
                for part in ("f4f3e977-7288-41cd-9c81-16b566edab92", ".system_generated", "logs"):
                    nested = private_dir(nested / part)
            originals = {}
            for filename, contents, _, _ in exports:
                valid = nested / filename
                originals[valid] = contents.encode()
                put_private(valid, originals[valid])
                extension = valid.suffix
                outside = root / (f"outside-{source}" + extension)
                put_private(outside, b"FORBIDDEN-outside-selection")
                (nested / ("outside" + extension)).symlink_to(outside)
            extension = Path(exports[0][0]).suffix
            put_private(nested / ("unreadable" + extension), b"\xff invalid UTF-8")
            put_private(nested / "unrelated.txt", b"FORBIDDEN-different-extension")
            hidden = private_dir(selected / ".private")
            put_private(hidden / ("hidden" + extension), b"FORBIDDEN-hidden-directory")
            receipt = bridge(port, selector, source, owner)
            reject(port, poll, 403, receipt, "a" * 48)
            reject(port, "workspace:poll-pick", 422, receipt)
            choose_folder(selected, window, title=title)

            def ready():
                answer = bridge(port, poll, receipt, owner)
                return answer if answer["done"] else None

            preview = until(ready, f"native {source} folder reviewed", timeout=22)["preview"]
            assert preview["fileCount"] == len(exports) + 1, preview
            assert "unreadable" in " ".join(preview["warnings"]).lower()
            encoded = json.dumps(preview)
            assert all(marker not in encoded for marker in ("outside", "FORBIDDEN", str(selected)))
            entries = preview["candidates"]
            assert all(entry["source"] == source for entry in entries)
            assert sorted(entry["format"] for entry in entries) == sorted(item[2] for item in exports)
            if source in text_only:
                assert all(entry["toolCount"] == 0 and entry["messageCount"] == 2 for entry in entries)
            reject(port, poll, 422, receipt, owner)
            receipt = bridge(port, "chat-import:commit", {"batchId": preview["batchId"],
                "ids": [entry["id"] for entry in entries], "projectId": "inbox"})
            saved[source] = receipt["importedThreadIds"]
            assert len(set(saved[source])) == len(exports) and receipt["skipped"] == 0
            assert all(path.read_bytes() == original for path, original in originals.items())
        assert bridge(port, "mcp:workspaceState") == before

    with packaged_server(bundle, root, env) as port:
        state = bridge(port, "conversations:load")
        by_id = {row["id"]: row for row in state["threads"]}
        for source, threads in saved.items():
            remaining = {(fmt, reply) for _, _, fmt, reply in cases[source][1]}
            for thread in threads:
                conversation = by_id[thread]
                origin = conversation["importedFrom"]
                assert origin["source"] == source
                messages = conversation["messages"]
                replies = {message["content"] for message in messages if message["role"] == "assistant"}
                match, = (pair for pair in remaining if pair[0] == origin["format"] and pair[1] in replies)
                remaining.remove(match)
                assert "FORBIDDEN" not in json.dumps(conversation)
                if source in text_only:
                    assert conversation["accessMode"] == "ask" and conversation["directory"] is None
                    assert "workspaceBinding" not in conversation
                    assert all("tools" not in message["meta"] for message in messages)
                if source == "codex":
                    tool, = (tool for message in messages for tool in message["meta"].get("tools", []))
                    assert tool["result"] == long_result
            assert not remaining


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
        print("Packaged GTK imported all six selected chat sources and ignored unrelated hidden folders and symbolic links.")
    else:
        print("Packaged GTK restored exact v55 tool data across restart and refused replay and symbolic-link sidecars.")


if __name__ == "__main__":
    main()
