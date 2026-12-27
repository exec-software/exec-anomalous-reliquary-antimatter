# Antimatter Next qualification

The Djinn project is at **v1-rc.1**. The existing Linux package and update
metadata keep their application version. This integration does not publish
a release or change the daily installation.

## Build and comparison gates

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

- Verify [Atoma Host](docs/adr/0006-atoma-host.md) on standalone Linux with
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
  and reach the first durable write for the private settings store. Verify
  that write, advance the guest server to accepting HTTP requests and
  connect it to WebKit. Keep comparing `setup:get`,
  `surface:get`, `surface:open-layout` and `user:get` against the Linux
  server in the paired desktop probe.
  Verify the setup wizard and Lambda desktop separately from the page check.
  Exercise task-bound filesystem, process and network effects and show
  specific failures for unsupported services.
- Run the real renderer, input and workspace workflow in a booted Anomalous
  guest. Compare edit, save, exit and reopen against the Linux reference
  with the same application and asset identities. A hosted pass leaves this
  gate open.
