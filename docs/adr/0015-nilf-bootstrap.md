# ADR 0015 — Build Djinn from a recursive NIL Framework checkout

## Problem

The framework now pins its sources as submodules under `exec-nilf`. A
fresh checkout with a compiler and all the required library declarations
passed the initial checks, then failed to compile Djinn. The compiler at
`7666887` reported 20 ambiguous directory checks and seven ambiguous file
size calls. Both the path helper and the I/O library export a directory
check, and NILData also exports a size operation.

## Decision

Use the [qualified imports from PR #11](https://github.com/exec-software/exec-anomalous-reliquary-antimatter/pull/11)
for the directory helper and file size calls. Keep the bundled SDK and the existing
`exec-nil-framework` sibling ahead of `exec-nilf` in the automatic search.
An explicit `DJINN_SDK` remains authoritative. Keep the separate release
SDK, Web and WebView settings from [ADR 0005](0005-nil-repository-links.md).

## Tradeoffs

New source builds need the pinned submodules. A working Djinn compiler
does not demonstrate desktop SDK compatibility. The split framework
revision lacks versioned file operations and the minimum-window-size
method used by the A2E WebView adapter.

## Verification

Run `python3 -B tests/sdk_preflight.py` for sibling selection, override
handling and missing API diagnostics. Follow the [SDK guide](../guide.md#sdk-prerequisites)
with a recursive checkout. Run `./setup.sh` and `.execute/djinn.an inspect`,
then [build and compare both packages](../a2e.md#build-the-pair) using the
matching application SDK. Confirm that both audit passes and the signed
guest and hosted comparisons complete.
