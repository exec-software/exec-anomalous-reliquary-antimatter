# ADR 0019 — Read the empty user profile from the signed server

## Problem

The first-run About you page requests `user:get`. A direct A2E call to
the signed server can return the setup defaults, but the old empty user
profile was a global initialized by `main`. The ordinary profile reader
also needs a state directory. A new-profile preview should need neither
a running server nor access to a saved profile.

## Decision

Use a zero-argument Matrix function in `antimatter.preferences` that
returns the existing JSON literal as text. Use it for the missing-file
fallback in both `profile-read` and the first profile edit. Keep the
normal bridge on the checked state reader, including its error handling.

A guest rendering a known fresh profile can call the signed server
symbol `antimatter__preferences__default_profile`. It takes no identity
or path and cannot return stored data. No service or grant changes.

## Tradeoffs

Both programs include the preferences module. Rebuild both together.
Earlier editions lack this symbol, so the direct-call regression is an
explicit option. If a saved profile might exist, the caller still needs
the ordinary state-aware read. A denied or failed read must stay an error.

## Verification

Build the [matched pair](../a2e.md#build-the-pair) and run

```sh
python3 -B tests/a2e_native.py artifacts/current --default-profile
```

The test verifies the signed function against a fresh Linux `user:get`,
applies a name-only edit and checks that the other defaults survive.
Linux must read the saved change while the signed function still returns
the empty profile. Both calls must match the archive and server digests.
