# ADR 0005 — Keep NIL repository links separate from SDK locations

Proposed for the [desktop setup](../../readme.md#run-the-linux-development-build)
and [Particle dependencies](../../particle/README.md).

## Decision

Use the `exec-nilf` repository names when directing developers to NIL
Framework, Web, WebView and Shell on GitHub. Keep the Djinn process
reference at `68c2b8e`. It documents the build tool's requirements,
which differ from the desktop's runtime requirements.

Existing sibling directories and environment overrides still select the
same local SDKs. The repository rename requires no changes to those paths.
