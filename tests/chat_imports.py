#!/usr/bin/env python3
"""Check chat import with synthetic conversation files and an isolated profile."""

import json
import argparse
from hashlib import sha256
from pathlib import Path
import tempfile

from elf_package import HOST, bridge as extended_bridge, packaged_server, private_env, request
from smoke import bridge, serve

STAMP = "2026-09-26T12:00:00Z"
STAMP_MS = 1790424000000
MIB = 1024 * 1024


def begin(port, source, files=1, mode="files", **kwargs):
    return bridge(port, "chat-import:begin", {"source": source, "mode": mode, "fileCount": files}, **kwargs)


def send(port, receipt, name, contents, issue="", **kwargs):
    return bridge(port, "chat-import:file", receipt, name, contents, issue, **kwargs)


def send_chunk(port, receipt, name, expected, offset, contents, **kwargs):
    return bridge(port, "chat-import:chunk", {
        "batchId": receipt, "filename": name, "bytes": expected, "offset": offset, "contents": contents,
    }, **kwargs)


def commit(port, receipt, ids, destination="inbox", **kwargs):
    return bridge(port, "chat-import:commit", {"batchId": receipt, "ids": ids, "projectId": destination}, **kwargs)


def fixture():
    plain = lambda value: {"type": "text", "text": value}
    export = [{
        "uuid": "claude-stable", "name": "Fixture export", "created_at": STAMP, "leaf_message_uuid": "output",
        "chat_messages": [
            {"uuid": "u", "parent_message_uuid": None, "sender": "human", "text": "Watch this"},
            {"uuid": "a", "parent_message_uuid": "u", "sender": "assistant", "content": [
                plain("Look 🧪"), {"type": "tool_use", "id": "tool", "name": "historical", "input": {"key": True},
                                   "approvalId": "FORBIDDEN_APPROVAL"},
                plain(" here"), {"type": "thinking", "thinking": "FORBIDDEN_REASONING"},
                {"type": "image", "source": {"url": "https://invalid.example/FORBIDDEN_MEDIA"}},
            ]},
            {"uuid": "output", "parent_message_uuid": "a", "sender": "human", "content": [
                {"type": "tool_result", "tool_use_id": "tool", "content": [plain("Historical result")]},
            ]},
            {"uuid": "off-branch", "parent_message_uuid": "u", "sender": "assistant", "text": "FORBIDDEN_BRANCH"},
            {"sender": "system", "text": "FORBIDDEN_SYSTEM"},
        ],
    }]

    def code(uuid, parent, role, contents):
        return {"type": role, "uuid": uuid, "parentUuid": parent, "sessionId": "claude-code-fixture",
                "timestamp": STAMP, "message": {"role": role, "content": contents}}

    claude_code = [
        code("u", None, "user", "Code question"),
        code("old", "u", "assistant", [plain("FORBIDDEN_BRANCH")]),
        code("new", "u", "assistant", [plain("Current Code branch")]),
    ]

    def codex_row(kind, payload):
        return {"type": kind, "timestamp": STAMP, "payload": payload}

    codex = [
        codex_row("session_meta", {"id": "codex-fixture", "timestamp": STAMP, "cwd": "/FORBIDDEN_CWD", "instructions": "FORBIDDEN_SYSTEM"}),
        codex_row("event_msg", {"type": "user_message", "message": "Codex text"}),
        codex_row("response_item", {"type": "message", "role": "user", "content": [plain("Codex text")]}),
        codex_row("response_item", {"type": "function_call", "call_id": "call", "name": "read", "arguments": "{}"}),
        codex_row("response_item", {"type": "function_call_output", "call_id": "call", "output": "Old output"}),
        codex_row("response_item", {"type": "message", "role": "assistant", "content": [plain("Codex reply")]}),
    ]

    def op_message(identifier, role, parts, **fields):
        return {
            "info": {"id": identifier, "sessionID": "open-fixture", "role": role, "time": {"created": STAMP_MS}, **fields},
            "parts": [{"id": identifier + str(index), "sessionID": "open-fixture", "messageID": identifier, **part}
                      for index, part in enumerate(parts)],
        }

    opencode = {
        "info": {"id": "open-fixture", "title": "OpenCode fixture", "time": {"created": STAMP_MS, "updated": STAMP_MS + 1000}},
        "messages": [
            op_message("ou", "user", [plain("OpenCode request"), {**plain("FORBIDDEN_SYNTHETIC"), "synthetic": True}]),
            op_message("oa", "assistant", [plain("OpenCode response"),
                       {"type": "tool", "callID": "open-call", "tool": "inspect",
                        "state": {"status": "running", "input": {"flag": False}}}], parentID="ou"),
        ],
    }
    jsonl = lambda rows: "\n".join(json.dumps(record) for record in rows)
    return {
        "claude": ("conversations.json", json.dumps(export, ensure_ascii=False)),
        "code": ("chat.jsonl", jsonl(claude_code)),
        "codex": ("rollout.jsonl", jsonl(codex)),
        "opencode": ("export.json", json.dumps(opencode)),
        "rollback": ("rollback.jsonl", jsonl(codex + [codex_row("event_msg", {"type": "thread_rolled_back"})])),
    }


def prepare(port, source, selection, mode="files"):
    receipt = begin(port, source, len(selection), mode)
    for name, contents in selection:
        assert send(port, receipt, name, contents) is None
    return bridge(port, "chat-import:preview", receipt)


