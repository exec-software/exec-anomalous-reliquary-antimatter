# ADR 0023 — Keep the selected empty chat at startup

## Problem

The renderer removed empty chats during restoration before looking up the
saved selection. When the selected chat was empty, it fell back to a
different chat. The first automatic save then omitted the selected row
at the current store revision. The host interpreted that omission as a
deletion and could remove the chat's notes and other associated data.
A later refresh could put the row back at the end without restoring the
selection. Stale checkpoint handling cannot protect a current save.

The filter also treated a draft containing only attachments as empty,
even though the composer and restart snapshot retain such drafts.

## Decision

Pass the saved active thread ID into the renderer's restore filter.
Keep a matching row in its original position even when it has no messages.
Also keep any row with draft text or attachments, messages, a conversation
pin or a confirmed workspace. Continue filtering message bookmarks against
the retained rows. A missing selection cannot manufacture a conversation.

The existing automatic checkpoint and host deletion rules stay in place.
Both desktop surfaces use the same restoration path. No store migration,
new bridge request or SDK change is required.

## Tradeoffs

A selected blank chat now keeps its identity on restart. Inactive empty
placeholders still follow the existing cleanup rule, even if they have a
title. The renderer cannot infer additional state held outside the loaded
snapshot from a title alone.

## Verification

Run the following checks in the application checkout.

```sh
npm run build
node tests/conversation_restore.mjs
node tests/conversation_catalog.mjs
node --experimental-strip-types tests/conversation_checkpoint.mjs
```

In a disposable profile, save two chats with the empty chat selected and
first. Give the other chat a message, a pin and a draft. Launch the packaged
WebView and observe its initial automatic saves. Each request must retain
both IDs in the same order and select the empty chat. No receipt may report
deleted notes or advance the store revision. Check the stored bytes and file
metadata during the session and after close. Repeat with a message in both
chats and compare against the previous renderer.
