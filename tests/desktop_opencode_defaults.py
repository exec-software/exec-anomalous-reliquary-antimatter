#!/usr/bin/env python3
"""Import synthetic OpenCode databases through the desktop with SQLite read-only support."""

import argparse
from contextlib import closing
from hashlib import sha256
import json
import os
from pathlib import Path
import sqlite3
import subprocess
from tempfile import TemporaryDirectory

from chat_imports import commit, prepare
from desktop_about_window import windows_named, xprop
from desktop_catalog_location import desktop
from desktop_chat_defaults import POLL, START, TITLE, WRONG_OWNER, write
from desktop_snitch_records import activate, copy_contains
from desktop_window_actions import reject, until
from elf_package import HOST, bridge, packaged_server, private_env, request


SESSION = "(id TEXT PRIMARY KEY, parent_id TEXT, title TEXT, time_created INTEGER, time_updated INTEGER, revert TEXT)"
LEGACY = f"""
CREATE TABLE session {SESSION};
CREATE TABLE message (id TEXT PRIMARY KEY, session_id TEXT, time_created INTEGER, data TEXT);
CREATE TABLE part (id TEXT PRIMARY KEY, session_id TEXT, message_id TEXT, data TEXT);
"""
CURRENT = f"""
CREATE TABLE session_v2 {SESSION};
CREATE TABLE session_message (id TEXT PRIMARY KEY, session_id TEXT, type TEXT, seq INTEGER, time_created INTEGER, data TEXT);
"""
PROJECTED = "CREATE TABLE session_part (message_id TEXT, session_id TEXT, ordinal INTEGER, type TEXT, data TEXT);"


def legacy(db, key, answer, updated=3000):
    user, reply = f"msg_user_{key}", f"msg_reply_{key}"
    db.execute("INSERT INTO session VALUES (?, NULL, ?, 500, ?, NULL)", (key, "Legacy session", updated))
    db.executemany("INSERT INTO message VALUES (?, ?, ?, ?)", [
        (user, key, 1000, json.dumps({"role": "user", "system": "FORBIDDEN_SYSTEM"})),
        (reply, key, 2000, json.dumps({"role": "assistant", "parentID": user})),
    ])
    db.executemany("INSERT INTO part VALUES (?, ?, ?, ?)", [
        (f"prt_user_{key}", key, user, json.dumps({"type": "text", "text": "Prompt"})),
        (f"prt_answer_{key}", key, reply, json.dumps({"type": "text", "text": answer})),
        (f"prt_file_{key}", key, reply, json.dumps({"type": "file", "mime": "image/png", "url": "FORBIDDEN_FILE"})),
    ])


def current(db, key, projected):
    db.execute("INSERT INTO session_v2 VALUES (?, NULL, ?, 500, 3000, NULL)", (key, "Current session"))
    user = {"text": "Current prompt", "files": [{"mime": "image/png", "uri": "FORBIDDEN_URI"}]}
    answer = {"credentialID": "FORBIDDEN_KEY", "content": [
        {"type": "text", "text": "Inline answer", "native": "FORBIDDEN_PROVIDER"},
    ]}
    db.executemany("INSERT INTO session_message VALUES (?, ?, ?, ?, ?, ?)", [
        ("msg_user", key, "user", 1, 1000, json.dumps(user)),
        ("msg_answer", key, "assistant", 2, 2000, json.dumps(answer)),
        ("msg_config", key, "system", 3, 2200, json.dumps({"text": "FORBIDDEN_CONFIG"})),
    ])
    if projected:
        tool = {"id": "call_detail", "name": "read_example", "state": {
            "status": "completed", "input": {"depth": 3}, "content": [
                {"type": "text", "text": "Tool answer"},
                {"type": "file", "mime": "image/png", "uri": "FORBIDDEN_TOOL_MEDIA"},
            ],
        }}
        # Physical insertion order differs from the session's ordinal order.
        db.executemany("INSERT INTO session_part VALUES ('msg_answer', ?, ?, ?, ?)", [
            (key, 1, "tool", json.dumps(tool)),
            (key, 0, "text", json.dumps({"text": "Projected answer"})),
        ])


