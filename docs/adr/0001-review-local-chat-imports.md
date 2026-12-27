# 0001 · Review local chat imports before saving

Proposed for the Linux desktop on 2026-12-27.

## Problem

People moving between assistants need their visible conversations. A session
folder can also hold private settings, hidden instructions, tool output and
abandoned edits. Access to the renderer must never imply permission to search
a home directory. A stale window must lose its authority.

## Decision

Keep one Matrix preview and commit service for the Lambda and classic
interfaces. The browser can submit files selected in its picker. On the
desktop the server derives a fixed list of locations for a supported source
without inspecting them. A separate, modal NIL WebView shows the exact list.
It starts on Cancel. The host binds the response to the live main window,
one receipt and a three-minute deadline. The server consumes that decision
once before enumerating recognized layouts with verified directory handles.

Prefer the newest 200 files within 32 MiB per file and 64 MiB per batch.
The existing 24 MiB history limit applies. The user selects conversations
and a destination in a 15-minute preview. Match duplicates on source, format
and external identity. Keep existing conversations and workspace grants intact.

Cursor and Antigravity contribute visible text. Gemini journals contribute
the surviving branch after checkpoints, edits and rewinds. Skip structured
reasoning, tool arguments, results and injected context in these formats.
Never load attachment URLs or replay imported commands. Keep OpenCode's
explicit export route available on hosts without a read-only SQLite provider.

## Tradeoffs

Review takes an extra step compared with a bulk import. It lets the user
notice private conversations or an unexpected source before committing.
Fixed layouts can miss unusual installs. Manual selection remains available.
Cursor can mix reasoning and prose in a single text block, so prefer its
Markdown export when the distinction matters. No parser can reliably
separate all private details from ordinary conversation text.

## Verification

Build with `.execute/djinn.an build linux`. Set `bundle` to the resulting
Linux directory. Run on a test machine with Node 22, Chromium, Openbox,
Xvfb, xdotool, xsel and a private D-Bus session.

```sh
python3 tests/chat_imports.py --package "$bundle" --normalized-capacity
python3 tests/sidebar_v55_migration.py --package "$bundle" --browser "$chrome"
dbus-run-session -- xvfb-run -a python3 tests/desktop_legacy_tool_history.py --package "$bundle" --window-manager "$openbox" --exports
dbus-run-session -- xvfb-run -a python3 tests/desktop_chat_defaults.py --package "$bundle" --window-manager "$openbox"
```

The fixtures isolate HOME and verify cancellation, ownership, ignored links,
hidden context, rewinds, capacity limits, duplicate detection and persistence
across restart. No personal transcript is needed.