def import_server(profile, package):
    if package:
        env = private_env(profile.parent / "package-runtime") | {"ANTIMATTER_STATE_DIR": str(profile)}
        return packaged_server(package, profile.parent, env)
    return serve(profile)


def padded_export(key, contents):
    padding = "Never import this padding 🧪" * 35000
    if key in ("code", "codex"):
        return contents + "\n" + json.dumps({"type": "fixture_padding", "private_padding": padding}, ensure_ascii=False)
    document = json.loads(contents)
    row = document[0] if isinstance(document, list) else document
    row["private_padding"] = padding
    return json.dumps(document, ensure_ascii=False)


def transfer(port, batch, name, source):
    expected = len(source.encode())
    offset = 0
    for index in range(0, len(source), 32768):
        piece = source[index:index + 32768]
        assert send_chunk(port, batch, name, expected, offset, piece) is None
        offset += len(piece.encode())
    assert offset == expected


def manual_transcripts(port):
    """Exercise the same preview and commit boundary as a file or folder selection."""
    def lines(rows):
        return "\n".join(json.dumps(row, ensure_ascii=False) for row in rows)

    def import_text(source, fmt, selection, turns, mode="files"):
        before = bridge(port, "conversations:load")
        preview = prepare(port, source, selection, mode)
        assert "HIDDEN_" not in json.dumps(preview)
        assert preview["fileCount"] == len(selection) and len(preview["candidates"]) == 1, preview
        candidate, = preview["candidates"]
        assert (candidate["source"], candidate["format"]) == (source, fmt)
        assert candidate["messageCount"] == len(turns) and candidate["toolCount"] == 0
        assert not candidate["alreadyImported"] and bridge(port, "conversations:load") == before
        receipt = commit(port, preview["batchId"], [candidate["id"]])
        imported, = receipt["importedThreadIds"]
        snapshot = bridge(port, "conversations:load")
        assert "HIDDEN_" not in json.dumps(snapshot)
        thread, = [item for item in snapshot["threads"] if item["id"] == imported]
        origin = thread["importedFrom"]
        assert (origin["source"], origin["format"]) == (source, fmt) and origin["externalId"]
        assert thread["accessMode"] == "ask" and thread["directory"] is None and "workspaceBinding" not in thread
        assert [(message["role"], message["content"]) for message in thread["messages"]] == turns
        assert all("tools" not in message["meta"] for message in thread["messages"])
        if fmt != "cursor-markdown":
            assert candidate["createdAt"] == thread["createdAt"] == STAMP_MS
            assert thread["updatedAt"] == STAMP_MS + 60000
        return thread, " ".join(preview["warnings"])

    later = "2026-09-26T12:01:00Z"
    cursor_id = "cea47a98-6018-4c88-a567-cba4f984ec18"
    question = {"role": "user", "timestamp": STAMP, "message": {"content": [
        {"type": "text", "text": "\u00a0<git_status>HIDDEN_GIT</git_status>\u2009<user_query>\nCount the petals.\n</user_query>\u3000"},
    ]}}
    cursor = lines([
        {"type": "metadata", "overview": "HIDDEN_OVERVIEW"},
        question,
        {"role": "user", "message": {"content": "<user_info>HIDDEN_INFO</user_info>"}},
        {"role": "user", "message": {"content": "HIDDEN_SYNTHETIC"}, "synthetic": True},
        {"role": "assistant", "timestamp": later, "message": {"content": [
            {"type": "text", "thought": True, "text": "HIDDEN_THOUGHT"},
            {"type": "text", "text": "<think>HIDDEN_PLAN</think>\nI count five."},
            {"type": "tool_use", "input": {"flower": "HIDDEN_INPUT"}},
            {"type": "text", "text": "[REDACTED]\n\nOne is folded."},
            {"type": "text", "text": "[REDACTED]-file"},
        ]}},
    ])
    thread, warnings = import_text("cursor", "cursor-jsonl", [(cursor_id.upper() + ".jsonl", cursor)],
                                   [("user", "Count the petals."), ("assistant", "I count five.\n\nOne is folded.\n\n[REDACTED]-file")])
    assert thread["importedFrom"]["externalId"] == cursor_id and "reasoning" in warnings

    markdown = "\r\n".join([
        "# Sundial notes", "_Exported on 9/26/2026 at 08:00 EDT from Cursor (4.0)_", "",
        "---", "**User**", "", "    noon", "", "---", "", "Keep that divider.", "",
        "---", "", "**Cursor**", "", "```md", "---", "**User**", "```", "Done.", "",
        "---", "**User**", "Thanks!", "",
    ])
    thread, warnings = import_text("cursor", "cursor-markdown", [("first.md", markdown), ("renamed.md", markdown)],
                                   [("user", "    noon\n\n---\n\nKeep that divider."),
                                    ("assistant", "```md\n---\n**User**\n```\nDone."), ("user", "Thanks!")])
    assert thread["title"] == "Sundial notes" and "duplicate" in warnings

    gravity = lines([
        {"type": "USER_INPUT", "source": "USER_EXPLICIT", "content": "Map the trail.", "created_at": STAMP},
        {"type": "USER_INPUT", "source": "SYSTEM", "content": "HIDDEN_SYSTEM"},
        {"type": "GENERIC", "source": "MODEL", "content": "HIDDEN_RESULT"},
        {"type": "PLANNER_RESPONSE", "source": "MODEL", "content": "Head east…", "created_at": later,
         "thinking": "HIDDEN_REASONING", "tool_calls": [{"args": "HIDDEN_ARGS"}], "truncated_fields": ["content"]},
    ])
    _, warnings = import_text("antigravity", "antigravity-jsonl", [("transcript.jsonl", gravity)],
                              [("user", "Map the trail."), ("assistant", "Head east…")], mode="folder")
    assert "shortened" in warnings

    header = {"sessionId": "garden-session", "projectHash": "HIDDEN_PROJECT", "startTime": STAMP, "lastUpdated": later}
    session = {**header, "memoryScratchpad": {"summary": "HIDDEN_SUMMARY"}, "messages": [
        {"id": "setup", "type": "user", "content": "\ufeff\u00a0<session_context>HIDDEN_SETUP</session_context>"},
        {"id": "blank", "type": "gemini", "content": "\u00a0\u2000\u3000"},
        {"id": "ask", "type": "user", "content": "HIDDEN_ORIGINAL", "displayContent": [
            {"text": "Which "}, {"text": "tree? "}, {"fileData": {"mimeType": "image/png", "fileUri": "HIDDEN_FILE"}}]},
        {"id": "reply", "type": "gemini", "content": [{"text": "HIDDEN_THOUGHT", "thought": True},
            {"functionCall": {"args": "HIDDEN_CALL"}}, {"text": "Cherry."}], "toolCalls": [{"result": "HIDDEN_OUTPUT"}]},
        {"id": "tool", "type": "user", "content": [{"functionResponse": {"response": "HIDDEN_RESULT"}}, {"text": "HIDDEN_EXTRA"}]},
        {"id": "more", "type": "user", "content": [{"text": "Where?", "functionResponse": None},
            {"text": "\u202f<hook_context>HIDDEN_HOOK</hook_context>"}]},
    ]}
    thread, _ = import_text("gemini", "gemini-session", [("orchard.json", json.dumps(session))], [
        ("user", "Which tree? [Imported image omitted — attachment data is not loaded.]"),
        ("assistant", "Cherry."), ("user", "Where?"),
    ])
    assert thread["importedFrom"]["externalId"] == header["sessionId"]
    journal = [
        {"$set": {**header, "sessionId": "route-session"}},
        {"id": "draft", "type": "user", "content": "HIDDEN_DRAFT"},
        {"$set": {"messages": [{"id": "one", "type": "user", "content": "How far?"},
                               {"id": "two", "type": "gemini", "content": "HIDDEN_OLD"}]}},
        {"id": "three", "type": "user", "content": "HIDDEN_REWIND"},
        {"id": "four", "type": "gemini", "content": "HIDDEN_BRANCH"},
        {"$rewindTo": "three"},
        {"id": "five", "type": "user", "content": "HIDDEN_BEFORE_PATCH"},
        {"id": "six", "type": "gemini", "content": "HIDDEN_REMOVED"},
        {"$patch": {"id": "five", "content": "In km.", "removeIds": ["six"], "orderIds": ["five", "two"],
                    "updates": [{"id": "two", "content": [{"text": "7 km."}], "toolCalls": [{"result": "HIDDEN_EDIT"}]}]}},
    ]
    thread, _ = import_text("gemini", "gemini-session", [("route.jsonl", lines(journal))],
                            [("user", "How far?"), ("user", "In km."), ("assistant", "7 km.")], mode="folder")
    assert thread["importedFrom"]["externalId"] == "route-session"

    before = bridge(port, "conversations:load")
    for source, bad in [
        ("cursor", [("ordinary.md", "# Memo\n\n**User**\nHIDDEN_NOT_AN_EXPORT"),
                    ("empty.md", "# Empty\n_Exported on Monday from Cursor_\n")]),
        ("antigravity", [("mixed.jsonl", gravity + "\n" + json.dumps(question)), ("broken.jsonl", gravity + '\n{"bad":')]),
        ("gemini", [("rewind.jsonl", lines(journal + [{"$rewindTo": 7}])),
                    ("patch.jsonl", lines(journal + [{"$patch": {"removeIds": "five"}}])),
                    ("mixed.jsonl", lines(journal + [{"$set": {"sessionId": "other"}}]))]),
        ("cursor", [("other.jsonl", gravity)]),
    ]:
        preview = prepare(port, source, bad)
        assert preview["candidates"] == [] and "HIDDEN_" not in json.dumps(preview)
        assert all(any(name in warning for warning in preview["warnings"]) for name, _ in bad), preview
        if bad[0][0] == "other.jsonl":
            assert "different source" in " ".join(preview["warnings"])
        bridge(port, "chat-import:discard", preview["batchId"])
    assert bridge(port, "conversations:load") == before

    # A shorter transcript with the same UUID, a renamed file and a different
    # serialization of an existing session must stay duplicates after restart.
    return [("cursor", cursor_id + ".jsonl", lines([question])),
            ("cursor", "copied.md", markdown), ("antigravity", "copy.jsonl", gravity),
            ("gemini", "route.json", json.dumps({**header, "sessionId": "route-session", "messages": session["messages"]}))]


