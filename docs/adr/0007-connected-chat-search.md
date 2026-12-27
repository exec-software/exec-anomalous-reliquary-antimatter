# 0007 · Search the current chat and its direct connections

Proposed on 2026-12-27 for trusted desktop Chat.

## Problem

Listing connected chats and paging through transcripts is cumbersome when
the user remembers only a phrase. Merely sharing a working folder does not
authorize reading another conversation. A connection can also disappear
while the selected model prepares a request.

## Decision

Keep the two searches separate. The Connected chats panel filters the
eligible names and statuses already displayed in the desktop. It never
requests transcript text for a filter. A person chooses which chats to
connect.

Offer `search_chats` alongside the existing desktop Chat tools, including
in read-only mode. Validate the original workspace grant, reload the
current links, and resolve the source or one of its direct peers at call
time. Return the same refusal for an inaccessible target and a missing
one. A link to another peer does not extend the grant. The existing
restrictions on phone turns, specialist agents and unattended tasks apply.

Match literal text with Unicode case handling. List matching titles first,
then matching messages newest first within each chat. Return stable IDs
and one bounded excerpt per hit. Label all results as untrusted. Read only
user and assistant message text, never tool records, drafts, attachments,
reasoning or private guidance. Use the framework's bounded literal text
operations for control removal.

## Tradeoffs

Use the current saved conversation snapshot without maintaining a separate
index of private prose. Search at most 32 chats, 64 visible messages in
each and 256 in total. Inspect up to 8,192 UTF-16 units per message. Allow
128 units per query and 240 per excerpt. Default to 16 results and cap
at 32. A truncated result can miss older or longer content. A person can
narrow the query or ask to page through a particular connected chat.

## Verification

Run these from the repository root with the frontend dependencies and a
Linux package built with Djinn.

```sh
node tests/connected_chat_search.mjs
linux=artifacts/current/linux
python3 -B tests/chat_coordination.py --package "$linux"
python3 -B tests/chat_coordination_tools.py --package "$linux"
python3 -B tests/bot_chat.py --package "$linux"
```

Check both desktop surfaces, status filters, thread changes and saved
assistant names. Use the three loopback provider fixtures to verify
self-only and direct-peer results, unlinked and revoked targets, literal
and Unicode queries, bounded results and exclusion of hidden fields.
