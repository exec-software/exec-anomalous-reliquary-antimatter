# ADR 0009 — Observe relay startup on the unchanged Linux ELF

## Problem

The guest could reopen migrated settings, but the test ended before the
relay's random draw and runtime directory checks. An application log or
a successful editor launch would leave that intermediate behavior unknown.

## Decision

Require the signed v7 fixtures and matching SDK pattern helper for the
paired build. Keep the v6 settings tests as independent controls. Run
the same programs in isolated profiles with private network namespaces.
Observe the Linux process using `strace -D` so the socket and lock checks
still apply to the interpreter's PID. Trace only `getrandom`,
`newfstatat` and `poll`. Raw random calls expose sizes and flags without
printing returned bytes. Decode quoted paths inside the test, retain only
the expected virtual names and remove the temporary trace.

Require three successful blocking draws of 24, 16 and 8 bytes, two
checks on the private runtime directory and the four missing paths in
order. Verify the Linux poll descriptor against the listening socket.
Restart each side on its own original profile. Verify the unchanged
store, lock and runtime directory identities on that side. Inode numbers
and random bytes need not agree between the two independent profiles.

Independently compute the three full matches with Python byte patterns
and compare the complete SDK status and capture vectors. Reject any
change to the order or service arguments reported by the guest.

## Tradeoffs

The observer depends on Linux syscall formatting, procfs and permission
to trace a child. A missing observer fails the comparison. Trace timing
can change total runtime. The test compares operations and byte spans
without requiring equal elapsed time or final instruction counts.
Linux's test environment disables the keyring and reaches a 100 ms poll.
The guest leaves the setting absent and stops at the first keyring call.
The shared result covers startup through the observed lookups. The test
does not establish keyring or guest HTTP support. The paired desktop
continues to use the signed server edition on the Linux interpreter.

## Verification

Run `.execute/djinn.an build both` followed by
`.execute/djinn.an build compare` in a staged checkout. Inspect
`linux_probes.server.scenarios` in `artifacts/current/comparison.json`.
Both relay cases must report `matches_linux_settings` and
`matches_linux_relay`. Expect 70 services, then 59 on restart, six clock
samples each and no second publication. Check the nested `first_launch`
and compare the three match vectors with `[0]`, `[1,0,21,16,5]` and
`[1,0,4]`. The older settings cases still stop at `random.hex`.