def opencode_history(port):
    """Keep interrupted tool output local and exclude attachment payloads from every surface."""
    session = "open-historical-tools"

    def message(key, role, parts, **fields):
        return {
            "info": {"id": key, "sessionID": session, "role": role, "time": {"created": STAMP_MS}, **fields},
            "parts": [{"id": key + str(index), "sessionID": session, "messageID": key, **part}
                      for index, part in enumerate(parts)],
        }

    def tool(key, status, **fields):
        return {"type": "tool", "callID": key, "tool": "read_history",
                "state": {"status": status, "input": {}, **fields}}

    def media(mime):
        return {"type": "file", "mime": mime, "url": "HIDDEN_URL", "filename": "HIDDEN_NAME"}

    def document(*parts, **flags):
        return json.dumps({
            "info": {"id": session, "time": {"created": STAMP_MS, "updated": STAMP_MS + 1}},
            "messages": [
                message("u", "user", [{"type": "text", "text": "Historical media"}, media("image/png"),
                                      media("audio/wav"), media("application/octet-stream")]),
                message("a", "assistant", parts, parentID="u", **flags),
            ],
        })

    before = bridge(port, "conversations:load")
    bad = [
        document({"type": "text", "text": "HIDDEN_TEXT", "synthetic": "true"}),
        document({"type": "text", "text": "HIDDEN_SUMMARY"}, summary="true"),
        document({"type": "file", "mime": "image/png"}),
        document(tool("x", "error")),
        document(tool(" ", "running")),
        document(tool("x", "completed", output="HIDDEN_COMPACTED", time={"compacted": -1})),
        document(tool("x", "completed", output="bad attachment", attachments=[{"type": "file"}])),
        document(tool("x", "completed", output="too many", attachments=[{}] * 4001)),
    ]
    malformed = prepare(port, "opencode", [(f"bad-{i}.json", body) for i, body in enumerate(bad)])
    assert not malformed["candidates"] and "HIDDEN_" not in json.dumps(malformed), malformed
    assert all(any(f"bad-{i}.json" in warning for warning in malformed["warnings"]) for i in range(len(bad)))
    assert any("bounded array" in warning for warning in malformed["warnings"])
    bridge(port, "chat-import:discard", malformed["batchId"])
    body = document(
        {"type": "text", "text": "Partial reply"},
        tool("file", "completed", output="Tool answer", attachments=[media("image/png"), media("audio/wav")]),
        tool("interrupted", "error", error="Stopped", metadata={"interrupted": True, "output": "Partial line 🧪"}),
        tool("error", "error", error="Unrelated", metadata={"interrupted": False, "output": "HIDDEN_METADATA"}),
        tool("compact", "completed", output="HIDDEN_COMPACTED", time={"compacted": STAMP_MS}),
        error={"message": "HIDDEN_PROVIDER_ERROR"},
    )
    preview = prepare(port, "opencode", [("history.json", body)])
    assert bridge(port, "conversations:load") == before
    assert all(marker not in json.dumps(preview) for marker in ("HIDDEN_", "Partial line", "Tool answer"))
    candidate, = preview["candidates"]
    assert candidate["toolCount"] == 4
    receipt = commit(port, preview["batchId"], [candidate["id"]])
    saved = bridge(port, "conversations:load")
    thread, = [item for item in saved["threads"] if item["id"] in receipt["importedThreadIds"]]
    user, reply = thread["messages"]
    assert all(f"[Imported {kind} omitted" in user["content"] for kind in ("image", "audio", "file"))
    assert reply["meta"]["failed"] and reply["content"].startswith("Partial reply\n\n[Historical note")
    assert "Partial line" not in reply["content"] and "Tool answer" not in reply["content"]
    files, interrupted, error, compacted = reply["meta"]["tools"]
    assert files["status"] == "done" and files["result"].startswith("Tool answer\n")
    assert files["result"].count("[Imported tool attachment omitted") == 2
    assert interrupted["result"] == "Stopped\n[Historical partial output before interruption]\nPartial line 🧪"
    assert error["result"] == "Unrelated" and "compacted" in compacted["result"]
    assert all(item["status"] == "failed" and not item["awaitingApproval"] for item in (interrupted, error, compacted))
    assert "HIDDEN_" not in json.dumps(saved)
    return saved


