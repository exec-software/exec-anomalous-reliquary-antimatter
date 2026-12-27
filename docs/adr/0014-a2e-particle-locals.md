# ADR 0014 — Select the A2E local-variable budget for Particle

## Problem

With Particle history in the server loop, both guest event-loop probes
reached the 256-local limit while storing the result of `pump`. The first
readable client could connect but the guest could not finish its reply.
The new loop also reads the monotonic clock once more per turn.

## Decision

Request `--wide-locals` from the A2E packager for the paired build.
Require exactly 288 slots in both v11 event-loop policies. Keep v10 at
256 and reject mixed limits. Preserve the service list, event order,
readiness checks, deadlines and response comparisons.

The idle case now records 77 samples with its wait between zero-based
indices 40 and 41. The health exchange records 113. Check the earlier
v10 reference separately at 75 and 110 samples respectively.

## Tradeoffs

This requires an A2E build that understands v11. Checking the two
editions separately catches unexpected changes in how often the server
polls or reads the clock. Future event-loop changes may require new
measurements. No application change or extra network grant is needed.

## Verification

Run `python3 -B tests/a2e_catalog.py -v` and
`python3 -B tests/check_a2e_profiles.py -v`. Build both targets through
Djinn and run the comparison. Check first launch and restart for the
movie and health scenarios. Replay the report with
`python3 -B tests/check_a2e_health.py artifacts/current/comparison.json`.
Require the same complete HTTP response as Linux and a blocked third
wait after the one authorized exchange.
