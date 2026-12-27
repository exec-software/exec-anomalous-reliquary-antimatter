# 0002 · Review OpenCode sessions from a read-only snapshot

Proposed for the Linux desktop on 2026-12-27.

## Problem

OpenCode stores its history in a SQLite database. A file picker can import a
session export, but a direct preview needs a coherent view of messages and
parts even while OpenCode is running. Creating a missing database, opening
the writer or reading arbitrary user-selected SQL would exceed that purpose.

## Decision

Keep the [existing consent and preview flow](0001-review-local-chat-imports.md).
Offer discovery on the main desktop only when NIL advertises
[`sqlite-readonly`](https://github.com/exec-software/exec-nil-framework/pull/95).
This check runs without opening a user file. Show the exact XDG data path
in the native dialog. After approval, check the file and existing SQLite
sidecars for links and unexpected file types. Open once using the read-only
driver. Query only the supported schema and session, message and part
columns inside a single deferred transaction. Bind session IDs and page
limits. Close before returning a preview.

Prefer current rows over migrated copies with the same session ID. Combine
projected and inline content in order. Skip sessions with pending reverts.
Use the same import identity as a JSON export. Do not follow media links,
restore credentials or confer command or workspace permissions. Keep
supported tool records as inert local history. Flag partial and interrupted
results and keep raw tool details out of subsequent provider requests.

## Tradeoffs

SQLite can use locks and WAL sidecars. Copying only the main file can miss
committed data. A busy or unsupported database can require an explicit
export. Filesystem preflight cannot freeze a concurrently changing directory.

The newest 200 sessions are eligible. Limit source data to 8 MiB per record,
32 MiB per session and 64 MiB per batch. The shared 100,000-record limit
counts SQL message and part rows, inline content and user file references,
including hidden items. Check a 20-second scan budget between sessions and
pages. Each query has
a separate timeout. The existing importer caps messages and parts at 4,000
each per session. The 24 MiB saved-history limit still applies. Skip an
oversized session as a unit. Browsers and older runtimes keep manual imports.

## Verification

Build the renderer and Linux package using an interpreter with the optional
driver. Set `bundle` to the packaged Linux directory, and `openbox` to the
window manager executable.

```sh
npm run build
NIL_INTERPRETER="$interpreter" ANTIMATTER_RENDERER_DIR="$PWD/dist" .execute/djinn.an build linux
"$NIL_SDK/bin/nilcompiler" --no-bundle --emit-binary-nil -I "$NIL_STD" -I "$NIL_WEB_ROOT/src" -I backend -o build/opencode-budget.nil tests/opencode_budget.matrix
"$interpreter" --no-ai build/opencode-budget.nil
python3 tests/chat_imports.py --package "$bundle" --normalized-capacity
dbus-run-session -- xvfb-run -a -s "-screen 0 1440x1000x24" python3 tests/desktop_opencode_defaults.py --package "$bundle" --window-manager "$openbox"
dbus-run-session -- xvfb-run -a -s "-screen 0 1440x1000x24" python3 tests/desktop_chat_defaults.py --package "$bundle" --window-manager "$openbox"
```

Repeat the last test with an older runtime and `--expect-export-only`.
The synthetic fixtures cover
missing files, cancellation, ownership, links, views, an open WAL writer,
pagination, limits, mixed database versions, ignored profile data, historical
tools, duplicate exports and restart. No personal profile is required.