def run_staged(profile, package):
    files = fixture()
    with import_server(profile, package) as port:
        initial = bridge(port, "conversations:load")
        rejected = begin(port, "codex")
        send_chunk(port, rejected, "oversized.jsonl", 32 * 1024 * 1024 + 1, 0, "{}", status=422)
        send_chunk(port, rejected, "huge-offset.jsonl", 16, 2**63 - 1, "{}", status=422)
        send_chunk(port, rejected, "wrong-offset.jsonl", 16, 1, "{}", status=422)
        assert send_chunk(port, rejected, "pending.jsonl", 20, 0, "{\"π") is None
        send_chunk(port, rejected, "pending.jsonl", 20, 3, ":", status=422)
        send_chunk(port, rejected, "other.jsonl", 20, 4, ":", status=422)
        send(port, rejected, "other.jsonl", "{}", status=422)
        bridge(port, "chat-import:preview", rejected, status=422)
        assert bridge(port, "conversations:load") == initial
        assert send(port, rejected, "pending.jsonl", "", "unreadable") is None
        preview = bridge(port, "chat-import:preview", rejected)
        assert not preview["candidates"] and "UTF-8" in preview["warnings"][0]
        bridge(port, "chat-import:discard", rejected)
        send_chunk(port, rejected, "pending.jsonl", 20, 4, ":", status=422)

        for source, key, format_ in [
            ("claude", "claude", "claude-export"), ("claude", "code", "claude-code"),
            ("codex", "codex", "codex-rollout"), ("opencode", "opencode", "opencode-export"),
        ]:
            name, original = files[key]
            padded = padded_export(key, original)
            assert len(padded.encode()) > 384 * 1024
            # Repeated large source files exercise a raw batch over the previous
            # 4 MiB limit with a single small, deduplicated conversation preview.
            count = 5 if key == "claude" else 1
            if count == 5:
                assert len(padded.encode()) * count > 4 * 1024 * 1024
            receipt = begin(port, source, count)
            for _ in range(count):
                transfer(port, receipt, name, padded)
            assert not any("Never import this padding" in path.read_text()
                           for path in profile.glob("*.json"))
            preview = bridge(port, "chat-import:preview", receipt)
            assert preview["fileCount"] == count
            if count == 5:
                assert any("duplicate" in warning for warning in preview["warnings"])
            candidate, = preview["candidates"]
            assert candidate["format"] == format_ and candidate["messageCount"] == 2
            saved = commit(port, receipt, [candidate["id"]])
            assert len(saved["importedThreadIds"]) == 1
            duplicate = prepare(port, source, [(name, original)])
            assert duplicate["candidates"][0]["alreadyImported"]
            assert commit(port, duplicate["batchId"], [duplicate["candidates"][0]["id"]])["skipped"] == 1

        saved = bridge(port, "conversations:load")
        assert len(saved["threads"]) == 4
        assert "Never import this padding" not in json.dumps(saved)
        duplicates = manual_transcripts(port)
        saved = bridge(port, "conversations:load")
        assert len(saved["threads"]) == 9 and "HIDDEN_" not in (profile / "conversations.json").read_text()
        saved = opencode_history(port)
        assert "HIDDEN_" not in (profile / "conversations.json").read_text()
    with import_server(profile, package) as port:
        assert bridge(port, "conversations:load") == saved
        for source, name, contents in duplicates:
            preview = prepare(port, source, [(name, contents)])
            candidate, = preview["candidates"]
            assert candidate["alreadyImported"]
            assert commit(port, preview["batchId"], [candidate["id"]]) == {"importedThreadIds": [], "skipped": 1}
        assert bridge(port, "conversations:load") == saved


