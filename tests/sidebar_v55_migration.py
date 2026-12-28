#!/usr/bin/env python3
"""Restore v55 project groups through the normal import flow in a private profile."""

from argparse import ArgumentParser
from copy import deepcopy
import json
from pathlib import Path
import subprocess
from tempfile import TemporaryDirectory
from urllib.parse import quote

from agent_tasks import application
from chat_imports import fixture, prepare, STAMP, STAMP_MS
from elf_package import HOST, bridge
from movie_media import private_dir, put_private
from remote_desktop_view import chromium


def project(identifier, name, parent=None):
    return {"id": identifier, "name": name, "description": "", "parentId": parent}


def originals():
    snapshot = {"version": 2, "threads": [], "pinned": [{
        "id": "legacy-message-pin", "threadId": "linked", "messageId": "m",
        "createdAt": STAMP_MS, "snippet": "Selected message pin", "sourceName": "v55",
    }]}
    for identifier, name, destination in (
        ("linked", "Explicit v55 placement", "inbox"),
        ("unlinked", "Explicitly unlinked", "legacy-child"),
        ("redirect", "Redirected v55 chat", "removed"),
        ("fallback", "Fallback v55 chat", "legacy-child"),
        ("excluded", "Unselected v55 chat", "legacy-child"),
    ):
        snapshot["threads"].append({
            "id": identifier, "title": name, "projectId": destination, "createdAt": STAMP_MS,
            "messages": [{"id": "m", "role": "user", "content": "Synthetic v55 migration QA."}],
        })
    snapshot["threads"][0]["pinnedAt"] = STAMP_MS
    sidebar = {
        "version": 1, "revision": 853,
        "projects": [project("legacy-child", "V55 child", "inbox"),
                     project("inbox", "V55 parent"), project("legacy-empty", "Empty v55 group")],
        "threadProjects": {"linked": "legacy-child", "unlinked": None, "excluded": "legacy-child"},
        "projectRedirects": {"removed": "legacy-child"},
        "orders": {"pinned": ["message:legacy-message-pin", "thread:linked"],
                   "recent": ["thread:redirect", "thread:excluded", "thread:fallback", "thread:unlinked"]},
        "collapsed": {"project:inbox": True, "recent": True}, "importedInRecent": [],
    }
    return snapshot, sidebar


def initial_desktop(port, *, large=False):
    messages = [{"id": "m", "role": "user", "content": "Local chat."}]
    if large:
        messages.extend({"id": f"large-{i}", "role": "user", "content": "Local fixture " * 16000}
                        for i in range(5))
    bridge(port, "setup:complete")
    bridge(port, "conversations:save", {
        "version": 1, "activeThreadId": "existing",
        "threads": [{"id": "existing", "title": "Unchanged local chat", "projectId": "inbox",
                     "createdAt": 1, "messages": [{"id": "m", "role": "user", "content": "Local chat."}]}],
        "drafts": {}, "pinned": [],
    })
    sidebar = bridge(port, "sidebar:load")
    for action in [{"kind": "reorder", "section": "recent", "ids": ["thread:existing"]},
                   {"kind": "collapse", "section": "recent", "collapsed": False}]:
        sidebar = bridge(port, "sidebar:update", {"revision": sidebar["revision"], "action": action})
    return bridge(port, "conversations:load"), sidebar


def send_sidebar(port, batch, contents, offset=0, complete=True, status=200):
    return bridge(port, "chat-import:sidebar", {
        "batchId": batch, "offset": offset, "complete": complete, "contents": contents,
    }, status=status)


def restore(port, batch, chosen, *, groups=True, status=200):
    return bridge(port, "chat-import:commit", {
        "batchId": batch, "ids": chosen, "projectId": "inbox", "restoreProjectGroups": groups,
    }, status=status)


