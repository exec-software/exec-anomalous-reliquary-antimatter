# ADR 0012 — Compare independent server profiles concurrently

## Problem

With the v9 movie fixtures the comparison starts 17 guest scenarios and
additional Linux processes for the four restart cases. On a busy build
host the serial comparison exceeded Djinn's ten-minute driver limit
during the movie control and left its child process alive.

## Decision

Use a pool of at most four workers, bounded by the process CPU affinity,
to execute the server scenarios. Each owns a separate temporary tree,
guest profile, Linux profile, children, trace and file watches. Keep
each first launch and its restart in the same worker. Collect results
in declaration order and check the deterministic journal counters
across scenarios only after joining the workers.

The Linux and hosted workspace checks still run sequentially. Keep
WebView comparisons outside the pool. Preserve the individual process
timeouts, all signatures and all assertions.

## Tradeoffs

The suite can run more interpreters simultaneously. CPU and memory
contention can still affect the launcher's readiness limit. A worker
failure propagates through the comparison after the remaining workers
clean up. The report no longer exposes partially checked server rows.

## Verification

Run `python3 -B tests/check_a2e_profiles.py -v` to exercise overlap,
ordering, cleanup and mismatched restart counters. Run
`.execute/djinn.an build both` then `.execute/djinn.an build compare`.
For the current v10 policy, verify all 19 server rows in declaration order and all four desktop
rows. Each restart must retain its own first launch and match the
standalone first launch before the journal draw. Compare the same pair
with `scripts/build-targets.sh compare` to run the driver directly
when measuring the outer timeout.
