# ADR 0011 — Compare the first idle guest turn with the Linux ELF

## Problem

The engine fixture stops during audio duration validation. A listening
socket and an empty profile alone cannot establish that Antimatter
finished startup and returned to its event loop.

## Decision

Check the complete v9 movie policy independently in the package test.
Exercise both `movie` and `movie-reopen` with the same disposable
profile layout, keyring setting and tool paths used for engine discovery.
Keep the earlier fixtures and compare their original stops as well.

Inspect Linux filesystem calls for the three missing movie bindings,
two inspections of the private state directory, rooted checks of
`universes` and `node-agent` and three missing profile files. Observe
the same nonblocking listener across two 100 ms poll timeouts. Track
the descriptor through configuration and close. Reject readiness, a
different descriptor, a changed timeout or reordered observations.

Validate the guest path and order separately. Require a completed
`net.wait` and `net.next_ready` with zero results and six more clock
reads before the second wait is blocked. Compare first launch, the
restart and its nested first launch. Keep the settings, ownership,
catalog, relay and engine checks in each receipt.

## Tradeoffs

The comparison needs Linux tracing and an idle private loopback socket.
It checks the first turn and the request for the next one. Only Linux
completes the second wait. No client is accepted in this fixture. The
paired desktop still connects to the signed server on the Linux NIL VM.

## Verification

Run `.execute/djinn.an build both` then `.execute/djinn.an build compare`.
Under `linux_probes.server.scenarios`, check `movie` and `movie-reopen`
for `matches_linux_movie`, `matches_linux_profile`, an empty ready set
and `second_poll` in the Linux evidence. The second guest wait stops
at line 369. The restart should reuse the lock file and read the same
176 bytes without publishing a replacement. Recheck a separately
packaged daily ELF against its own two edition hashes.