def check_merge(package, room):
    profile = private_dir(room / "profile")
    snapshot, source = originals()
    journal = profile / "sidebar-import-pending.json"
    with application(package, room / "first", profile) as (port, _):
        before_threads, before_sidebar = initial_desktop(port)
        # A profile can accumulate more text than fits in one ordinary bridge request.
        messages = before_threads["threads"][0]["messages"]
        messages.extend({"id": f"large-{i}", "role": "user", "content": "synthetic " * 12000} for i in range(9))
        large_snapshot = json.dumps(before_threads).encode()
        assert len(large_snapshot) > 1024 * 1024
        put_private(profile / "conversations.json", large_snapshot)
        preview = prepare(port, "antimatter", [("conversations.json", json.dumps(snapshot))])
        batch = preview["batchId"]
        selected = [row["id"] for row in preview["candidates"][:4]]
        cyclic = deepcopy(source)
        cyclic["projects"][1]["parentId"] = "legacy-child"
        send_sidebar(port, batch, json.dumps(cyclic), status=422)
        restore(port, batch, selected, status=422)
        assert bridge(port, "conversations:load") == before_threads
        assert bridge(port, "sidebar:load") == before_sidebar
        assert not journal.exists()

        # A nonmatching offset cannot splice bytes into the chosen sidebar.
        content = json.dumps(source, ensure_ascii=False).replace("V55 parent", "V55 parent π")
        split = content.index("π") + 1
        assert send_sidebar(port, batch, content[:split], complete=False) is None
        byte_offset = len(content[:split].encode())
        send_sidebar(port, batch, content[split:], offset=split, status=422)
        restore(port, batch, selected, status=422)
        assert send_sidebar(port, batch, content[split:], offset=byte_offset) is None
        receipt = restore(port, batch, selected)
        assert receipt["skipped"] == 0 and receipt["sidebarRevision"] == before_sidebar["revision"] + 1, receipt
        linked, unlinked, redirected, fallback = receipt["importedThreadIds"]
        saved = bridge(port, "conversations:load")
        sidebar = bridge(port, "sidebar:load")
        assert saved["threads"][:1] == before_threads["threads"]
        assert [row["title"] for row in saved["threads"][1:]] == [row["title"] for row in preview["candidates"][:4]]
        assert sidebar["projects"][:3] == before_sidebar["projects"]
        projects = {row["name"]: row for row in sidebar["projects"]}
        parent = projects["V55 parent π"]["id"]
        child = projects["V55 child"]["id"]
        assert parent != "inbox" and projects["V55 child"]["parentId"] == parent
        assert projects["Empty v55 group"]["parentId"] is None
        assert sidebar["threadProjects"] == {linked: child, unlinked: None, redirected: child, fallback: child}
        assert sidebar["collapsed"] == {"recent": False, f"project:{parent}": True}
        assert sidebar["orders"] == {
            "recent": ["thread:existing", f"thread:{redirected}", f"thread:{fallback}", f"thread:{unlinked}"],
            "pinned": [f"message:{saved['pinned'][0]['id']}", f"thread:{linked}"],
        }
        assert "removed" not in sidebar["projectRedirects"]
        assert journal.read_bytes() == b"" and journal.stat().st_mode & 0o777 == 0o600

        second = prepare(port, "antimatter", [("conversations.json", json.dumps(snapshot))])
        old, excluded = second["candidates"][0], second["candidates"][4]
        send_sidebar(port, second["batchId"], content)
        copied = restore(port, second["batchId"], [old["id"], excluded["id"]], groups=False)
        assert copied["skipped"] == 1 and "sidebarRevision" not in copied
        newest = bridge(port, "conversations:load")["threads"][-1]
        assert newest["projectId"] == "inbox" and newest["id"] == copied["importedThreadIds"][0]
        assert bridge(port, "sidebar:load") == sidebar

    # A staged merge with no matching conversations is discarded on startup/read.
    staged = {**sidebar, "revision": sidebar["revision"] + 1}
    staged["collapsed"] = {**sidebar["collapsed"], "recent": True}
    put_private(journal, json.dumps({"threadIds": ["never-committed"], "document": staged}).encode())
    with application(package, room / "restart-before-commit", profile) as (port, _):
        assert bridge(port, "sidebar:load") == sidebar
        assert journal.read_bytes() == b""

    # A staged merge whose conversation publication completed is recovered once.
    marker = {"threadIds": [linked, unlinked, redirected, fallback], "document": staged}
    put_private(journal, json.dumps(marker).encode())
    with application(package, room / "restart-after-commit", profile) as (port, _):
        assert bridge(port, "sidebar:load") == staged
        assert journal.read_bytes() == b""
        assert bridge(port, "sidebar:load") == staged
    put_private(journal, json.dumps(marker).encode())
    with application(package, room / "restart-after-sidebar", profile) as (port, _):
        assert bridge(port, "sidebar:load") == staged
        assert journal.read_bytes() == b""


def check_renderer(package, room, browser):
    profile = private_dir(room / "renderer-profile")
    snapshot, sidebar = originals()
    conversation_file, sidebar_file = room / "conversations.json", room / "sidebar.json"
    put_private(conversation_file, json.dumps(snapshot).encode())
    put_private(sidebar_file, json.dumps(sidebar).encode())
    # Check the external import pages in the same renderer before migrating v55.
    # Each preview is dismissed, without selecting or saving any of these chats.
    cursor, gravity, gemini = room / "cursor.md", room / "transcript.jsonl", room / "session-test.json"
    name, content = fixture()["opencode"]
    opencode = room / name
    put_private(opencode, content.encode())
    put_private(cursor, b"# Orbit\n_Exported on Monday from Cursor_\n\n---\n**User**\n\nFind Mercury.")
    put_private(gravity, json.dumps({"type": "USER_INPUT", "source": "USER_EXPLICIT", "content": "Find Venus."}).encode())
    put_private(gemini, json.dumps({"sessionId": "planets", "projectHash": "fixture", "startTime": STAMP,
        "messages": [{"id": "u", "type": "user", "content": "Find Mars.", "timestamp": STAMP}]}).encode())
    with application(package, room / "renderer-app", profile) as (port, _), chromium(room, browser) as debugger:
        initial_desktop(port)
        subprocess.run(["node", Path(__file__).with_suffix(".mjs"), debugger, f"http://{HOST}:{port}/",
                        conversation_file, sidebar_file, cursor, gravity, gemini, opencode], check=True, timeout=90)
        assert all(row.get("importedFrom", {}).get("source", "antimatter") == "antimatter"
                   for row in bridge(port, "conversations:load")["threads"])


