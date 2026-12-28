# 0017 · Build Djinn from the modular NIL checkout

Proposed on 2026-12-28 for Antimatter, Lambda and Particle.

## Problem

The public NIL checkout now pins 21 repositories as submodules. A plain
clone leaves the compiler and standard library empty. After a recursive
clone, tools still searched for the previous sibling names. The public
compiler also diagnosed two ambiguous imports in the bundled Djinn source.
A successful Djinn build alone tells us little about the application SDK.

## Decision

Follow the framework's pinned gitlinks. Do not fetch a unit's branch tip
or initialize repositories during a build. Accept the shorter sibling
names while preserving explicitly selected SDKs, project dependencies and
the previous folder names. Resolve the browser, Linux and desktop paths
in one shell helper. An incomplete source checkout should identify the
missing standard library and print the submodule command.

Lambda checks the shorter SDK paths inside a desktop session after the
explicit setting and before the two older paths. A sessionless start keeps
the existing signed A2E relay probes. A health check alone has no need to
select an assistant. With no launcher session, wait until the first valid
non-health request before initializing setup under the profile lock.
The browser and desktop launchers still initialize setup before reporting
readiness. A windowless Atoma Host keeps its existing profile. No new
guest filesystem access is required.

Use the qualified directory and file size calls from [ADR 0006](0006-djinn-qualified-nil-imports.md).
Keep the established Djinn search order from [ADR 0015](0015-nilf-bootstrap.md).
The desktop and Particle prefer the shorter names for sibling checkouts.
Follow the [Execute starter's version selection](https://github.com/exec-software/exec/pull/4)
for installed Djinn packages. Use only the three-part release named by
the framework's `VERSION` file. Cached packages for other releases may
belong to a different compiler and standard library. Require an executable
interpreter alongside the compiler when selecting a bundle toolchain.
Otherwise the compiler can embed an unrelated interpreter from `PATH`.
Keep the Djinn and application SDK selections independent. The public
framework at `76668871` builds the driver and Particle. The desktop still
needs compatible standard library and Web sources for verified files,
processes, image inspection, bounded HTTPS and HTTP request limits.

## Tradeoffs

Supporting both directory conventions keeps existing checkouts usable.
When both are present, select a specific checkout with the documented
environment variables if the newer location is unsuitable. The application
preflight checks declarations. Only the package tests exercise runtime
behavior. A2E still needs the application SDK's matching pattern adapter.

## Verification

Follow [the public build steps](../guide.md#build-djinn-with-the-public-framework)
and run the following commands in the application checkout.

```sh
python3 -B tests/sdk_paths.py -v
python3 -B tests/sdk_preflight.py
python3 -B particle/tests/build_layout.py
./particle/scripts/build.sh
```

With only those public sources, confirm that the desktop preflight reports
missing APIs. Select the [application SDK](../guide.md#select-the-desktop-sdk)
and repeat the check. Build the package and run the relocated Linux and
Lambda tests with a disposable profile. Confirm that the configured SDK
wins over both sibling names and that an empty submodule produces recovery
instructions without changing the checkout.

Run `python3 -B tests/assistant_setup.py --package artifacts/current/linux`
and check both signed relay and health requests on first launch and restart.
