# ADR 0010 — Compare optional engine discovery with the Linux ELF

## Problem

The original relay probe uses automatic keyring discovery. The disposable
Linux test disables it and supplies a tool search path. The guest cannot
follow the same startup branch until both settings agree.

## Decision

Keep the two relay cases as controls and compare two new v8 engine cases
against a fresh Linux process and a second process on its original profile.
Use the signed server edition with the same keyring-off setting and
`/usr/bin:/bin` path. Require the signed matcher and the existing listener
grant. The app code and the Linux launcher remain unchanged.

Observe the actual Linux metadata requests after the relay draw. Require
the three absent Beholdd candidates, absent versioned config, no-follow
manifest open failure, missing example and Vulkan settings, then the Git
and gh executable checks and absent image and audio settings. Match the
effective-user checks independently and enforce the order of fallback
candidates. Record only the expected paths, flags and results. The guest
must return the SDK's error for the missing manifest and no content digest.
The restart must keep the original runtime and settings identities.

## Tradeoffs

These tests require Linux tracing support and an absent system Beholdd.
Different Git and gh installations can add a second candidate per tool.
The comparison never executes either binary. It observes the Linux
listener through the first poll but only compares the shared startup
operations. The guest stops while converting the default audio duration.
The paired desktop still runs the server on the Linux NIL interpreter.

## Verification

Use `.execute/djinn.an build both` followed by `.execute/djinn.an build compare`.
In the comparison report check `engine` and `engine-reopen` under
`linux_probes.server.scenarios`. Expect `matches_linux_engine`,
`matches_linux_relay` and `matches_linux_settings`, nine missing paths
and a no-follow manifest open. Check the restart's nested `first_launch`,
the unchanged 176-byte snapshot and the blocked `convert.try_to_f64`
at line 33. The original relay probes must still stop at the keyring call.
