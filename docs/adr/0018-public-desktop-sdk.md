# 0018 · Build the desktop with the public NIL components

Proposed on 2026-12-28 for Antimatter and Lambda.

## Problem

The modular bootstrap could build Djinn and Particle while the application
still depended on unpublished library and Web operations. The interpreter
also needed to preserve the types of arrays and choices in the full server.
Checking the source declarations alone did not exercise the loader or the
native provider.

## Decision

Build the application with the [coordinated framework](https://github.com/exec-software/exec-nilf/pull/111)
and [bounded Web routes](https://github.com/exec-software/exec-nilf-web/pull/6).
Keep the compiler, runtime, builder and standard library together.
The [build guide](../guide.md#select-the-desktop-sdk) records the exact
revisions and options. Use the matching provider and WebView source.
Require the public minimum-window-size operation at desktop preflight time.

Call the checked two-argument directory snapshot by its distinct name,
`directory_names_bounded`. Preserve all existing limits. Resolve text
suffixes and the provider session through their declaring modules. Keep
the empty account field list typed as an array of text. Package the source
unit's Unicode and QR notices or use the installed SDK's combined notice.

The A2E comparison checks the signed service inventory literally. For the
server wall clock only, a dedicated `TIME_NOW` opcode may fulfill the
`std_time.now` operation. Its count must be a positive integer within the
edition instruction limit. It adds no direct interop sites or service
families. Preserve every other target requirement, grant and probe budget.

The split standard library moved the durable settings write from line 609
to 611 of `io/file.ny`. Accept both reviewed declarations for v11. Require
the same function, operation and integer line in the empty and seeded
catalog probes. Older profiles retain their original location. This keeps
the comparison sensitive to a premature stop even when the process exits
with the expected status.

## Tradeoffs

The public source selection requires a recursive checkout and optional
host libraries. An older one-argument directory API remains available to
other consumers. A development SDK with only the old two-argument spelling
fails preflight. Select the matching sources explicitly when both are present.
A Linux desktop run does not qualify an Anomalous guest. The A2E host needs
a compatible edition reader and adapters built against the same SDK.

## Verification

Run the SDK preflight, the selector and inventory tests, and an audited
Linux build. Relocate the result before checking the HTTP assets, setup
persistence, workspace recovery and the WebKitGTK window.

```sh
./scripts/package-elf.sh --check-sdk
python3 -B tests/sdk_preflight.py
python3 -B tests/sdk_paths.py
python3 -B tests/a2e_catalog.py
python3 -B tests/check_a2e_profiles.py
.execute/djinn.an build linux
python3 -B tests/elf_package.py --package artifacts/current/linux --gui
python3 -B tests/assistant_setup.py --package artifacts/current/linux --group sessionless
```

With a matching flat SDK, pass its absolute path to
`python3 -B tests/lambda_desktop.py artifacts/current/linux --sdk "$ANTIMATTER_NIL_SDK"`.
For a compatible guest runtime, repeat the [paired build](../a2e.md#build-the-pair).