def check_tool_history(package, room, browser):
    source = private_dir(room / "legacy-profile")
    tool_activity = private_dir(source / "tool-activity")
    profile = private_dir(room / "tool-history-profile")
    identifier = "mixed%/path! 🧪"
    arguments = '{"content":"π"}'
    result = "Exact saved Unicode 🧪.\n" + ("safe β🧪 data " * 37310)
    files = {
        source / "conversations.json": {"version": 2, "threads": [
            {"id": identifier, "title": "Synthetic v55 tool history", "messages": [
                {"role": "user", "content": "Read the saved report."},
                {"role": "assistant", "content": "Before 🧪 after.", "meta": {"tools": [
                    {"activityId": "call:good", "toolName": "read_file", "status": "done", "contentOffset": 9,
                     "args": "FORBIDDEN-stale-inline", "requestId": "FORBIDDEN-run-token"},
                    {"activityId": "call:pending", "toolName": "fake", "status": "pending", "args": "FORBIDDEN-pending"},
                ]}},
                {"role": "assistant", "content": "", "meta": {"tools": [
                    {"activityId": "call:denied", "toolName": "write_file", "status": "denied", "contentOffset": 0},
                ]}},
            ]},
        ]},
        tool_activity / (quote(identifier, safe="!'()*") + ".json"): {
            "version": 1,
            "entries": {"call:good": {"args": arguments, "result": result, "other": "FORBIDDEN-tool-field"},
                        "call:denied": {"args": "{}", "result": "Declined π"},
                        "not-referenced": {"result": "FORBIDDEN-orphan"}},
        },
        tool_activity / "other-thread.json": {"version": 1, "entries": {"call:good": {"args": "FORBIDDEN-other"}}},
        source / "sources.json": {"provider": "FORBIDDEN-provider-secret"},
    }
    originals = {file: json.dumps(contents, ensure_ascii=False).encode() for file, contents in files.items()}
    for file, contents in originals.items():
        put_private(file, contents)
    browser_root = private_dir(room / "tool-history-browser")
    with application(package, room / "tool-history-app", profile) as (port, _), chromium(browser_root, browser) as debugger:
        bridge(port, "setup:complete")
        subprocess.run(["node", Path(__file__).with_suffix(".mjs"), debugger, f"http://{HOST}:{port}/", source],
                       check=True, timeout=60)

    with application(package, room / "tool-history-reopen", profile) as (port, _):
        saved = bridge(port, "conversations:load")
        thread, = (row for row in saved["threads"] if row.get("importedFrom"))
        assert thread["importedFrom"]["externalId"] == identifier
        assert [message["content"] for message in thread["messages"]] == ["Read the saved report.", "Before 🧪 after.", ""]
        first, = thread["messages"][1]["meta"]["tools"]
        second, = thread["messages"][2]["meta"]["tools"]
        assert (first["args"], first["result"], first["status"], first["contentOffset"]) == (arguments, result, "done", 9)
        assert (second["args"], second["result"], second["status"]) == ("{}", "Declined π", "denied")
        assert all(not tool["awaitingApproval"] and "approvalId" not in tool for tool in (first, second))
        assert "FORBIDDEN" not in json.dumps(thread)
    assert all(file.read_bytes() == contents for file, contents in originals.items())
    print("Production renderer restored the exact v55 tool history through the folder chooser and restart.")


if __name__ == "__main__":
    parser = ArgumentParser(description=__doc__)
    parser.add_argument("--package", type=Path, required=True)
    parser.add_argument("--browser", help="Also drive the built renderer in a private Chromium instance.")
    args = parser.parse_args()
    with TemporaryDirectory(prefix="am-v55-sidebar-", dir="/tmp") as temp:
        directory = Path(temp)
        package = args.package.resolve(strict=True)
        check_merge(package, directory)
        if args.browser:
            check_renderer(package, directory, args.browser)
            check_tool_history(package, directory, args.browser)
    print("Antimatter v55 sidebar groups, selected chat placement, merged order and restart recovery passed.")
