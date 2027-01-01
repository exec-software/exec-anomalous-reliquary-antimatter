# ADR 0021 — Keep message bookmarks across delayed saves

## Problem

A whole conversation pin is part of its thread as `pinnedAt`. A message
bookmark belongs to the separate `pinned` array in the conversation store.
Adding a bookmark advances the store revision without advancing the thread.
A delayed revision 3 checkpoint with an empty list could therefore remove
a bookmark saved at revision 4 and publish an unwanted revision 5. The
reverse replay could restore a bookmark the user had removed.

## Decision

Use the same store revision boundary as drafts in ADR 0020. For a stale
checkpoint, take message pins for existing conversations from the current
store. Keep their order and contents. A missing bookmark stays missing.
The thread reconciliation step retains existing conversations during a
stale save. A remotely deleted conversation is absent from that set.

Share the list of new local threads with draft selection. A submitted row
must be absent from the current store and have zero or no thread revision.
Append only those rows' submitted bookmarks, in submitted order, after the
stored pins. Unpinning uses a global pin ID and toggling uses a thread and
message pair. Ignore additions with missing or conflicting identities so
a later unpin cannot remove two entries.

Keep ordinary replacement and filtering for a current save. Validate the
submitted list shape even on stale saves. Use the shared save handler for
inline and staged checkpoints, without changing compact receipts, imports,
the renderer or whole-thread pinning.

## Tradeoffs

A stale list cannot distinguish an intentional change to an existing
bookmark from a delayed copy. A caller must reconcile pending changes
against a current snapshot before resubmitting. Tracking collisions adds
work only when merging new local conversations into an older checkpoint.
The on-disk format and runtime grants stay the same.

## Verification

Run these checks against a newly built Linux package.

```sh
python3 -B tests/conversation_message_pins.py --package artifacts/current/linux
python3 -B tests/conversation_drafts.py --package artifacts/current/linux
python3 -B tests/conversation_receipts.py --package artifacts/current/linux
```

Replay the revision 3 save on separate standalone and hosted profiles after
adding the bookmark at revision 4. Both receipts should report store
revision 4 and thread revision 2. Compare the saved bytes before and after
the replay and again after restart. Check that an explicit current save
can still change the bookmarks.
