# ADR 0008 — Observe settings migration and restart in both Antimatter builds

## Problem

An empty Dimension store digest alone cannot demonstrate that a signed
server can migrate settings and read them in a second process. A test
that inspects only the final file also misses an unnecessary rewrite on
restart. Both cases need evidence from the unchanged Linux application.

## Decision

Compare two v6 server scenarios in isolated profiles. Use the existing
Linux ELF package as the reference and the same compiled server edition
in the signed Reliquary. Observe the Linux process's publications and
reads with inotify, verify its exclusive lock through procfs and compare
the final store with independently encoded expected bytes. Preserve the
empty and seeded catalog probes as controls.

For `settings-reopen`, require the first guest to publish both snapshots
and relinquish its handles. Check that a new guest opens the original
directories, acquires fresh handles and reads the migrated snapshot once
without publishing. Start a second Linux process against its own original
profile and check both the file and lock identities before and after it
runs. Retain both receipts and the Linux observations in the report.

The display comparison uses a separate short private Xauthority directory
for each Xvfb run. The test owns removal after the process group exits.
This keeps the wrapper's directory cleanup from masking the child status
and avoids Xvfb wrappers that split an authority path containing spaces.
Set the same short private runtime directory before launching D-Bus.
With a space in the original runtime path the provider failed during
teardown, even when the working directory and TMPDIR had simple names.
An unexpected exit remains a failure.

## Tradeoffs

The observer can lose the race to open the short-lived 70-byte inode.
It then records `initial_verified` as false and still requires both
publication events, two intervening reads and the exact final bytes.
The checks use Linux namespaces, procfs, inotify and disposable local
storage. They cover orderly restart with default settings. Arbitrary
profiles, recovery after power loss and a guest HTTP loop remain open.

Window readiness is a separate measurement. For these editions the
guest can complete up to 12 pending page checks followed by a ready
reply and window close within the 256-request budget. With 13 pending
checks, closing would require request 257. With 14 pending checks the
next sleep reaches the same limit. Reject a claimed success with more
than 256 service replies, even if the clock samples fit. Preserve failed
runs separately.

## Verification

From a disposable checkout with the dependencies in
[the comparison guide](../a2e.md), run the following commands.

```sh
.execute/djinn.an build both
.execute/djinn.an build compare
```

Check `artifacts/current/comparison.json` for 11 server and four desktop
scenarios with GUI checks enabled. In `linux_probes.server.scenarios`,
expect 59 service replies for `settings`, 48 for `settings-reopen` and
59 in its `first_launch`. The verified 176-byte digest must agree on all
three paths. Both guests reach the Lambda relay's entropy request.
The paired desktop still uses the Linux NIL interpreter for its server.
To check display cleanup, run the window harness from a directory with
spaces and verify successful and nonzero exits, including exit 5.
