# ADR 0006 — Qualify shared names in Djinn

## Problem

Recent NIL compilers reject unqualified calls when multiple imports expose the
same function. The bundled Djinn starter imports both directory checks in six
modules and both `size` functions in its package graph. Fresh bootstrap stops
before it can install `djinn.an`.

## Decision

Use `djinn.paths::directory-exists` and `nil.std.io::size` at the affected
calls. These are the existing directory check and file size operations that
those calls expect. Keep the SDK discovery rules and dependency pins.

## Tradeoffs

Qualifying each call makes the selected operation visible and leaves the other
imports available. The bundled starter now carries a small patch to carry
forward when updating Djinn.

## Verification

Run `DJINN_SDK=/path/to/built-sdk ./setup.sh` with a compatible standard
library and inspect the project with `.execute/djinn.an inspect`.
