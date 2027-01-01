# ADR 0020 — Keep saved drafts when a delayed checkpoint arrives

## Problem

A conversation snapshot has a store revision and a revision for each
thread. Editing or clearing an unsent draft advances only the store.
A delayed WebView checkpoint could therefore pass the thread checks
and replace newer text or restore a cleared draft. Replaying a revision
3 checkpoint after a clear at revision 4 advanced the store to 5 while
the thread stayed at 2.

## Decision

Use the store revision to select the draft source in the shared Matrix
save handler. When the submitted revision is older, keep the entire
stored draft for each existing thread, including attachments. An absent
stored draft means it stays absent. A new local thread can still bring
its first draft if its submitted revision is zero or missing and its ID
is absent from the current store. Check those conditions before the host
assigns the new thread its first revision.

Continue to filter drafts by the reconciled live threads. Preserve the
existing rules for thread edits, remote deletions, pins and active selection.
Validate the submitted draft map even when it is stale. Apply the same
rule to inline and staged saves, including compact receipts. The file
generation and window checks on a staged commit still apply.

A draft-only replay that changes nothing returns the current revision
without replacing the file. The receipt contains no draft content.
Current checkpoints and legacy patches without a store revision retain
their existing behavior.

## Tradeoffs

A stale snapshot carries no per-draft base value. Even if the store advanced
for an unrelated reason, the host cannot prove that a conflicting draft
for an existing thread is newer. The stored draft wins. A caller with a
pending edit should reload and reconcile it before saving against the
current revision. A compact receipt alone does not identify which draft
was retained. The format and renderer stay unchanged for this comparison.

## Verification

Run the following against a fresh Linux package.

```sh
python3 -B tests/conversation_drafts.py --package artifacts/current/linux
python3 -B tests/conversation_receipts.py --package artifacts/current/linux
python3 -B tests/remote_readonly.py --package artifacts/current/linux
```

Check that stale saves preserve the file contents, inode and modification
time. Exercise a staged upload, an edit to a live row, a new local draft,
a retry after clearing, and a server restart. Compare the same delayed
requests through the standalone and hosted Linux launchers in separate
temporary profiles. Both should return the revision 4 receipt with thread
revision 2. A hosted replay exercises the application server independently
of the signed guest's allowed request sequence.
