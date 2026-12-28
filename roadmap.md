# Antimatter Next qualification

The Djinn project is at **v1-rc.1**. The existing Linux package and update
metadata keep their application version. This integration does not publish
a release or change the daily installation.

## Build and comparison gates

- Keep the [modular bootstrap](docs/adr/0017-nil-source-units.md) and
  [public desktop build](docs/adr/0018-public-desktop-sdk.md) working together.
  Verify the pinned Linux build with a relocated server and WebView after
  any compiler, runtime or provider change. Repeat the signed A2E checks
  separately when updating the guest reader or the adapter sources.
- Follow [ADR 0015](docs/adr/0015-nilf-bootstrap.md) when refreshing Djinn.
  Keep file sizes and directory checks unambiguous in the application
  and the [shared Execute starter](https://github.com/exec-software/exec/pull/4).
  Verify SDK selection separately from the application preflight.
- Check the [Particle resume result](docs/adr/0003-particle-resume-result.md)
  against the public and development compilers when changing shared history.
  Run the named chat and default interrupted chat tests on both.
- Keep `setup.sh`, Djinn project inspection and the audited paired build working
  from the maintained starter sources. The bundled Djinn uses the local
  Execute starter snapshot of 2026-12-25, with project target dispatch,
  SDK discovery and source scanning adapted for the application.
- Keep the NIL process runner regression passing for both stream closure
  orders. This build exposed an SDK bug that could turn a fast packaging
  failure into a ten-minute wait. The fix retains separate stdout and
  stderr slots after either pipe reaches EOF.
- Review any change to a detected source expression or synthetic test fixture
  before updating its digest. The audit binds each group to its exact paths
  and matching bytes. Explicit file scans report the unfiltered findings.
- Require Anomalous ELF and program-descriptor admission, successful delivery,
  negative loader tests and a [matched desktop comparison](docs/a2e.md).
  Keep the packaged Linux release tests as the reference.
- Exercise signed functions without installing Linux NIL or WebView in the
  test runtime. Compare native URL, title and revision results with real
  Linux inputs and record both entry-point barriers independently.

## Assistant profiles

- Keep [first-run setup](docs/adr/0004-profile-assistant.md) consistent
  across the renderer, Linux host and signed A2E reader. Exercise upgrades,
  interrupted setup, named-profile isolation and the main Chat request
  alongside the existing context and specialist tests.

- Verify [Atoma Host](docs/adr/0016-atoma-host.md) on standalone Linux with
  one ordinary profile owner, paired TLS resume and a scheduled task.
  Keep desktop-only features and the browser bridge out of host mode.
  Native Anomalous service startup remains open.

## Connected chats

- Check [bounded conversation search](docs/adr/0007-connected-chat-search.md)
  in Lambda and classic. Keep filtering local and check direct links at
  tool dispatch, including revocation while a model response is in flight.

## Native Anomalous gates still open

- Qualify the experimental signed A2E1 Reliquary profile or migrate it to
  an accepted signed native encoding. Preserve the mainline ELF comparison
  and require admission of the actual signed bytes on every launch.
- Admit the full binary NIL server and desktop through an approved native
  program manifest and resource policy. The server already exceeds the
  uncompressed 16 MiB ANPG input limit. A2E currently transports LZ4 blocks.
- Preserve guest initialization of the v4 server and v3 desktop. Compare
  the five diagnostic exits, pattern validation and NILData replies against
  the release SDK. Preserve the separate Linux state and WebView probes
  and their four additional diagnostic matches. Verify the signed
  desktop and listener clock grants and separate server wall time.
  Keep the desktop smoke through setup and exit 0 working without the Linux
  NIL interpreter. The v5 probes list empty and populated download directories
  and reach the first durable write for the private settings store.
  The v11 comparison checks that write and the read-only restart,
  relay and engine discovery, an idle turn and one private HTTP request
  per launch. Keep the signed local limits and the additional Particle
  clock samples covered. Exercise repeated requests and renderer traffic before
  connecting the guest server to WebKit. Keep comparing `setup:get`,
  `surface:get`, `surface:open-layout` and `user:get` against the Linux
  server in the paired desktop probe.
  Verify the setup wizard and Lambda desktop separately from the page check.
  Exercise task-bound filesystem, process and network effects and show
  specific failures for unsupported services.
- Run the real renderer, input and workspace workflow in a booted Anomalous
  guest. Compare edit, save, exit and reopen against the Linux reference
  with the same application and asset identities. A hosted pass leaves this
  gate open.

## Conversation import

- Keep the [review and consent contract](docs/adr/0001-review-local-chat-imports.md)
  covered by the Linux picker and restart tests. The desktop can preview local
  Claude Code, Codex, Cursor, Antigravity and Gemini CLI transcripts.
- [OpenCode database preview](docs/adr/0002-read-only-opencode.md) uses the
  optional [NIL read-only SQLite driver](https://github.com/exec-software/exec-nilf/pull/95).
  Recheck both frontends and the desktop fixtures when the packaged SDK
  picks it up. Keep session JSON imports available on older runtimes.
