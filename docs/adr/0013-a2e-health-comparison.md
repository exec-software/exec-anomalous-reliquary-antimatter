# ADR 0013 — Compare the guest HTTP response with an independent Linux client

## Problem

The idle profile checks confirm the server can wait. They leave the
HTTP request parser, response writer and peer cleanup untested. The
desktop comparison uses a Linux-hosted server and cannot establish
that the guest server performs those operations.

## Decision

Add `health` and `health-reopen` to the independent server profiles.
Use the v10 signed probes and the same Linux edition, settings,
keyring-off environment and profile checks as the earlier scenarios.
Preserve the idle cases as separate controls.

For each launch create the Linux client socket in the server's private
network namespace. Receive one descriptor over a local Unix socket,
verify the sender and namespace, and connect after the matching ELF is
listening. Send the same fixed HTTP/1.1 `GET /healthz` with the selected
loopback port. Read through EOF under a deadline and a 1024-byte limit.
Check the trace for the listener, accepted peer, nonblocking mode,
TCP_NODELAY, peer readiness and a return to polling the listener alone.

Check the guest's ordered socket and clock replies independently.
Require exact request and response lengths and SHA-256 values, HTTP 200,
the default body, EOF and the guest's stop at the third wait. Preserve
the Linux observations under `linux_health`. Compare the restart with
its own first launch, allowing the ephemeral port and handles to change.

## Tradeoffs

This adds a Linux-specific control that requires namespace support,
descriptor passing and `strace`. It exercises one short request on
each launch. Larger transfers, persistent connections and renderer
traffic remain separate work. The desktop paired test continues to
run its server on the Linux NIL interpreter.

## Verification

Run `python3 -B tests/check_a2e_profiles.py -v`, then
`.execute/djinn.an build both` and `.execute/djinn.an build compare`.
Check all 19 server and four desktop rows. Expect `matches_linux_health`
on both health rows and the nested first launch. In the default profile
the entire 330-byte response must match, both clients must see EOF and
the guest must stop at `net.wait` line 369. Reopening the same settings
store must leave it unchanged. Repeat against the existing Linux build
with a Reliquary packaged from its own server and desktop programs.

Run `python3 -B tests/check_a2e_health.py artifacts/current/comparison.json`
on the comparison host. This replays the three recorded launches, then
alters service replies, clocks and Linux observations one at a time.
It also changes a recorded socket trace to exercise rejection of
incorrect readiness, peer identity, socket flags and cleanup. Live
process identity and wall-clock bounds are checked during the build.