def run_normalized_capacity(profile, package):
    def preview(port, source, filename, content):
        batch = begin(port, source)
        expected = len(content.encode())
        offset = 0
        for index in range(0, len(content), 65536):
            piece = content[index:index + 65536]
            extended_bridge(port, "chat-import:chunk", {
                "batchId": batch, "filename": filename, "bytes": expected, "offset": offset, "contents": piece,
            }, timeout=40)
            offset += len(piece.encode())
        return extended_bridge(port, "chat-import:preview", batch, timeout=40)

    def selection(reviewed):
        row, = reviewed["candidates"]
        return {
            "batchId": reviewed["batchId"], "ids": [row["id"]], "projectId": "inbox",
        }

    def export(identifier, content):
        return json.dumps([{"uuid": identifier, "name": identifier, "chat_messages": [
            {"sender": "human", "text": content},
        ]}], ensure_ascii=False)

    prefix = "Large saved text. λ"
    contents = prefix + "a" * (16 * MIB - len(prefix) - 1) + "!"
    too_wide = contents[:-1] + "🧪"
    assert len(contents.encode("utf-16-le")) // 2 == 16 * MIB
    assert len(too_wide.encode("utf-16-le")) // 2 == 16 * MIB + 1
    expected_digest = sha256(contents.encode()).digest()
    args = '{"sample":"' + "x" * (MIB + 1000) + '"}'
    result = "Recorded fixture output " + "y" * (MIB + 1500)

    with import_server(profile, package) as port:
        initial = extended_bridge(port, "conversations:load", timeout=40)
        rejected = preview(port, "claude", "too-wide.json", export("Too wide", too_wide))
        assert rejected["candidates"] == [] and "UTF-16" in rejected["warnings"][0]
        assert extended_bridge(port, "conversations:load", timeout=40) == initial
        bridge(port, "chat-import:discard", rejected["batchId"])

        reviewed = preview(port, "claude", "exact-message.json", export("Exact message", contents))
        assert reviewed["candidates"][0]["messageCount"] == 1 and "Large saved text." not in json.dumps(reviewed)
        assert extended_bridge(port, "conversations:load", timeout=40) == initial
        imported, = extended_bridge(port, "chat-import:commit", selection(reviewed), timeout=40)["importedThreadIds"]

        rows = [{"type": "session_meta", "payload": {"id": "many-raw-records"}}]
        rows.extend({"type": "ignored_fixture"} for _ in range(4100))
        rows.extend([
            {"type": "response_item", "payload": {"type": "function_call", "call_id": "historical", "name": "record", "arguments": args}},
            {"type": "response_item", "payload": {"type": "function_call_output", "call_id": "historical", "output": result}},
        ])
        codex = preview(port, "codex", "many-records.jsonl", "\n".join(json.dumps(row) for row in rows))
        assert codex["candidates"][0]["messageCount"] == 1 and codex["candidates"][0]["toolCount"] == 1
        tool_thread, = extended_bridge(port, "chat-import:commit", selection(codex), timeout=40)["importedThreadIds"]
        store = profile / "conversations.json"
        before = sha256(store.read_bytes()).digest()

        no_room = preview(port, "claude", "no-room.json", export("No room", "z" * (7 * MIB)))
        assert no_room["candidates"][0]["messageCount"] == 1
        # A 7 MiB addition fits the preview, then fails the actual snapshot cap.
        status, refused = request(port, "POST", "/api/bridge", timeout=40, headers={
            "Origin": f"http://{HOST}:{port}", "Content-Type": "application/json",
        }, body=json.dumps({"channel": "chat-import:commit", "args": [selection(no_room)]}))
        assert status == 422 and "exceeds 24 MiB" in json.loads(refused)["error"]
        assert sha256(store.read_bytes()).digest() == before
        assert extended_bridge(port, "chat-import:preview", no_room["batchId"], timeout=40) == no_room
        bridge(port, "chat-import:discard", no_room["batchId"])

    with import_server(profile, package) as port:
        reopened = extended_bridge(port, "conversations:load", timeout=40)
        large, tool = reopened["threads"]
        assert large["id"] == imported and tool["id"] == tool_thread
        restored, = large["messages"]
        assert sha256(restored["content"].encode()).digest() == expected_digest
        historic, = tool["messages"][0]["meta"]["tools"]
        assert historic["args"] == args and historic["result"] == result
        assert historic["status"] == "done" and not historic["awaitingApproval"]
        assert sha256(store.read_bytes()).digest() == before


