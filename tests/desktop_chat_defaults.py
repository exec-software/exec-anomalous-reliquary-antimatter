#!/usr/bin/env python3
"""Exercise native chat discovery on an isolated X11 display with only synthetic histories."""

import argparse
import json
import os
from pathlib import Path
import subprocess
from tempfile import TemporaryDirectory

from chat_imports import MIB, STAMP, commit
from desktop_about_window import windows_named, xprop
from desktop_catalog_location import desktop
from desktop_legacy_tool_history import write_json
from desktop_snitch_records import activate, copy_contains
from desktop_window_actions import reject, until
from elf_package import bridge, packaged_server, private_env
from movie_media import put_private


TITLE = "Review chat locations"
START = "chat-import:defaults-start"
POLL = "chat-import:defaults-poll"
FIRST = "aabbccdd-0011-4233-8455-aabbccddeeff"
SECOND = "beefccdd-0011-4233-8455-aabbccddeeff"
WRONG_OWNER = "a" * 48


def write(path, *rows):
    path.parent.mkdir(parents=True, mode=0o700, exist_ok=True)
    if len(rows) == 1:
        write_json(path, rows[0])
    else:
        put_private(path, b"\n".join(json.dumps(row).encode() for row in rows))
    return path


def claude(key):
    return {"type": "user", "uuid": "u", "parentUuid": None, "sessionId": key, "timestamp": STAMP,
            "message": {"role": "user", "content": key}}


def cursor(text):
    return {"role": "user", "message": {"content": text}}


def rollout(path, key):
    write(path, {"type": "session_meta", "timestamp": STAMP, "payload": {"id": key, "cwd": "FORBIDDEN_CWD"}},
          {"type": "response_item", "timestamp": STAMP,
           "payload": {"type": "message", "role": "user", "content": [{"type": "text", "text": key}]}})


def transcript(root, identifier):
    return root / identifier / ".system_generated/logs/transcript.jsonl"


