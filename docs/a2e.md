# Comparing Antimatter Next on Linux and A2E

The Linux release is the reference. Each pair uses one build of the renderer,
server and desktop. Djinn writes a signed experimental Reliquary to
`artifacts/current/anomalous/antimatter-next.re`. The second package runs
its Anomalous x86-64 program loader on Linux. That loader reads and expands each edition through the ANPG program
ABI. A freestanding guest interpreter then checks the desktop URL using
the signed desktop code. Only a boolean true permits desktop startup.
The Linux NIL interpreter still runs both main programs. Both packages
use the same WebView and the same optional vendor payloads.

## Build the pair

Use an A2E development checkout that supports `a2e.linux.probe.v4` or
`a2e.linux.probe.v5`. It must contain `a2e/package.py`, `a2e/probe_hosted.py`,
`native/probe_webview.cpp`, `tests/verify_profile.sh` and
`tests/check_native.py`. A checkout without these files cannot assemble
the hosted edition. Use `.execute/djinn.an build linux` for the standalone
application in that environment. Signing material belongs outside this
repository. Do not commit locally generated keys, images or runtime traces.

Follow the [Linux dependency instructions](../readme.md#run-the-linux-development-build)
and install the locked renderer dependencies with `npm ci`. Keep sibling
checkouts of `exec-nil-framework` with a built compiler for Djinn,
`exec-anomalous-linux-a2eruntime` for packaging and `exec-anomalous` for
independent verification. Override their locations with `DJINN_SDK`,
`A2E_ROOT` and `ANOMALOUS_ROOT`. A2E needs x86-64 Linux, Python 3.10+ with `cryptography`, a C11
compiler, GNU binutils, OpenSSL development files, liblz4.so.1 and a Rust
compiler with edition 2024 support. The loopback checks in `build compare`
require Python 3.12+, Linux user and network namespaces, procfs, util-linux
`unshare` with `--keep-caps` and iproute2.

Run these commands in the application checkout.

```sh
./setup.sh
.execute/djinn.an inspect
.execute/djinn.an build both
.execute/djinn.an build compare
```

Djinn runs its audit before dispatching each target. With no target,
`build` selects `both`. The `linux` target only needs the regular release
prerequisites. The `anomalous` target builds fresh inputs and retains
only the hosted A2E bundle. Each successful build replaces the
`artifacts/current` link. Previous directories remain available.
`compare` tests the current pair without recompiling it.

The usual `scripts/package-elf.sh` overrides still apply. For local dependencies,
an ignored `build/djinn.paths` file can supply one absolute `NAME=/path` per
line with no shell quoting or expansion. Environment variables win. Use the
SDK and vendor keys listed in `scripts/build-targets.sh`. `NODE_BIN` and
`X11_TEST_BIN` are directories prepended to the command search path.
Keep workstation settings out of source control.

## Try both desktops

From the project root launch these in separate terminals.

```sh
artifacts/current/linux/antimatter
artifacts/current/anomalous/antimatter
```

The reference uses your usual profile and port 47155. If it is already open,
leave it running and use `ANTIMATTER_INSTANCE=reference` for an isolated Linux
copy. The A2E default instance is `a2e`, with its own profile and port 47156.
The window titles are **Antimatter** and **Antimatter — a2e**.
Explicit instance names, ports and state directories override the defaults.
Avoid sharing a writable profile between running instances. The A2E build is
portable and omits the Linux installer, updater and uninstaller.

Use `--serve` for the local browser or `--smoke` to check desktop startup
and exit. To see which program bytes crossed the ABI, use

```sh
A2E_TRACE="$PWD/artifacts/delivery.jsonl" artifacts/current/anomalous/antimatter --smoke
```

## Inspect and launch the signed application

Keep the A2E tools and Linux dependencies together. The application itself
is the movable `.re` file. From the project root run

```sh
cd artifacts/current/anomalous
./a2e inspect antimatter-next.re
./a2e run antimatter-next.re
./a2e unpack antimatter-next.re /tmp/antimatter-inspection-new
```

Choose a new directory for each unpack. The manifest, native guest, server,
desktop and renderer are verified before use. An unpacked tree is for
inspection only. The runtime reads the original signed file at each launch.
The launcher defaults to the neighboring `antimatter-next.re` and does not
fall back to loose editions.

This is the experimental A2E1 profile. It has no production publisher or
Covenant installation claim. The default local Ed25519 private key stays
in the A2E checkout's ignored `build/signing/development.key`. To supply an
existing owner-only raw 32-byte development key set `A2E_SIGNING_KEY` before
building. The corresponding public key is installed in the trusted runtime's
`libexec/reliquary.pub`. An image cannot choose a new key at launch.

## Run signed functions directly

From the A2E directory, run the original compiled symbols without starting
the server, Linux NIL VM or WebView. Supply printable ASCII arguments.
The instance and arguments share the ANPG launch block with the role and
symbol. Together they must fit in 191 bytes including NUL terminators.

```sh
./a2e call antimatter-next.re desktop antimatter__about_host__trusted_desktop_address http://127.0.0.1:47156/
ANTIMATTER_INSTANCE=trial ./a2e call antimatter-next.re desktop antimatter__desktop__main_window_title
./a2e call antimatter-next.re server antimatter__workspace__valid_revision 0123456789abcdef0123456789abcdef0123456789abcdef0123456789abcdef
```

Results include the signed image and NIL edition digests, the returned
value, ANPG reads and execution counts. For `main`, the receipt also
includes the number of initialized globals and validated patterns and the
captured stdout.

## Compare real entry points

`exec` runs the role's compiled `main` through the guest interpreter.
It prints the program's captured output and passes through its exit code.
With no server configuration or desktop arguments, the real application
reports a usage or configuration error and exits 2. For a JSON receipt
of the same execution use `call` with the symbol `main`.

```sh
./a2e exec antimatter-next.re desktop
./a2e exec antimatter-next.re server
ANTIMATTER_PORT=0 ./a2e exec antimatter-next.re server
./a2e call antimatter-next.re server main
```

For direct entry, the launch block also carries the port, renderer and state
directories and folder exchange from their `ANTIMATTER_` environment variables.
These use the same argument budget. Both global initializers now complete.
A configured server stops at `file.exists`. A configured desktop stops at
`webview.v1.configure`. The current edition-read grant permits neither
effect. These calls return an A2E diagnostic and exit 1. For the complete
hosted UI use `./a2e run antimatter-next.re`.

## Probe state and WebView startup

From the A2E bundle, explicitly select a temporary Linux service fixture.
The paired build uses the matching NIL SDK source tree and a C++17
compiler for the WebView adapter. The guest runs the signed program's
own entry point. The `desktop paired` scenario also launches a Linux
NIL interpreter for the server.

```sh
./a2e probe antimatter-next.re server shared
./a2e probe antimatter-next.re server busy
./a2e probe antimatter-next.re server occupied
./a2e probe antimatter-next.re server fresh
./a2e probe antimatter-next.re server private
./a2e probe antimatter-next.re server listener
./a2e probe antimatter-next.re server startup
env -u DISPLAY -u WAYLAND_DISPLAY ./a2e probe antimatter-next.re desktop window
env -u WAYLAND_DISPLAY dbus-run-session -- xvfb-run -a ./a2e probe antimatter-next.re desktop window
env -u WAYLAND_DISPLAY dbus-run-session -- xvfb-run -a ./a2e probe antimatter-next.re desktop smoke
env -u WAYLAND_DISPLAY dbus-run-session -- xvfb-run -a ./a2e probe antimatter-next.re desktop paired
```

The first three fixtures match Linux's rejection of nonprivate state,
lock contention and a real loopback bind collision. The headless case
matches Linux's GTK error. For these four cases the CLI returns 0 and
records the program's exit in `value`.

Fresh and private state acquire the lock, sample wall time and reach
`net.listen`. Under Xvfb the desktop creates a hidden 1200 × 800 WebView,
reads the ANPG monotonic clock, processes the provider's Ready event,
sets its minimum size and reaches `webview.v1.navigate`. These three
cases return 1 with a JSON `blocked` location.

The following scenarios use separate private networks with loopback only.
`server listener` registers a real nonblocking listening socket for reads.
It then initializes update settings and stops at `random.hex`, before
accepting a connection. The test observes the same listening state in the
packaged Linux interpreter using a separate network namespace.

`server startup` permits one 24-byte random draw. Its receipt records
only the byte count. The server checks for a Git executable, verifies
the disposable state directory and creates its private download folder.
It stops at `file.list_verified_rooted_directory`.

The v5 runtime adds two catalog scenarios. Run them in the same bundle.

```sh
./a2e probe antimatter-next.re server catalog
./a2e probe antimatter-next.re server catalog-seeded
```

The first directory is empty. The second contains a directory and a small file
with fixed modification times. The comparison checks both listings against Linux,
then verifies the journal's byte count, the private settings lock and the
checksum operation for an empty settings store. No random bytes belong in
the report. The guest stops at `file.write_bytes_durable` before it can
accept HTTP requests. These two probes also return 1 with a blocked location.

`desktop smoke` runs the signed desktop through navigation, renderer setup,
window close and exit 0. A Linux HTTP controller serves verified renderer
bytes and only the `setup:get` bridge call. It uses the signed server's
`antimatter__setup__default_setup` function for that fresh-state response.
The comparison checks the served hashes, operation IDs, real WebView
events and page-check retries. It compares the setup value, desktop output
and exit with a fresh Linux server and desktop. Other renderer requests
are refused. The controller removes its private profile on exit.

`desktop paired` instead connects the guest desktop to the matching
server edition running on Linux. The comparison checks the interpreter,
server and renderer hashes and compares four fresh-profile responses
with Linux. These are `setup:get`, `surface:get`, `surface:open-layout`
and `user:get`. The request credentials and disposable profile stay
inside the test. The guest drives the WebView and exits after its page
check succeeds.

## Read the comparison

`artifacts/current/comparison.json` records both launch paths, the verified artifact and key hashes, and ANPG read receipts. The test
relocates the bundles, serves their renderer, checks UTF-8 edits, file mode
and revision, shuts down, reopens the saved workspace and checks exact bytes.
It also runs a WebView smoke under Xvfb and D-Bus. Set `A2E_GUI=0` to explicitly
skip the display-dependent checks. The headless comparison still runs.

The `native_functions` section checks desktop URLs, titles and server
revision validation against the live Linux renderer and workspace. The
Linux bridge rejects the bad token, saves a valid edit and restores the
original bytes. The native calls check the token format. They perform
no file writes. The five `entry_checks` compare stdout, stderr and exit
status of both programs against the packaged Linux interpreter. The
`entry_probes` record each configured program's first ungranted service.
The separate `linux_probes` section records the disposable scenarios,
including ordered replies and matches against the unchanged Linux build.
Only the hosted path runs the full editor workflow. Ordinary launches
and the original server probes keep only `edition_read`. The listener,
startup, catalog and desktop probes use separate signed descriptors with `clock_read`.
Their committed samples are in `anpg.monotonic_ms`. The Linux server fixture supplies
wall time after locking and records it in the `std_time.now` reply.

The verified projection’s `a2e.json` identifies the loader, SDK binaries,
renderer, raw and packed programs and statically encoded service calls. Those
calls identify areas to exercise. The comparison checks each probe's declared
operations against the static list and rejects unexpected grants or limits.
Run `python3 tests/a2e_catalog.py` for the isolated policy and receipt tests.
See [open qualification work](../roadmap.md) for the remaining native boundaries.


## Check the two windows together

With `dbus-run-session`, `xvfb-run` and `xdotool` on the command search path,
run `python3 tests/a2e_windows.py`. Both applications run on one private X11
display under the same temporary home with fresh ports. The test requires
both window titles at once, observes delivery and the native URL check, completes
setup on Linux and checks that A2E still shows its own setup.

For a visual comparison, install the GTK 3 Python introspection bindings
and choose a new PNG path. The test also writes a JSON file with the
same basename. It refuses to replace existing files.

```sh
python3 tests/a2e_windows.py --capture /tmp/antimatter-pair.png
```

The test places the two 1200 × 800 windows on a private Xvfb display,
reads both in one frame, then compares the RGB pixels inside the windows.
It excludes the labels above them. The report includes the verified
Reliquary digest, pixel counts, both frame hashes and the largest channel
difference. The clock and other live content can change between paints,
so the counts are diagnostic. The right-hand window uses the hosted UI.

To compare the freestanding guest desktop with the Linux reference, run

```sh
python3 tests/a2e_windows.py --guest-smoke --capture /tmp/antimatter-guest.png
python3 tests/a2e_windows.py --guest-paired --capture /tmp/antimatter-paired.png
```

This records the last visible smoke frame before the guest closes and
writes the matching `.receipt.json` beside the PNG and pixel report.
The Linux reference has had time to settle. The guest closes as soon as
its page check succeeds. The capture shows what each application actually
displayed at that instant. A successful setup read does not establish
visual parity. The setup-only controller declines `surface:get`, which
makes the renderer choose classic mode. A fresh Linux profile chooses
Lambda and then reads `surface:open-layout`. The setup wizard also needs
`user:get`. The paired capture exercises these calls with the Linux
server. Run the runtime's `tests/check_renderer_bridge.py` with the pair
directory and `--next "$PWD"` from this checkout to compare the limited
controller separately. Keep captures and their receipts outside Git.

## Maintaining the build tool

The starter sources live under `.execute/djinn/code`. Re-run `./setup.sh`
after updating the build SDK. Djinn embeds its own interpreter, while the app
keeps the release SDK selected by the Linux packager. An older NIL VM could
time out on a finished build if stdout closed before stderr. The regression
in the framework's `tests/tools/process_pipe_order.matrix` exercises both
closure orders. Use the fixed VM to rebuild Djinn if that test fails.
