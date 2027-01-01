# ADR 0022 — Preserve conversation selection and order on delayed saves

## Problem

On startup the renderer restores the selected conversation, falling back
to the first retained row. The store versions both choices independently
of each thread's contents. A delayed checkpoint that listed only the old
chat moved it ahead of a newly created chat and selected it again. Omitting
the selection still changed the order. A selection-only patch could switch
the chat without changing any row.

## Decision

When the submitted store revision is older, start with the stored rows in
their saved order. Apply each accepted update to its existing position.
Append admitted new rows in submitted order and enforce the 200-thread
limit on the combined list. Keep the saved active ID, including a null
selection, and check it against the resulting rows. Return compact receipts
in that same order.

Keep thread revision checks, remote deletion handling, drafts and message
bookmarks unchanged. Current saves may still reorder or select chats.
A patch without a store revision retains the existing current-save behavior.
Inline and staged saves use the same rule. No wire or storage format changes.

## Tradeoffs

An older view cannot tell whether a selection or reorder is still wanted.
A user can make that change against the current revision. New chats from a
delayed save remain available without taking focus. The temporary row list
is bounded. It also keeps the input snapshot intact for the subsequent
draft and bookmark checks.

## Verification

Run the packaged server tests in disposable profiles.

```sh
python3 -B tests/conversation_selection.py --package artifacts/current/linux
python3 -B tests/conversation_receipts.py --package artifacts/current/linux
python3 -B tests/conversation_drafts.py --package artifacts/current/linux
python3 -B tests/conversation_message_pins.py --package artifacts/current/linux
```

Create and select a second chat at revision 7. Replay a revision 5
checkpoint listing the first chat, then repeat with selection omitted,
selection alone, and an old selection with the current order. Each
independent replay should keep revision 7, the selected second chat,
the saved order, the file bytes and metadata. Reopen the server and
verify the same state. Also check an accepted rename with a new local
row, current reordering, a cleared selection and a full store.