def run(profile, package=None):
    files = fixture()
    with import_server(profile, package) as port:
        initial = bridge(port, "conversations:save", {
            "version": 1, "activeThreadId": "existing",
            "threads": [{"id": "existing", "title": "Keep this", "createdAt": 1, "messages": []}],
            "pinned": [{"id": "pin-fixture", "threadId": "existing", "messageId": "m1", "createdAt": 1}],
            "drafts": {"existing": {"text": "Keep this draft 🧪", "attachments": []}},
        })
        begin(port, "invalid", status=422)
        begin(port, "claude", headers={"Origin": "https://invalid.example"}, status=403)
        receipt = begin(port, "claude")
        bridge(port, "chat-import:preview", receipt, status=422)
        send(port, receipt, "/tmp/source.json", "", status=422)
        assert send(port, receipt, *files["claude"]) is None
        commit(port, receipt, ["unsealed"], status=422)
        preview = bridge(port, "chat-import:preview", receipt)
        assert preview["batchId"] == receipt and preview["fileCount"] == 1
        assert preview["expiresAt"] > STAMP_MS
        row = preview["candidates"][0]
        assert row["title"] == "Fixture export" and row["createdAt"] == STAMP_MS
        assert row["messageCount"] == 2 and row["toolCount"] == 1 and not row["alreadyImported"]
        assert bridge(port, "conversations:load") == initial
        commit(port, receipt, [row["id"], row["id"]], status=422)
        commit(port, receipt, [row["id"]], "missing", status=422)
        commit(port, receipt, ["foreign-candidate"], status=422)
        assert bridge(port, "conversations:load") == initial
        imported = commit(port, receipt, [row["id"]], "@ungrouped")
        assert imported["skipped"] == 0 and len(imported["importedThreadIds"]) == 1
        commit(port, receipt, [row["id"]], status=422)
        assert bridge(port, "chat-import:discard", receipt) is None

        duplicate = prepare(port, "claude", [files["claude"], files["claude"]])
        assert len(duplicate["candidates"]) == 1 and duplicate["candidates"][0]["alreadyImported"]
        assert any("duplicate" in note for note in duplicate["warnings"])
        assert commit(port, duplicate["batchId"], [duplicate["candidates"][0]["id"]]) == {
            "importedThreadIds": [], "skipped": 1,
        }

        missing = prepare(port, "codex", [files["claude"], files["rollback"], ("bad.jsonl", "{\n")], "files")
        assert not missing["candidates"], missing
        for expected in ("different source", "rollback", "Invalid JSON"):
            assert any(expected in warning for warning in missing["warnings"]), missing
        bridge(port, "chat-import:discard", missing["batchId"])
        bridge(port, "chat-import:preview", missing["batchId"], status=422)

        for source, key, format_, messages in [
            ("claude", "code", "claude-code", 2),
            ("codex", "codex", "codex-rollout", 2),
            ("opencode", "opencode", "opencode-export", 2),
        ]:
            next_batch = prepare(port, source, [files[key]], "folder")
            candidate = next_batch["candidates"][0]
            assert candidate["format"] == format_ and candidate["messageCount"] == messages
            assert len(commit(port, next_batch["batchId"], [candidate["id"]])["importedThreadIds"]) == 1

        too_big = begin(port, "codex")
        assert send(port, too_big, "large.jsonl", "", "oversized") is None
        skipped = bridge(port, "chat-import:preview", too_big)
        assert skipped["candidates"] == [] and "32 MiB" in skipped["warnings"][0]
        bridge(port, "chat-import:discard", too_big)

        snapshot = bridge(port, "conversations:load")
        assert snapshot["activeThreadId"] == "existing"
        assert snapshot["threads"][0] == initial["threads"][0]
        assert snapshot["pinned"] == initial["pinned"] and snapshot["drafts"] == initial["drafts"]
        assert len(snapshot["threads"]) == 5
        first, code, codex, opencode = snapshot["threads"][1:]
        assert first["projectId"] == "@ungrouped" and first["directory"] is None
        assert first["importedFrom"]["externalId"] == "claude-stable"
        claude_tool = first["messages"][1]["meta"]["tools"][0]
        assert claude_tool["status"] == "done" and claude_tool["result"] == "Historical result"
        assert claude_tool["awaitingApproval"] is False and claude_tool["contentOffset"] == 7
        assert "Imported image omitted" in first["messages"][1]["content"]
        assert code["messages"][1]["content"] == "Current Code branch"
        assert codex["messages"][0]["content"] == "Codex text"
        assert codex["messages"][1]["meta"]["tools"][0]["result"] == "Old output"
        assert opencode["messages"][1]["meta"]["tools"][0]["status"] == "failed"
        assert "FORBIDDEN_" not in json.dumps(snapshot)
        assert all(thread["directory"] is None and "workspaceBinding" not in thread for thread in snapshot["threads"][1:])

        draft = "  Unsent v55 draft, with π and a newline.\nKeep this literally.  "
        def pin(identifier, message, snippet, thread="legacy-antimatter"):
            return {"id": identifier, "threadId": thread, "messageId": message, "snippet": snippet,
                    "sourceName": "v55 Provider 🧪", "createdAt": STAMP_MS + 65}

        original = {"version": 2, "threads": [{
            "id": "legacy-antimatter", "title": "Fixture from v55", "createdAt": STAMP_MS, "updatedAt": STAMP_MS + 42,
            "pinnedAt": STAMP_MS + 58,
            "projectId": "FORBIDDEN_PROJECT", "providerId": "FORBIDDEN_PROVIDER", "accessMode": "full",
            "directory": "/FORBIDDEN_DIRECTORY", "workspaceBinding": {"canonicalPath": "/FORBIDDEN_DIRECTORY"},
            "messages": [{"id": "old-system", "role": "system", "content": "FORBIDDEN_SYSTEM"},
                         {"id": "old-user", "role": "user", "content": "Text from my v55 workspace", "meta": {"createdAt": STAMP_MS + 12},
                          "attachments": [{"content": "FORBIDDEN_ATTACHMENT"}]},
                         {"id": "old-reply-β", "role": "assistant", "content": "A historical reply", "meta": {
                             "createdAt": STAMP_MS + 42, "tools": [{"args": "FORBIDDEN_TOOL", "status": "running"},
                                 {"toolName": "read_file", "callId": "old-call", "activityId": "old-activity",
                                  "status": "done", "args": '{"path":"notes-π.txt"}', "result": "Saved tool output 🧪",
                                  "contentOffset": 4, "approvalId": "FORBIDDEN_APPROVAL", "awaitingApproval": True}]}},
                         {"id": "duplicate", "role": "assistant", "content": "Visible but ambiguous"},
                         {"id": "duplicate", "role": "system", "content": "FORBIDDEN_DUPLICATE"},
                         {"id": "copy-one", "role": "assistant", "content": "Unpinned copy one"},
                         {"id": "copy-two", "role": "assistant", "content": "Unpinned copy two"},
                         {"id": "copy-three", "role": "assistant", "content": "Unpinned copy three"},
                         {"role": "assistant", "content": "", "meta": {"tools": [
                             {"toolName": "write_file", "status": "denied", "contentOffset": -42, "args": "{}"},
                         ]}},
                         {"id": "old-empty", "role": "user", "content": ""}],
        }, {"id": "legacy-draft-only", "title": "Unsent conversation", "messages": []},
           {"id": "legacy-unselected", "title": "Unselected legacy conversation", "pinnedAt": STAMP_MS,
            "messages": [{"id": "old-reply-β", "role": "assistant", "content": "FORBIDDEN_UNSELECTED_MESSAGE"}]}],
            "pinned": [pin("pin-fixture", "old-user", " v55 pinned question π "),
                       pin("reply-pin", "old-reply-β", "Pinned v55 reply"),
                       pin("hidden-pin", "old-system", "FORBIDDEN_HIDDEN_PIN"),
                       pin("duplicate-message-pin", "duplicate", "FORBIDDEN_DUPLICATE_PIN"),
                       pin("empty-pin", "old-empty", "FORBIDDEN_EMPTY_PIN"),
                       pin("missing-pin", "missing", "FORBIDDEN_DANGLING_PIN"),
                       pin("excluded-pin", "old-reply-β", "FORBIDDEN_UNSELECTED_PIN", "legacy-unselected"),
                       pin("same-pin-id", "copy-one", "FORBIDDEN_REPEATED_PIN_ID"),
                       pin("same-pin-id", "copy-two", "FORBIDDEN_REPEATED_PIN_ID"),
                       pin("copy-pin-one", "copy-three", "FORBIDDEN_REPEATED_TARGET"),
                       pin("copy-pin-two", "copy-three", "FORBIDDEN_REPEATED_TARGET"),
                       {"snippet": "FORBIDDEN_PIN"}],
            "drafts": {"legacy-antimatter": {"text": draft, "attachments": [{"content": "FORBIDDEN_DRAFT_ATTACHMENT"}]},
                       "legacy-draft-only": {"text": "Draft-only text"},
                       "legacy-unselected": {"text": "FORBIDDEN_UNSELECTED"},
                       "missing": {"text": "FORBIDDEN_UNMATCHED"}},
            "remoteEffects": {"marker": "FORBIDDEN_EFFECT"}}
        legacy = ("conversations.json", json.dumps(original))
        begin(port, "antimatter", mode="folder", status=422)
        unexpected = prepare(port, "codex", [legacy])
        assert not unexpected["candidates"] and "different source" in " ".join(unexpected["warnings"])
        bridge(port, "chat-import:discard", unexpected["batchId"])
        restored = prepare(port, "antimatter", [legacy])
        candidate, draft_candidate, excluded = restored["candidates"]
        assert candidate["format"] == "antimatter-snapshot" and candidate["createdAt"] == STAMP_MS
        assert candidate["title"] == "Fixture from v55" and candidate["messageCount"] == 7 and candidate["toolCount"] == 2
        assert candidate["pinned"] and candidate["hasTextDraft"] and candidate["messagePinCount"] == 2
        assert draft_candidate["messageCount"] == 0 and draft_candidate["hasTextDraft"] and "pinned" not in draft_candidate
        assert excluded["pinned"] and excluded["hasTextDraft"] and excluded["messagePinCount"] == 1
        assert draft not in json.dumps(restored)
        assert "Pinned v55 reply" not in json.dumps(restored) and "FORBIDDEN_" not in json.dumps(restored)
        assert bridge(port, "conversations:load") == snapshot
        commit(port, restored["batchId"], [candidate["id"], "foreign-preview-candidate"], "@ungrouped", status=422)
        assert bridge(port, "conversations:load") == snapshot
        saved, saved_draft = commit(port, restored["batchId"], [candidate["id"], draft_candidate["id"]],
                                    "@ungrouped")["importedThreadIds"]
        snapshot = bridge(port, "conversations:load")
        imported_legacy = next(thread for thread in snapshot["threads"] if thread["id"] == saved)
        assert imported_legacy["projectId"] == "@ungrouped" and imported_legacy["accessMode"] == "ask"
        assert imported_legacy["directory"] is None and "workspaceBinding" not in imported_legacy
        assert imported_legacy["importedFrom"]["externalId"] == "legacy-antimatter"
        assert imported_legacy["pinnedAt"] == STAMP_MS + 58
        assert imported_legacy["messages"][0]["meta"]["createdAt"] == STAMP_MS + 12
        assert [message["content"] for message in imported_legacy["messages"]] == [
            "Text from my v55 workspace", "A historical reply", "Visible but ambiguous",
            "Unpinned copy one", "Unpinned copy two", "Unpinned copy three", "",
        ]
        tool, = imported_legacy["messages"][1]["meta"]["tools"]
        assert tool["toolName"] == "read_file" and tool["status"] == "done" and tool["contentOffset"] == 4
        assert tool["args"] == '{"path":"notes-π.txt"}' and tool["result"] == "Saved tool output 🧪"
        assert tool["awaitingApproval"] is False and "approvalId" not in tool and tool["callId"] != "old-call"
        tool, = imported_legacy["messages"][-1]["meta"]["tools"]
        assert tool["status"] == "denied" and tool["contentOffset"] == 0 and tool["result"] == ""
        imported_empty = next(thread for thread in snapshot["threads"] if thread["id"] == saved_draft)
        assert imported_empty["messages"] == [] and "pinnedAt" not in imported_empty
        assert snapshot["activeThreadId"] == initial["activeThreadId"]
        assert snapshot["pinned"][0:1] == initial["pinned"]
        copied_pins = snapshot["pinned"][1:]
        assert len(copied_pins) == 2 and len({item["id"] for item in snapshot["pinned"]}) == 3
        assert {item["threadId"] for item in copied_pins} == {saved}
        assert [item["messageId"] for item in copied_pins] == [message["id"] for message in imported_legacy["messages"][:2]]
        assert all(item["id"] not in ("pin-fixture", "reply-pin") for item in copied_pins)
        assert [item["snippet"] for item in copied_pins] == [" v55 pinned question π ", "Pinned v55 reply"]
        assert all(item["sourceName"] == "v55 Provider 🧪" and item["createdAt"] == STAMP_MS + 65 for item in copied_pins)
        assert all(message["id"] not in ("old-user", "old-reply-β") for message in imported_legacy["messages"])
        assert snapshot["drafts"] == initial["drafts"] | {
            saved: {"text": draft, "attachments": []}, saved_draft: {"text": "Draft-only text", "attachments": []},
        }
        assert "FORBIDDEN_" not in json.dumps(snapshot)
        original["version"] = 1
        original["drafts"]["legacy-antimatter"]["text"] = "Do not overwrite the existing draft."
        previous = prepare(port, "antimatter", [("second-copy.json", json.dumps(original))])
        assert previous["candidates"][0]["alreadyImported"]
        assert commit(port, previous["batchId"], [previous["candidates"][0]["id"]])["skipped"] == 1
        assert bridge(port, "conversations:load") == snapshot

    with import_server(profile, package) as port:
        assert bridge(port, "conversations:load") == snapshot


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--package", type=Path, help="Test a relocated standalone ELF bundle.")
    parser.add_argument("--normalized-capacity", action="store_true", help="Also verify imports near the persisted history limit.")
    options = parser.parse_args()
    package = options.package.resolve() if options.package else None
    with tempfile.TemporaryDirectory(prefix="antimatter-chat-imports-") as directory:
        run(Path(directory) / "profile", package)
    with tempfile.TemporaryDirectory(prefix="antimatter-staged-chat-imports-") as directory:
        run_staged(Path(directory) / "profile", package)
    print("Chat Import bridge, staged large files, and persisted historical transcripts passed")
    if options.normalized_capacity:
        with tempfile.TemporaryDirectory(prefix="antimatter-chat-history-limit-") as directory:
            run_normalized_capacity(Path(directory) / "profile", package)
        print("Large message and tool text survived restart; over-cap import preserved the complete store.")