def verify(bundle, root, env, expect_export_only=False):
    home = Path(env["HOME"])
    projects = Path(env["CLAUDE_CONFIG_DIR"]) / "projects"
    codex = Path(env["CODEX_HOME"])
    gemini = Path(env["GEMINI_CLI_HOME"]) / ".gemini/tmp/project/chats"
    gravity = home / ".gemini/antigravity/brain"
    cli = home / ".gemini/antigravity-cli/brain"
    outside = root / "outside"
    history = write(projects / "project/accepted.jsonl", claude("Claude session"))
    for path in (projects / "project/settings.json", projects / "project/subtasks/extra.jsonl",
                 projects / ".hidden/other.jsonl", home / ".claude/projects/project/other.jsonl"):
        write(path, claude("FORBIDDEN_CLAUDE"))
    (projects / "project/linked.jsonl").symlink_to(write(outside / "history.jsonl", claude("FORBIDDEN_LINK")))
    rollout(codex / "sessions/2026/09/26/rollout-current.jsonl", "Current rollout")
    rollout(codex / "archived_sessions/rollout-old.jsonl", "Archived rollout")
    for path in (codex / "sessions/2026/09/26/history.jsonl", codex / "sessions/year/09/26/rollout-other.jsonl",
                 codex / "archived_sessions/more/rollout-extra.jsonl", home / ".codex/archived_sessions/rollout-home.jsonl"):
        rollout(path, "FORBIDDEN_CODEX")
    write(outside / "projects/workspace/agent-transcripts/private.jsonl", cursor("FORBIDDEN_CURSOR"))
    cursor_root = home / ".cursor"
    cursor_root.symlink_to(outside, target_is_directory=True)
    question = {"type": "USER_INPUT", "source": "USER_EXPLICIT", "created_at": STAMP, "content": "Gravity"}
    original = write(transcript(gravity, FIRST.upper()), question)
    mirror = write(transcript(cli, FIRST), question)
    hidden = question | {"content": "FORBIDDEN_GRAVITY"}
    write(gravity / FIRST.upper() / "transcript.jsonl", hidden)
    write(original.with_name("other.jsonl"), hidden)
    write(transcript(gravity, "not-a-session"), hidden)
    linked = write(transcript(outside, SECOND), hidden)
    (gravity / SECOND).symlink_to(outside / SECOND, target_is_directory=True)
    linked_file = transcript(cli, SECOND)
    linked_file.parent.mkdir(parents=True)
    linked_file.symlink_to(linked)
    ide = home / ".gemini/antigravity-ide/brain"
    ide.parent.mkdir()
    ide.symlink_to(outside, target_is_directory=True)
    header = {"projectHash": "FORBIDDEN_HASH", "startTime": STAMP}
    prompt = {"type": "user", "id": "u", "content": "Gemini", "timestamp": STAMP}
    write(gemini / "session-main.json", header | {"sessionId": "main", "messages": [prompt]})
    write(gemini / "session-journal.jsonl", header | {"sessionId": "journal"}, prompt)
    for path in (gemini / "credentials.json", gemini.parent / "session-other.json",
                 home / ".gemini/tmp/project/chats/session-home.json"):
        write(path, header | {"sessionId": "other", "messages": [prompt | {"content": "FORBIDDEN_GEMINI"}]})
    write(Path(env["XDG_DATA_HOME"]) / "opencode/opencode.db", {"unrelated": "FORBIDDEN_DATABASE"})

    with packaged_server(bundle, root, env) as port:
        bridge(port, "setup:complete")
        reject(port, START, 403, "claude", WRONG_OWNER)

    with desktop(bundle, root, env) as (port, owner, window):
        # The renderer checkpoints its initial empty chat just after hydration.
        # Establish the baseline after that write so consent must leave it unchanged.
        until(lambda: bridge(port, "conversations:load").get("revision", 0) > 0, "initial desktop checkpoint", timeout=25)
        before = bridge(port, "mcp:workspaceState")
        reject(port, START, 403, "claude", WRONG_OWNER)
        reject(port, START, 400, "claude", owner, str(outside))
        reject(port, "chat-import:database-available", 403, WRONG_OWNER)
        reject(port, "chat-import:database-available", 400, owner, str(outside))
        available = bridge(port, "chat-import:database-available", owner)
        if expect_export_only:
            assert available is False
        if not available:
            reject(port, START, 422, "opencode", owner)
        reject(port, START, 422, "unknown", owner)

        def review(source, *keys, inspect=None):
            saved = bridge(port, "conversations:load")
            receipt = bridge(port, START, source, owner)
            assert isinstance(receipt, str) and len(receipt) == 48
            reject(port, POLL, 403, receipt, WRONG_OWNER)
            reject(port, POLL, 400, receipt, owner, True)
            reject(port, START, 422, source, owner)
            assert bridge(port, POLL, receipt, owner) == {"done": False}
            dialog, = until(lambda: windows_named(TITLE), f"native {source} consent", timeout=22)
            assert "_NET_WM_STATE_MODAL" in xprop("-id", dialog, "_NET_WM_STATE")
            assert window in xprop("-id", dialog, "WM_TRANSIENT_FOR")
            activate(dialog)
            if inspect:
                until(lambda: copy_contains(str(inspect)), "The consent window lists the configured location")
            assert bridge(port, "conversations:load") == saved
            subprocess.run(["xdotool", "key", "--clearmodifiers", "--delay", "110", *keys], check=True, timeout=5)

            def completed():
                result = bridge(port, POLL, receipt, owner, timeout=60)
                return result if result["done"] else None

            answer = until(completed, f"{source} consent settled", timeout=65)
            until(lambda: not windows_named(TITLE), "Consent window closed")
            reject(port, POLL, 422, receipt, owner)
            assert bridge(port, "conversations:load") == saved
            assert bridge(port, "mcp:workspaceState") == before
            encoded = json.dumps(answer)
            assert "FORBIDDEN" not in encoded and str(root) not in encoded and owner not in encoded
            return answer["preview"]

        def approve(source, files, candidates):
            preview = review(source, "Tab", "Return")
            assert preview["fileCount"] == files and len(preview["candidates"]) == candidates, preview
            assert all(row["source"] == source and not row["toolCount"] for row in preview["candidates"])
            return preview

        def save(source, files, identifiers):
            preview = approve(source, files, len(identifiers))
            rows = preview["candidates"]
            assert all(not row["alreadyImported"] for row in rows)
            ids = [row["id"] for row in rows]
            result = commit(port, preview["batchId"], ids)
            assert not result["skipped"] and len(result["importedThreadIds"]) == len(identifiers)
            commit(port, preview["batchId"], ids, status=422)
            state = bridge(port, "conversations:load")
            assert "FORBIDDEN" not in json.dumps(state)
            new = [row for row in state["threads"] if row["id"] in result["importedThreadIds"]]
            assert {row["importedFrom"]["externalId"] for row in new} == identifiers
            assert all(row["importedFrom"]["source"] == source and row["accessMode"] == "ask"
                       and row["directory"] is None and "workspaceBinding" not in row for row in new)
            return preview

        assert review("claude", "Escape", inspect=projects) is None
        assert review("claude", "Return") is None
        save("claude", 1, {"Claude session"})
        save("codex", 2, {"Current rollout", "Archived rollout"})
        empty = approve("cursor", 0, 0)
        assert empty["warnings"] and cursor_root.is_symlink()
        bridge(port, "chat-import:discard", empty["batchId"])
        cursor_root.unlink()
        agent = cursor_root / "projects/workspace/agent-transcripts"
        write(agent / FIRST / (FIRST.upper() + ".JSONL"), cursor("Nested"))
        write(agent / (SECOND + ".jsonl"), cursor("Flat"))
        for path in (agent / "child/other/private.jsonl", agent.parent / "other/private.jsonl",
                     agent.parent.parent / ".hidden/agent-transcripts/private.jsonl"):
            write(path, cursor("FORBIDDEN_CURSOR"))
        save("cursor", 2, {FIRST, SECOND})
        save("gemini", 2, {"main", "journal"})
        duplicate = save("antigravity", 2, {FIRST})
        assert "duplicate" in " ".join(duplicate["warnings"]).lower()
        persisted = bridge(port, "conversations:load")
        mirror.unlink()
        write(original, question, {"type": "PLANNER_RESPONSE", "source": "MODEL", "content": "Now longer."})
        refreshed = approve("antigravity", 1, 1)
        candidate, = refreshed["candidates"]
        assert candidate["alreadyImported"] and candidate["messageCount"] == 2
        skipped = commit(port, refreshed["batchId"], [candidate["id"]])
        assert skipped["skipped"] == 1 and not skipped["importedThreadIds"]
        assert bridge(port, "conversations:load") == persisted
        assert linked_file.is_symlink() and ide.is_symlink() and "Now longer." in original.read_text()

        # The two valid sessions leave room for one of two older 32 MiB files.
        # Invalid UTF-8 in byte zero avoids parsing a giant synthetic document.
        for index in range(2):
            sparse = gemini / f"session-bulk-{index}.json"
            with sparse.open("wb") as stream:
                stream.write(b"\xff")
                stream.truncate(32 * MIB)
            os.utime(sparse, (1000 + index, 1000 + index))
        bounded = approve("gemini", 3, 2)
        assert bounded["warnings"] and all(row["alreadyImported"] for row in bounded["candidates"])
        bridge(port, "chat-import:discard", bounded["batchId"])

        # Explicit timestamps make the limit independent of directory enumeration order.
        os.utime(history, (1000, 1000))
        for index in range(200):
            path = write(history.parent / f"limit-{index}.jsonl", claude(f"Sample {index}"))
            os.utime(path, (2000 + index, 2000 + index))
        oversized = history.parent / "oversized.jsonl"
        with oversized.open("wb") as stream:
            stream.truncate(32 * MIB + 1)
        limited = approve("claude", 200, 200)
        assert {item["title"] for item in limited["candidates"]} == {f"Sample {n}" for n in range(200)}
        assert limited["warnings"]
        bridge(port, "chat-import:discard", limited["batchId"])
        assert bridge(port, "mcp:workspaceState") == before

    with packaged_server(bundle, root, env) as port:
        assert bridge(port, "conversations:load") == persisted


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--package", type=Path, required=True)
    parser.add_argument("--window-manager", type=Path, required=True)
    parser.add_argument("--expect-export-only", action="store_true", help="Require a runtime without read-only SQLite.")
    args = parser.parse_args()
    if not os.environ.get("DISPLAY") or "window id" in xprop("-root", "_NET_SUPPORTING_WM_CHECK"):
        parser.error("Use an isolated Xvfb display without a window manager.")
    display = {name: os.environ[name] for name in ("DISPLAY", "XAUTHORITY", "DBUS_SESSION_BUS_ADDRESS")}
    with TemporaryDirectory(prefix="am-chat-defaults-") as directory:
        root = Path(directory)
        env = private_env(root / "runtime") | display | {
            "ANTIMATTER_STATE_DIR": str(root / "profile"), "GDK_BACKEND": "x11", "GTK_USE_PORTAL": "0",
            "GIO_USE_VFS": "local", "GSETTINGS_BACKEND": "memory",
            "CLAUDE_CONFIG_DIR": str(root / "custom Claude"), "CODEX_HOME": str(root / "custom Codex"),
            "GEMINI_CLI_HOME": str(root / "custom Gemini"),
        }
        with subprocess.Popen([args.window_manager], env=private_env(root / "manager") | display,
                              stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL) as manager:
            try:
                until(lambda: "_NET_WM_STATE_SKIP_TASKBAR" in xprop("-root", "_NET_SUPPORTED"), "window manager")
                verify(args.package.resolve(strict=True), root, env, args.expect_export_only)
            finally:
                manager.terminate()
                manager.wait(timeout=5)
    print("Native chat discovery checked consent, scoped history layouts, limits, duplicate handling and restart.")


if __name__ == "__main__":
    main()