def database(path, layout):
    path.parent.mkdir(mode=0o700, parents=True, exist_ok=True)
    with closing(sqlite3.connect(path)) as db, db:
        db.executescript("CREATE TABLE credential (value TEXT); INSERT INTO credential VALUES ('FORBIDDEN_ACCOUNT');")
        if layout == "legacy":
            db.executescript(LEGACY)
            legacy(db, "ses_first", "Legacy answer")
            db.execute("CREATE TABLE session_v2 (id TEXT PRIMARY KEY)")
        elif layout == "mixed":
            db.executescript(LEGACY + CURRENT + PROJECTED)
            legacy(db, "ses_current", "FORBIDDEN_MIGRATED_COPY", updated=4500)
            legacy(db, "ses_other", "Unmigrated answer")
            current(db, "ses_current", projected=True)
            db.execute("UPDATE session_v2 SET parent_id='ses_other' WHERE id='ses_current'")
        elif layout == "inline":
            db.executescript(CURRENT)
            current(db, "ses_inline", projected=False)
            db.execute("INSERT INTO session_v2 VALUES ('ses_undone', NULL, 'Undone', 500, 4100, '{}')")
            db.execute("INSERT INTO session_message VALUES ('msg_undone', 'ses_undone', 'user', 1, 1000, ?)",
                       (json.dumps({"text": "FORBIDDEN_REVERT"}),))
        else:
            raise ValueError(layout)
    path.chmod(0o400)


def fingerprint(directory):
    return {path.name: (path.stat().st_mode, path.stat().st_mtime_ns, sha256(path.read_bytes()).digest())
            for path in directory.iterdir()}


def review(port, owner, window, path, cancel=False, refused=False):
    state = bridge(port, "conversations:load")
    receipt = bridge(port, START, "opencode", owner)
    assert len(receipt) == 48
    reject(port, POLL, 403, receipt, WRONG_OWNER)
    assert bridge(port, POLL, receipt, owner) == {"done": False}
    dialog, = until(lambda: windows_named(TITLE), "OpenCode database review", timeout=22)
    assert "_NET_WM_STATE_MODAL" in xprop("-id", dialog, "_NET_WM_STATE")
    assert window in xprop("-id", dialog, "WM_TRANSIENT_FOR")
    activate(dialog)
    if cancel:
        until(lambda: copy_contains(str(path)), "The consent window lists the configured database")
    keys = ["Escape"] if cancel else ["Tab", "Return"]
    subprocess.run(["xdotool", "key", "--clearmodifiers", "--delay", "110", *keys], check=True, timeout=5)

    def completed():
        if refused:
            status, body = request(port, "POST", "/api/bridge", timeout=60,
                                   headers={"Origin": f"http://{HOST}:{port}", "Content-Type": "application/json"},
                                   body=json.dumps({"channel": POLL, "args": [receipt, owner]}))
            response = json.loads(body)
            if status == 200:
                assert response["result"] == {"done": False}
                return None
            assert status == 422 and not response["ok"]
            assert all(item not in str(response) for item in ("FORBIDDEN", str(path.parent), owner))
            return {"preview": None}
        result = bridge(port, POLL, receipt, owner, timeout=60)
        return result if result["done"] else None

    answer = until(completed, "OpenCode consent settled", timeout=65)
    until(lambda: not windows_named(TITLE), "OpenCode review window closed")
    reject(port, POLL, 422, receipt, owner)
    assert bridge(port, "conversations:load") == state
    encoded = json.dumps(answer)
    assert all(item not in encoded for item in ("FORBIDDEN", str(path.parent), owner, "Tool answer", "read_example"))
    if cancel:
        assert answer["preview"] is None
    return answer["preview"]


