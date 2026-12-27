# 0003 · Match the title returned by Particle resume

Proposed for the Particle terminal on 2026-12-27.

## Problem

Opening a shared chat returns its title on success. Matching `Result.Ok`
without its payload compiled on the development toolchain. The public
Matrix compiler rejected the same command because the pattern was missing
one value. This stopped the entire terminal build.

## Decision

Match the successful result with `Result.Ok holding _`. The session has
already been loaded. Continue into the existing surface and keep the title
out of immediate terminal output. Continue reporting errors before
returning a failing status.

## Tradeoffs

The pattern now records the expected payload count explicitly. A future
change in that count needs a matching edit at the call site. This keeps
the return type and compiler checks intact and requires no SDK pin change.

## Verification

Run the Particle suite with the public and development toolchains.
The shared-history test opens a named desktop chat and resumes the default
interrupted chat. It uses disposable state and a local provider fixture.

```sh
python3 -I particle/tests/run_tests.py \
  --compiler "$NIL_FRAMEWORK/build/bin/nilcompiler" \
  --nilstd "$NIL_FRAMEWORK/nilstd/src" --nilshell "$NIL_SHELL/src"
```