def verify_review_boundaries(port, owner, window, path):
    # No fallback to the unrelated database under HOME and no implicit creation.
    missing = review(port, owner, window, path)
    assert not path.exists() and missing["warnings"] and not missing["candidates"]
    bridge(port, "chat-import:discard", missing["batchId"])
    other = path.parent / "other.db"
    path.symlink_to(other)
    review(port, owner, window, path, refused=True)
    path.unlink()
    with closing(sqlite3.connect(path)) as db:
        db.executescript(CURRENT.replace("CREATE TABLE session_message", "CREATE TABLE hidden"))
        db.execute("CREATE VIEW session_message AS SELECT * FROM hidden")
    review(port, owner, window, path, refused=True)
    path.unlink()
    database(path, "legacy")
    sidecar = path.with_name(path.name + "-wal")
    sidecar.symlink_to(other)
    review(port, owner, window, path, refused=True)
    assert sidecar.is_symlink()
    sidecar.unlink()
    path.unlink()

    # Keep the writer open. This session exists in the WAL, not the main file.
    with closing(sqlite3.connect(path)) as db:
        assert db.execute("PRAGMA journal_mode=WAL").fetchone() == ("wal",)
        db.execute("PRAGMA wal_autocheckpoint=0")
        db.executescript(CURRENT)
        db.execute("PRAGMA wal_checkpoint(TRUNCATE)")
        current(db, "ses_wal", projected=False)
        db.executemany("INSERT INTO session_message VALUES (?, 'ses_wal', 'system', ?, 2200, ?)",
                       [(f"msg_ctrl{n}", 10 + n, '{"text":"FORBIDDEN_CONFIG"}') for n in range(260)])
        db.executemany("INSERT INTO session_v2 VALUES (?, NULL, 'Undone', 500, 2000, '{}')",
                       [(f"ses_undo{n}",) for n in range(199)])
        db.execute("INSERT INTO session_v2 VALUES ('ses_old', NULL, 'FORBIDDEN_OLD', 500, 550, NULL)")
        db.execute("INSERT INTO session_message VALUES ('msg_old', 'ses_old', 'user', 1, 500, ?)",
                   ('{"text":"FORBIDDEN_OLD"}',))
        db.commit()
        before = (path.read_bytes(), sidecar.read_bytes())
        assert b"ses_wal" not in before[0] and b"ses_wal" in before[1]
        preview = review(port, owner, window, path)
        row, = preview["candidates"]
        assert row["title"] == "Current session" and row["messageCount"] == 2
        assert any("limit" in item.lower() for item in preview["warnings"])
        bridge(port, "chat-import:discard", preview["batchId"])
        assert before == (path.read_bytes(), sidecar.read_bytes())
    path.unlink()


def imported(port):
    state = bridge(port, "conversations:load")
    assert "FORBIDDEN" not in json.dumps(state)
    chats = [row for row in state["threads"] if row.get("importedFrom")]
    rows = {row["importedFrom"]["externalId"]: row for row in chats}
    assert len(chats) == len(rows)
    for row in chats:
        origin = row["importedFrom"]
        assert (origin["source"], origin["format"]) == ("opencode", "opencode-export")
        assert row["accessMode"] == "ask" and row["directory"] is None and "workspaceBinding" not in row
        assert [msg["role"] for msg in row["messages"]] == ["user", "assistant"]
    return rows


def verify(bundle, root, env):
    path = Path(env["XDG_DATA_HOME"]) / "opencode/opencode.db"
    write(path.parent / "auth.json", {"note": "FORBIDDEN_PROFILE"})
    write(path.parent / "other.db", {"note": "FORBIDDEN_OTHER"})
    write(Path(env["HOME"]) / ".local/share/opencode/opencode.db", {"note": "FORBIDDEN_FALLBACK"})
    with packaged_server(bundle, root, env) as port:
        bridge(port, "setup:complete")
    with desktop(bundle, root, env) as (port, owner, window):
        until(lambda: bridge(port, "conversations:load").get("revision", 0) > 0, "initial desktop checkpoint", timeout=25)
        workspace = bridge(port, "mcp:workspaceState")
        assert bridge(port, "chat-import:database-available", owner) is True
        reject(port, START, 403, "opencode", WRONG_OWNER)
        reject(port, START, 400, "opencode", owner, str(path))
        verify_review_boundaries(port, owner, window, path)
        expected = set()
        for layout, additions in (("legacy", {"ses_first"}), ("mixed", {"ses_current", "ses_other"}),
                                  ("inline", {"ses_inline"})):
            path.unlink(missing_ok=True)
            database(path, layout)
            before = fingerprint(path.parent)
            if layout == "legacy":
                review(port, owner, window, path, cancel=True)
                assert fingerprint(path.parent) == before
            preview = review(port, owner, window, path)
            rows = preview["candidates"]
            assert len(rows) == len(additions), preview
            assert all(row["source"] == "opencode" and row["format"] == "opencode-export" and
                       row["messageCount"] == 2 and not row["alreadyImported"] for row in rows)
            assert sum(row["toolCount"] for row in rows) == (1 if layout == "mixed" else 0)
            if layout == "legacy":
                assert any("legacy" in warning.lower() for warning in preview["warnings"])
            else:
                assert any("control messages" in warning for warning in preview["warnings"])
            if layout == "mixed":
                assert any("child sessions" in warning for warning in preview["warnings"])
            if layout == "inline":
                assert any("revert" in warning.lower() or "undo" in warning.lower() for warning in preview["warnings"])
            result = commit(port, preview["batchId"], [row["id"] for row in rows])
            assert not result["skipped"] and len(result["importedThreadIds"]) == len(rows)
            expected.update(additions)
            chats = imported(port)
            assert set(chats) == expected
            assert fingerprint(path.parent) == before
            if layout == "legacy":
                user, reply = chats["ses_first"]["messages"]
                assert user["content"] == "Prompt" and reply["content"].startswith("Legacy answer\n\n[Imported ")
                assert "omitted" in reply["content"]
            elif layout == "mixed":
                assert chats["ses_other"]["messages"][1]["content"].startswith("Unmigrated answer")
                user, reply = chats["ses_current"]["messages"]
                assert user["content"].startswith("Current prompt\n\n[Imported ") and "omitted" in user["content"]
                assert reply["content"] == "Projected answer\n\nInline answer"
                tool, = reply["meta"]["tools"]
                assert tool["toolName"] == "read_example" and json.loads(tool["args"]) == {"depth": 3}
                assert tool["result"].startswith("Tool answer") and tool["status"] == "done"
                assert tool["contentOffset"] == len("Projected answer") and not tool["awaitingApproval"]
                assert "approvalId" not in tool and "activityId" not in tool
            else:
                assert chats["ses_inline"]["messages"][1]["content"] == "Inline answer"

        duplicate = review(port, owner, window, path)
        entry, = duplicate["candidates"]
        assert entry["alreadyImported"]
        skipped = commit(port, duplicate["batchId"], [entry["id"]])
        assert skipped["skipped"] == 1 and not skipped["importedThreadIds"]
        assert fingerprint(path.parent) == before

        # A regular export of an existing database session shares the same import identity.
        export = {"info": {"id": "ses_first", "time": {"created": 500, "updated": 9000}}, "messages": [{
            "info": {"id": "msg_copy", "sessionID": "ses_first", "role": "user", "time": {"created": 1000}},
            "parts": [{"id": "prt_copy", "sessionID": "ses_first", "messageID": "msg_copy",
                       "type": "text", "text": "Alternate serialization"}],
        }]}
        manual = prepare(port, "opencode", [("copy.json", json.dumps(export))])
        entry, = manual["candidates"]
        assert entry["alreadyImported"]
        bridge(port, "chat-import:discard", manual["batchId"])
        assert imported(port) == chats and bridge(port, "mcp:workspaceState") == workspace

    with packaged_server(bundle, root, env) as port:
        assert imported(port) == chats
    assert fingerprint(path.parent) == before


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--package", type=Path, required=True)
    parser.add_argument("--window-manager", type=Path, required=True)
    args = parser.parse_args()
    if not os.environ.get("DISPLAY") or "window id" in xprop("-root", "_NET_SUPPORTING_WM_CHECK"):
        parser.error("Use an isolated Xvfb display without a window manager.")
    display = {name: os.environ[name] for name in ("DISPLAY", "XAUTHORITY", "DBUS_SESSION_BUS_ADDRESS")}
    with TemporaryDirectory(prefix="am-opencode-defaults-") as directory:
        root = Path(directory)
        env = private_env(root / "runtime") | display | {
            "ANTIMATTER_STATE_DIR": str(root / "profile"), "GDK_BACKEND": "x11", "GTK_USE_PORTAL": "0",
            "GIO_USE_VFS": "local", "GSETTINGS_BACKEND": "memory",
        }
        with subprocess.Popen([args.window_manager], env=private_env(root / "manager") | display,
                              stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL) as manager:
            try:
                until(lambda: "_NET_WM_STATE_SKIP_TASKBAR" in xprop("-root", "_NET_SUPPORTED"), "window manager")
                verify(args.package.resolve(strict=True), root, env)
            finally:
                manager.terminate()
                manager.wait(timeout=5)
    print("OpenCode SQLite imports preserved original databases, local tool history, session identities and privacy.")


if __name__ == "__main__":
    main()
