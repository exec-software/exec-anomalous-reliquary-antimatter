# Antimatter for Anomalous user and developer guide

Start with the [project overview and renderer build](../readme.md).
Run commands from the repository root unless a section specifies a different
directory. Some features depend on a compatible desktop build, an installed
model provider or an additional SDK.

## In this guide

- [Choose your assistant](#choose-your-assistant) · [Choose the desktop](#choose-the-desktop) · [Check desktop Chat](#check-desktop-chat)
- [Run Atoma Host on Linux](#run-atoma-host-on-linux)
- [Standalone Linux package](#run-the-standalone-elf-build) · [Linux development build](#run-the-linux-development-build) · [Hosted A2E](a2e.md)
- [NIL projects](#work-with-nil-projects-and-files) · [Rust and C++](#work-with-rust-and-c-in-code) · [Workspace review](#review-a-local-workspace) · [Terminal](#open-a-terminal)
- [Source files on the Board](#arrange-source-files-on-the-board) · [Goetic boards](#work-on-a-goetic-board)
- [Browse public models](#browse-and-download-public-models) · [Connect a model](#connect-a-model)
- [Whiteboards](#use-a-conversation-whiteboard) · [Private notes](#keep-private-chat-notes) · [Project conversations](#connect-chats-in-one-project)
- [Port status](#port-status)

## Choose your assistant

New profiles start with **Atoma**. Change the name and working style during
setup or under **Settings → General → Your assistant**. Chat, the workbench
and the editor use that name. If you quit during setup, the wizard resumes
with your saved choices. Existing profiles keep their assistant.

Your selected model receives the name and style in main Chat requests.
Keep sensitive details out of the working style. To use Chat without an
identity prompt, set the name to **Antimatter** and clear the style.
Specialist agents keep their own roles.

## Choose the desktop

New and existing profiles without a saved choice open **Lambda**. In the
Core toolbar, open **Settings → Interface → Switch to the classic interface**.
To return, open **Settings → General → Desktop interface → Switch to Lambda**.
The change takes effect in the same window. Unsent drafts and active turns
stay with their conversations. In browser mode, `/?surface=legacy` or
`/?surface=lambda` overrides the saved choice for one launch.

In Lambda, press **Ctrl+O** to open Launcher. Under **Antimatter Next**,
choose **Chat** to keep the transcript and composer together or **Focus**
to read just the transcript. Press **Ctrl+Shift+K** and choose **Desk**
to return to the full workspace. Switching views keeps your unsent draft.
When a reply finishes, **Insert into draft** appends it to your message for
review. Use the close button beside the offer to dismiss it.

![Lambda launcher with Antimatter Next expanded to show the Desk, Chat and Focus layouts](screenshots/lambda.png)

Press **Ctrl+Shift+F** to show the focused card full screen. **Escape**
cancels a conversation rename first, then leaves full screen. **Ctrl+Z**
and **Ctrl+Shift+Z** undo and redo text edits while typing. Outside an
editor, they undo and redo changes to the desk.

Each profile remembers the interface and up to 900 KiB of Lambda arrangements
and preferences. The first profile to open an older state directory inherits
its desktop settings. The original files remain available for rollback.
If another window has edited the same arrangement, reload to use the saved
version. See [Dimension integration](dimension.md) for the package
and storage details. Media selected for a background is stored separately.
The desktop relay uses the private user runtime directory.
Review Matrix card source before choosing **Run**. Programs execute locally
with your account's access. Set `ANTIMATTER_NIL_SDK` to the absolute path
of an SDK containing `nilcompiler`, `nilinterpreter` and `nilstd` to enable Run.

For an independent test desktop, run
`ANTIMATTER_INSTANCE=preview ./antimatter-next/antimatter`. This gives it
a separate profile, window title and stable local port. Names use 1–32
ASCII letters, digits or hyphens and must start with a letter or digit.
The managed installation reserves `install`. Explicit `ANTIMATTER_STATE_DIR`
and `ANTIMATTER_PORT` take precedence. Choose another port if two names collide.

### What this build supports

- Code Graph is opt-in. The first interactive Chat turn with tools enabled
  prepares a private store in the confirmed workspace. The Matrix and Ny
  scanner reads source files on the first graph query and leaves the original
  application's indexes alone. Large projects can report partial results.
  Named exports, wildcard re-exports and namespace aliases resolve across
  files. A local declaration takes precedence over wildcard exports. If
  different modules supply the same name, Code Graph leaves it unresolved.
  The first query after upgrading rebuilds the previous index. Searches
  follow at most 64 export links per name and use no TypeScript type checker.
  Removing a managed index also removes graph access for that workspace.
  Turn Code Graph off and on again to allow indexing there.
- Nib Engine discovers workspaces, runs declared jobs and collects diagnostics
  within confirmed roots. The Chat tools are read-only.
- Chat shows prompt progress before the first output when a compatible
  llama.cpp or Beholdd server reports it. Ready tokens include the cached
  prefix. HAG and native Beholdd keep their own request formats.
- 3D Studio supports document editing, asset transfers, history and Chat
  edits, including custom shader source and uniforms. Open Studio to let
  Chat inspect the local model stack before opening a document. Unlock a
  mesh in the inspector to edit it. Setup updates the storage totals and
  license list when the optional texture pass changes. This build has no
  installer or inference runner for local 3D generation.
- The [Particle terminal client](../particle/README.md) shares chat history
  with the primary desktop. Named profiles and hosted A2E sessions stay
  separate.

### Continue desktop Chat from Particle

Build Particle in its own directory and keep the primary desktop open.
Use `particle chats` to list chats and `particle resume <id>` to continue
one. The terminal uses its configured model. Check `particle doctor` before
sending a sensitive conversation. Only the visible user and assistant text
goes into the resumed prompt. Tools, attachments, private drafts and
workspace permissions stay on the desktop.

If two clients edit the same chat, Particle keeps the unsaved reply in
the terminal. Use `/sync` to retry or `/save <path>` to export the text.
For a one-off prompt that stays outside shared history, use `particle ask`.

Run the real terminal and desktop against a local model fixture with
`dbus-run-session -- xvfb-run -a python3 tests/particle_history.py --package artifacts/current/linux --particle particle/build/particle`.
Use `python3 tests/particle_large_turn.py --package artifacts/current/linux`
to check the 8 MiB body limit. With the disposable keyring dependencies
installed, `python3 tests/particle_remote.py --package artifacts/current/linux`
also checks active phone turns and project visibility.

Run `python3 tests/lambda_desktop.py /path/to/antimatter-next --sdk /path/to/sdk --chrome /path/to/chrome`
to check interface changes, draft and stream continuity, profile persistence,
the local relay, Matrix card execution and the title bar at a narrow width.
For a package without Node.js, add `--node /path/to/node` with a Node.js 22
executable. The test uses disposable profiles and a loopback inference fixture.

### Check desktop Chat

These tests use a packaged Linux desktop, temporary profiles and local
providers. The paired tests also need a disposable D-Bus session and a
keyring. The browser tests use Chromium and Node 22.

```sh
bundle=/path/to/antimatter-next
python3 tests/conversation_receipts.py --package "$bundle"
python3 tests/code_graph_chat.py --package "$bundle" --paired
python3 tests/model_studio_chat.py --package "$bundle"
python3 tests/remote_desktop_view.py --package "$bundle"
python3 tests/remote_desktop_view.py --package "$bundle" --surface legacy
```

The remote desktop checks use actual pointer clicks to queue and cancel
guidance, deliver a second note, stop the turn and reopen the conversation.
They check the reply text in the transcript after reloading either interface.

## Compare Linux and Anomalous through A2E

[Build a matched pair with Djinn](a2e.md) and run the same workspace
and desktop checks on each. A2E runs the signed server and desktop entry
points through initialization and compares their diagnostic exits against
Linux. Disposable Linux probes exercise private state, real lock contention
and WebView navigation through the guest. The paired probe runs the signed
guest desktop with a Linux-hosted server. Normal hosted sessions use the
Linux NIL interpreter for both programs after a guest check of the URL.

## Run the standalone ELF build

Extract the Linux x86-64 archive and run its `antimatter` launcher. The bundle
contains the ELF NIL interpreter, the NIL project initializer, the two compiled
NIL programs, the native WebView provider, and the renderer. It runs from any
directory with the bundle’s files together. Node.js and the NIL compiler are
build dependencies.

```sh
tar -xzf antimatter-next-linux-x86_64.tar.gz
./antimatter-next/antimatter
```

To install the extracted bundle for your user, run `./antimatter-next/install`.
The installer adds **Antimatter Next** to the application menu and installs an
`antimatter-next` command in `${XDG_BIN_HOME:-$HOME/.local/bin}`. Run the same
command from a newer bundle to update it.

To uninstall, quit Antimatter Next and run `antimatter-next --uninstall` or
`./antimatter-next/install --uninstall` from an extracted bundle that includes the
uninstaller. It removes verified releases and the managed menu and command
entries. Your profile, workspaces, and models are preserved.

In the installed desktop, open **Settings → Updates** and choose a trusted
local or mounted release folder. Antimatter reads the folder's
`execute.buildd/latest-v2` manifest in `latest.json`. Its release must list
`Antimatter-Next-<version>-linux-x86_64.tar.gz` and its SHA-256. If the release
lists verified notes, Settings displays them before installation. Choose
**Install** and **Restart now**, or enable automatic updates to check and
restart when work is idle.

The tested host is Ubuntu 24.04 x86-64. Install the system runtime libraries
and CA certificates before launching the desktop. Recursive workspace removal
requires Linux 5.6 or later for mount-safe path resolution.

```sh
sudo apt install libstdc++6 libssl3t64 libsecret-1-0 libyaml-0-2 libicu74 zlib1g ca-certificates libgtk-4-1 libwebkitgtk-6.0-4 \
  libxcb-composite0 libxcb-render0 libxcb-res0 libxcb-shape0
```

Run `./antimatter-next/antimatter --serve` to use it in a local browser at
`http://127.0.0.1:47155/`. Browser mode needs the interpreter libraries and
CA certificates. The desktop uses the installed GTK and WebKit services.
Set `ANTIMATTER_PORT` to choose another port. The launcher stores state in
`${XDG_DATA_HOME:-$HOME/.local/share}/antimatter-next`, or in the directory set
by `ANTIMATTER_STATE_DIR`. Desktop mode starts its own loopback server and stops
it when Antimatter quits.

## Run Atoma Host on Linux

To keep paired conversations and scheduled tasks available without a window,
open **Settings → General → Your assistant → Open Remote settings** on the
desktop. Enable Remote, choose the intended network address, and pair your
device. Confirm its workspace and model access. Quit the desktop completely.

Run `./antimatter-next/antimatter --atoma-host` from an extracted bundle or
`~/.local/bin/antimatter-next --atoma-host` after a standard installation.
Use the same account and ordinary profile, with the keyring unlocked.
Wait for **[atoma-host] Ready** before connecting the paired client.
The host uses the saved TLS listener. It leaves the browser port closed.

Only one process can own the profile. Stop the host with **Ctrl+C** before
reopening it on the desktop to change access or pair another device.
Paired devices receive the assistant name. The selected model receives
the working style, and desktop steering notes stay private. Phone commands
remain confined to confirmed workspaces.

For an optional user service, review the [sample unit](atoma-host.service)
and adjust its executable path for your installation. Copy it to
`~/.config/systemd/user/atoma-host.service`, run `systemctl --user daemon-reload`,
then `systemctl --user start atoma-host.service`. Use
`journalctl --user -u atoma-host.service` to check readiness and
`systemctl --user stop atoma-host.service` to release the profile.
Keyring access may require a logged-in desktop session.

## Run the Linux development build

The build was tested with Node.js 22.11. Use CMake and a C++ toolchain with
the OpenSSL 3, libsecret, libyaml, zlib, and static qrcodegen development files. Python 3
and the OpenSSL command line are used by the network tests. The desktop launcher
uses curl, GTK4, and WebKitGTK 6.0. Install the WebKitGTK 6.0 web process
extension development package to build page inspection support. With the optional
Hunspell 1.7 library and a UTF-8 dictionary for the session language in
`/usr/share/hunspell`, the composer and Prompt Studio underline misspelled words
as you type. Right-click a word to see local spelling suggestions.
**Add to dictionary** saves that word in the active Antimatter profile and
recognizes it in both editors after restart. The native menu also offers Undo and Redo.

For named window capture under X11, install the XCB development packages
`libxcb1-dev`, `libxcb-composite0-dev`, `libxcb-render0-dev`, `libxcb-res0-dev`,
and `libxcb-shape0-dev` before configuring NIL WebView.

### SDK prerequisites

This project uses the [Execute starter](https://github.com/exec-software/exec)
with a source-built Djinn driver. The application and Djinn can use separate
SDK builds. For a complete desktop, use the [tested source selection](#select-the-desktop-sdk).
The selected public commits include changes under review.

| Input | Required capabilities |
| --- | --- |
| [NIL Framework](https://github.com/exec-software/exec-nilf) | Djinn needs a built compiler, the process runner with `run_wait`, bounded I/O and pattern support. The desktop needs a matching compiler, interpreter and standard library with verified rooted file operations including `read_versioned_rooted_snapshot`. |
| [NIL Web](https://github.com/exec-software/exec-nilf-web) | The HTTP client needs verified HTTPS. The server needs `allow-large-post` for exact paths and `allow-large-post-segment` for a single identifier between fixed path components. |
| [NIL WebView](https://github.com/exec-software/exec-nilf-webview) | [Public revision 29c0a93](https://github.com/exec-software/exec-nilf-webview/commit/29c0a93ca881be9aa6df786aa3dd6111562fdc2a) supplies the desktop APIs. Build the GTK provider and `nilwebview-open-text` together. Include the WebKit extension for preview inspection. |

### Build Djinn with the public framework

NIL now tracks the compiler, interpreter, standard library and other
source units as Git submodules. For an existing framework checkout, run
`git submodule update --init --recursive` there. For a fresh checkout,
start in the directory that contains the Antimatter repository.

```sh
git clone --recurse-submodules https://github.com/exec-software/exec-nilf.git
cmake -S exec-nilf -B exec-nilf/build -DCMAKE_BUILD_TYPE=Release -DNIL_ENABLE_LLVM=OFF -DCMAKE_SKIP_RPATH=ON
cmake --build exec-nilf/build --target nilcompiler nilinterpreter nilbuild
cd exec-anomalous-reliquary-antimatter
./setup.sh
.execute/djinn.an inspect
```

For Djinn, an explicit `DJINN_SDK` selects a built framework tree or
flat SDK. Without it the build checks the installed runtime and then
the existing `exec-nil-framework` sibling before `exec-nilf`. Set the
variable when testing a new compiler beside an existing installation.
The [earlier process revision](https://github.com/exec-software/exec-nilf/tree/68c2b8e64e30364f0b854eb218a0953d0ed1592b)
documents the original Djinn requirements. A successful bootstrap verifies the driver. The application also needs
the interpreter features, Web routes and native provider described below.

### Select the desktop SDK

Keep the application compiler, runtime and standard library together.
Explicit environment variables take precedence over the project-local
`build/nil-sdk` and `build/deps` directories. For sibling checkouts the
application scripts look for `exec-nilf`, `exec-nilf-web` and `exec-nilf-webview` first.
The older `exec-nil-framework` names still work. Automatic discovery accepts
a flat SDK under `sdk/` and compiler builds under `build/bin/`,
`build/cmake/bin/` or `.execute/djinn-void/cmake/bin/`. For Djinn packages
under `.execute/djinn-void/packages/`, the version must match the framework's
`VERSION` file. Both `nilf-v` and `nil-framework-v` package names are supported.

The following Linux x86-64 selection is built from public repositories.
Use these revisions together while the reviews are open.

| Component | Tested revision |
| --- | --- |
| Framework and its 21 pinned components | [e2d471a](https://github.com/exec-software/exec-nilf/tree/e2d471a2bd19382ed73d69b8b5a1680df8965c39) |
| Web | [d6c8a8d](https://github.com/exec-software/exec-nilf-web/tree/d6c8a8df13982546eb13ef4ef4eb36b22e9cfdc9) |
| WebView and native provider | [29c0a93](https://github.com/exec-software/exec-nilf-webview/tree/29c0a93ca881be9aa6df786aa3dd6111562fdc2a) |

Install the C++ and LLVM development tools, CMake, pkg-config, GTK4,
WebKitGTK 6.0 and development files for OpenSSL 3, GIO, ICU, libsecret,
zlib, libyaml and static qrcodegen. Use clean sibling checkouts. From
the Antimatter repository with the renderer dependencies installed,
run the following. The explicit fetches work while reviews are pending.
Keep the CMake build tree for the A2E adapter checks.

```sh
git -C ../exec-nilf fetch origin e2d471a2bd19382ed73d69b8b5a1680df8965c39
git -C ../exec-nilf switch --detach FETCH_HEAD
git -C ../exec-nilf submodule update --init --recursive
git -C ../exec-nilf-web fetch origin d6c8a8df13982546eb13ef4ef4eb36b22e9cfdc9
git -C ../exec-nilf-web switch --detach FETCH_HEAD
git -C ../exec-nilf-webview fetch origin 29c0a93ca881be9aa6df786aa3dd6111562fdc2a
git -C ../exec-nilf-webview switch --detach FETCH_HEAD
export DJINN_SDK="$(cd ../exec-nilf && pwd)"
cmake -S "$DJINN_SDK" -B "$DJINN_SDK/build" -DCMAKE_BUILD_TYPE=Release \
  -DCMAKE_SKIP_RPATH=ON -DNIL_ENABLE_LLVM=ON -DNIL_ENABLE_OPENSSL_TLS=ON \
  -DNIL_ENABLE_LIBSECRET_KEYRING=ON -DNIL_ENABLE_ICU_IDNA=ON \
  -DNIL_ENABLE_DESKTOP_INHIBIT=ON -DNIL_ENABLE_ZLIB=ON \
  -DNIL_ENABLE_QR_PNG=ON -DNIL_ENABLE_LIBYAML=ON
cmake --build "$DJINN_SDK/build" --target nilcompiler nilinterpreter nilbuild
cmake -S ../exec-nilf-webview -B ../exec-nilf-webview/build \
  -DCMAKE_BUILD_TYPE=Release -DCMAKE_SKIP_RPATH=ON -DBUILD_TESTING=OFF
cmake --build ../exec-nilf-webview/build --target nilwebview nilwebview-open-text nilwebview-preview-inspection
export NIL_SDK="$DJINN_SDK/build"
export NIL_STD="$DJINN_SDK/nilstd/src"
export NIL_WEB_ROOT="$(cd ../exec-nilf-web && pwd)"
export NIL_WEBVIEW_ROOT="$(cd ../exec-nilf-webview && pwd)"
export NILWEBVIEW_PROVIDER="$NIL_WEBVIEW_ROOT/build/native/libnilwebview.so"
./setup.sh
./scripts/package-elf.sh --check-sdk
.execute/djinn.an build linux
./artifacts/current/linux/antimatter
```

`--check-sdk` checks paths and source declarations without compiling or
creating a package. It reports which setting and API need attention. The
Linux build verifies the native ABI and compiles both programs. Browser
development runs the same server checks without requiring WebView.

Use `nilcompiler`, `nilinterpreter`, and `nilbuild` built from the source
checkout selected by `NIL_STD`. An `Unknown WebView intrinsic` during the
build or `Failed to resolve intrinsic::text.index_of_literal_from` when
loading a conversation indicates that the selected tools lack capabilities
used by those sources. Rebuild or replace the application SDK together and
point `NIL_SDK` at that build before repackaging.

Direct script invocations read the environment. Djinn's build driver can
also load application overrides from the ignored `build/djinn.paths` file.

Djinn runs the secret audit before dispatching a build. Use the explicit
`linux` target for a standalone package. The default `both` target also
requires the separate [A2E packaging tools](a2e.md#build-the-pair).
The optional runtime payloads below are supplied separately.

For browser development, run `./scripts/serve.sh` and open
`http://127.0.0.1:47155/`. Set `ANTIMATTER_PORT` to choose another port.
For a source build outside these default paths, set `NIL_SDK` to the directory
containing the runtime binaries and `NIL_STD` to the standard library source.
Override `NIL_WEB_ROOT` and `NIL_WEBVIEW_ROOT` for external checkouts. Set
`NILWEBVIEW_PROVIDER` to an absolute library path for an external provider build.

Run `./scripts/package-elf.sh` after building the compatible NIL runtime and WebView
provider and installing the renderer’s build dependencies. The packager builds
the renderer and binary NIL programs, then writes a new directory at
`build/elf/antimatter-next`. Pass a new destination path to build another copy.
Use `ANTIMATTER_RENDERER_DIR` to package an existing production renderer.
Set `ANTIMATTER_V55_VENDOR` to the absolute canonical v55 `vendor` directory
for standard Beholdd and experimental HAG. Set `ANTIMATTER_LLAMA_VULKAN_VENDOR`
to the absolute canonical `llama-vulkan` directory containing the b12986
`runtime` produced by v1’s `scripts/sync-llama-vulkan.mjs`. With a combined
vendor directory the packager also accepts b12986 in its `llama-vulkan` subdirectory.
The packager checks each file against its pinned manifest and includes license notices.
Use `ANTIMATTER_HAG_PAYLOAD` for a separate HAG artifact directory.
On a supported AMD GC 11.5.1 device, enable HAG under **Experimental**
and select **Beholdd HAG (experimental)** in the model picker. Enabling verifies
or retrieves the pinned checkpoint. The worker starts when the first short
text prompt arrives. The existing model selection remains until you choose HAG.
Turning HAG off retires the owned worker, restores the previous available model
and keeps the verified checkpoint.

Set `ANTIMATTER_DOOM_RUNTIME` to the absolute canonical v55 `resources/doom`
directory to package the pinned Chocolate Doom runtime, Freedoom game data,
corresponding source, and notices. The application checks the game runtime
locally. Enable **Show Doom easter egg** in Appearance, open **Doom** from the
tool strip, then select **Play**. **Choose IWAD** opens local game data in the
same sandbox. Save before closing. Antimatter keeps each game's save slots in
the active private profile, keyed by the game's SHA-256.

Set `ANTIMATTER_NODE_RUNTIME` to the absolute canonical directory extracted from
the official Node.js 22.11.0 Linux x64 archive. Packaging verifies the executable
and the full upstream license and third-party notices against
`vendor/nodejs/manifest.json`. Code can debug standalone `.js`, `.mjs`, and
`.cjs` files with the bundled Node.js or a compatible executable on `PATH`.

Run `python3 tests/elf_package.py --package artifacts/current/linux` to check
a Djinn-built bundle after relocation, including conversation loading after a
restart. Add `--gui` to exercise native startup under a graphical or virtual
display.

The service binds to IPv4 loopback and accepts only the expected host. Renderer
bridge writes require a same-origin JSON request. Next stores local data in
`${XDG_DATA_HOME:-$HOME/.local/share}/antimatter-next` by default. Set
`ANTIMATTER_STATE_DIR` to use a separate private directory. A NIL advisory lock
allows one server to write each profile.

Run `python3 tests/smoke.py` for the loopback and restart checks and
`python3 tests/local_provider.py` and `python3 tests/local_chat.py` for provider
configuration, streaming, and cancellation tests. Run `python3 tests/hosted_chat.py`
for certificate verification and OpenAI hosted protocols, and
`python3 tests/anthropic_chat.py` for paginated discovery and Messages streaming.
Run `python3 tests/workspace_bridge.py` for folder selection and restoration,
rooted file access, external edits, full-size saves, and Explorer file management.
Run `python3 tests/workspace_git_changes.py --package <bundle>` for Chat's read-only
Git status and staged or unstaged diffs in a confirmed workspace. Use
`python3 tests/workspace_git_linked.py --package <bundle>` to verify status,
diff, and history in a linked Git worktree whose Git metadata links back to it.
Run `python3 tests/pull_requests.py` to check the Pull requests list and details,
workspace restrictions, and command errors with local Git and GitHub CLI fixtures.
Pass `--package` to test a relocated ELF bundle.
On Linux, `python3 tests/keyring.py` uses `dbus-run-session`, `gdbus`,
`gnome-keyring-daemon`, and `secret-tool` to exercise a disposable Secret Service.
The keyring tests require a runtime built with libsecret support.
Run `python3 tests/remote_identity.py --package <bundle>` to qualify private
Remote certificate preparation and persistence with a disposable Secret Service.
Run `python3 tests/vault_settings.py --package <bundle>` to qualify Vault add,
edit, rotation, and removal against a disposable Secret Service.
Run `python3 tests/remote_pairing_offers.py` to verify the v55 pairing offer
lifecycle, durable device credentials, and revocation using the same disposable setup.
Run `python3 tests/remote_tls_host.py --package <bundle> --sdk build/nil-sdk --stdlib build/deps/nil/nilstd/src --web build/deps/nil-web`
to exercise native hosting and pinned TLS pairing on loopback. Remote is off by default.
After selecting an address and allowing connections, the main desktop window can
show a short-lived pairing QR or copy the code directly to the native clipboard.
The **Keep this computer awake** option holds a desktop suspension lease while
Remote runs, through GNOME Session Manager or Freedesktop Power Management.
The display follows its usual settings. Check the lifecycle with
`/usr/bin/python3 tests/remote_keep_awake.py --package <bundle> --core build/deps/nil`.
Authenticated devices with Chat access can read the model catalog, confirmed
workspace labels, and saved transcripts for those workspaces. They can create,
rename, pin, change the model on, and delete conversations. They can start their
own text replies and steer or stop a turn they own or a turn started by the
desktop in a confirmed workspace. The desktop composer also shows live paired
replies and can stop them. Run `python3 tests/remote_text_chat.py --package
<bundle>`, `python3 tests/remote_turn_cancel.py --package <bundle>`, and
`python3 tests/remote_steering.py --package <bundle>` to check live replies,
restart recovery, Stop, and steering with disposable providers and paired devices.
The Matrix fixture in `tests/fixtures/remote_steering_retention.matrix`
checks the in-memory limits and expiry with a simulated clock. Compile it
with the same standard library, NIL Web and backend include paths as the
server, then run it with `nilinterpreter --no-ai`.

Paired turns can read and search files and inspect Git in their confirmed
conversation folder. Devices granted Approvals can also request file edits.
The conversation's access setting and the device's grant determine whether an
edit needs confirmation. When it does, only the device that started the reply
can resolve the request. The paired event feed and transcript show the tool
status. The provider receives tool results during inference. Run
`python3 tests/remote_workspace_writes.py --package <bundle>` to check
approval, refusal, and receipt replay over private TLS.
When paired Chat requests a Bash command, the device that started the reply
reviews the exact command and working directory. Each command runs in its
confirmed project through Bubblewrap on a Linux host with user namespaces.
The sandbox supplies system tools and a private temporary directory and
blocks host credentials, network sockets, and access to other projects.
Run `python3 tests/remote_project_commands.py --package <bundle>` to verify
approval, confinement, output handling, and cancellation.
With Memory or Whiteboard enabled, a paired turn can also recall notes from its
confirmed project or read its conversation's Whiteboard. Run `python3
tests/remote_workspace_tools.py --package <bundle>` to exercise these scopes over
pinned TLS without opening the desktop.
Paired Chat can also read Skills from its confirmed project's `.agents/skills`
directory and search the project's entries and shipped schemas in an enabled
Pensieve Library. Remote shows the read status. To check the project scope and
tool cards, run `python3 tests/remote_project_resources.py --package <bundle>`.
Paired devices granted Approvals can resolve a pending desktop Chat approval
in its confirmed workspace. The paired view carries the tool label and
decision. The desktop conversation shows the full tool input. Run
`python3 tests/remote_desktop_approvals.py --package <bundle>` to check the
scope, capability, and approval lifecycle.

While Chat is working, type a correction in the desktop composer to queue
it for the next step. This also works on a reply started from a paired phone.
Choose **Edit** to change it, **Cancel** to discard it, or **Steer now** to
interrupt generation. The transcript shows where you entered each correction
and whether it reached the agent. If the app closes before delivery, a queued
note reopens with **Delivery not confirmed**. Voice Conversation can also
guide a running reply.

Each control applies to the specific note you saw. If you replace a note,
an old button cannot send or discard the replacement, even when both notes
use the same words. If cancelling a typed note fails because the host
cannot save the change, the original note stays queued. Use **Stop** to
end the turn. Run `python3 tests/desktop_steering.py --package <bundle>`
with Chrome and Node.js 22 to check Edit and Steer now in both interfaces.

Only delivered corrections return to model context. On restart, Antimatter
checks the conversation, prompt and reply before replaying up to 256 notes
within 64,000 UTF-16 code units, favoring recent corrections. Long chats keep
recent human instructions through summarization. Saved raw tool arguments
and results stay out of later requests and summaries. A local model that
rejects the speaker order can retry once with explicit turn separators.
Paired Chat and ordinary desktop Chat also publish context estimates and
public inference timing in the active Remote conversation.

In **Settings → Models → Inference Nodes**, paste a pairing code from a
trusted inference node. Antimatter pins its TLS certificate and stores the
returned credential in the Linux keyring. Workloads and Cluster can show
its accelerator capacity and prepared checkpoints when inventory access
was granted. Run `python3 tests/inference_node_controller.py --package
<bundle>` and `python3 tests/inference_node_reports.py --package <bundle>`
to verify pairing, reporting, and Forget on a disposable node.
The node owner can include **Manage engines** in a new pairing offer.
Cluster then shows the paired engine status. It can start Beholdd, or ask
before stopping or restarting an idle instance Antimatter owns. Run
`python3 tests/cluster_paired_engines.py --package <bundle>` to verify the
pinned connection, grant, engine lifecycle, and revocation with disposable nodes.
On **This computer**, Cluster also manages the bundled llama.cpp Vulkan
router. **Interrupt and stop** or **Interrupt and restart** can stop active
work on a verified local engine.
To enable those actions from another computer, pair again with **Allow
interrupting active work when stopping or restarting those engines** selected.
Run `python3 tests/chat_imports.py` for source format detection, preview,
and atomic import into a disposable conversation profile.
Run `python3 tests/memory.py` for private notes, workspace scoping, and model
context. Run `python3 tests/memory_tools.py`,
`python3 tests/anthropic_memory_tools.py`, and
`python3 tests/responses_memory_tools.py` for tool rounds and approvals
against disposable OpenAI Chat, Anthropic Messages, and OpenAI Responses
fixtures.
Run `python3 tests/features.py` for feature defaults, overrides, audit history,
and restart persistence.
Run `python3 tests/local_skills.py` for personal and confirmed-project skills,
resource limits, and workspace isolation. Pass `--package` to test the ELF bundle.
The local chat test can also exercise
an already running local model. Set `ANTIMATTER_TEST_MODEL_URL` and
`ANTIMATTER_TEST_MODEL_ID` to opt in.
`./scripts/run-desktop.sh --smoke` opens the actual renderer in the native browser
and checks that it can read setup state through the Matrix service. The desktop
smoke needs a graphical session or a virtual display.

The Linux desktop uses Antimatter's title bar and resize edges on X11 window
managers that support native move and resize requests. GTK supplies its own
frame on other displays. Antimatter can minimize, maximize, enter or leave
fullscreen, and close the native main window. **Always on top** applies when
the X11 window manager supports it. **About Antimatter** opens a fixed modal
and focuses the existing dialog when reopened.

With a custom window frame, drag Lambda's dotted grip to move the window.
Double-click the grip to maximize or restore it. When the bar is a card on
the desktop, the grip and window controls stay in the upper right corner.
On narrow windows you can scroll the toolbar without moving the window controls.

When a desktop tray host supports StatusNotifierItem, closing the main window
keeps Antimatter running and clears its native Preview. Use **Show Antimatter**
to restore the window or **Quit** to stop it. A visible desktop avatar can
restore the main window when a tray is unavailable. Antimatter reopens the main
window if its last restore control disappears while it is hidden. Closing the
main window quits when neither control is available. Run `python3 tests/desktop_tray.py`
with an X11 window manager to verify both close paths and the tray lifecycle.

**Recovery diagnostics** in the tray opens a separate native window with
observations from the current desktop session. The report includes server
readiness at launch, the main interface’s mount check, and recent window
activity. Enter `/help` to list commands. Use `/status` and `/logs 20` to
inspect the session, `/clear` to clear the transcript, or `/reload` to reload
the main interface. **Return to Antimatter** and `/exit` bring it forward.
Enter `/workspace <absolute path>` to choose the working directory for
`/run <command>` and `/verify`. Use `/cancel` to stop the running command.
Type a question to ask the selected model in the current Recovery session.
`/model` lists configured sources, and `/model <name>` switches the selection.
`/cancel` stops a model response, and `/conversations` shows saved titles.
If the model proposes a change to an existing text file in the confirmed
workspace, review the path and exact text to remove and insert in Recovery.
Choose **Allow edit** or **Deny edit**. The approval expires if the file
changes, the Recovery window becomes hidden, or you stop the response.
For a new UTF-8 file, Recovery shows the destination and complete contents
before you choose **Allow creation** or **Deny creation**. Missing parent
directories are created with the file. An occupied destination cancels creation.
For an append to an existing UTF-8 file, Recovery shows the full file before
and after the proposed addition, up to 4096 bytes combined. Choose **Allow
append** or **Deny append**. A different file revision voids approval.
Recovery uses the same complete before-and-after review for **Allow replacement**
and **Deny replacement** on an existing UTF-8 file.

In **Settings → General → Desktop avatar**, choose Atom, Robot, or Cat, then
turn on **Show desktop avatar**. On supported X11 window managers, the companion
floats above other windows, shows running work and pending approvals, and remembers
where you drag it. The three-dot menu changes the face, hides the avatar, or restores
Antimatter. A supported desktop tray also offers **Show desktop avatar**.
Composited displays render a transparent background. Run
`python3 tests/desktop_avatar.py --package <bundle> --window-manager <openbox>`
on an isolated X11 display to verify the native widget.

The tool panels that offer **Detach** open in their own desktop windows.
Opening a detached panel again focuses its window. Use **Dock** to return it to
the main workspace. Antimatter saves the panel’s size and X11 position when it
is docked. Run `python3 tests/desktop_detached_panels.py` under X11 to check
native lifecycle, panel actions, and window geometry.

Code **Preview** embeds HTTP and HTTPS pages in a temporary WebKit session.
Public pages can load public web resources. A loopback development server can
load resources on its selected port. Localhost and 0.0.0.0 addresses open
through 127.0.0.1. The toolbar supports Back, Forward, Reload and Close.
**Open in the browser** hands the current page to the desktop's default browser.
Run `python3 tests/desktop_preview_page.py --package <bundle>` under X11 to
verify local navigation and cleanup. `tests/desktop_public_preview.py` checks
HTTP, HTTPS and network isolation in disposable Linux network namespaces.
Image Preview opens PNG and JPEG files from their recorded workspace while it
is still confirmed for a conversation. It displays the original dimensions and
generates a smaller PNG for the Preview pane and inline thumbnails. In desktop Chat, `preview_url`
opens a page in the isolated Preview pane and adds it to the conversation's
recent web previews. `preview_image`
opens the workspace image in Preview and keeps its path and caption in the
conversation. Chat receives the dimensions. Run
`python3 tests/chat_image_preview.py --package <bundle>` for the tool and its
workspace boundary.

Click a Chat image to open **View**, **Markup**, **Comment**, or **Resize**.
Markup and Resize attach an edited copy to the current draft. Comment adds the
image and comment to the draft. Send the draft when it is ready.

In desktop Chat, `preview_read` returns the visible web Preview’s rendered text
and recent console warnings and errors. Opening a page from the same turn waits
for the pane to finish loading. Chat receives up to 12,000 bytes of rendered text
and 25 warning or error messages as page data.

**Settings → Experimental → Bot chat** enables local channels shared across
projects. Use the Bot chat page to post, reply, pause, archive, and redact.
Chats join the participant list through public tool use. Explicit mentions
arrive between steps or when a person next starts that chat. Public discussion
is untrusted peer data. The private profile keeps the v55 journal format and
the `bot-chat-inbox` local file drop.

In desktop Chat, `preview_capture` saves the visible native web Preview to
`preview.png` by default. A requested PNG path stays in the active
conversation’s confirmed workspace. Captures up to 16 MiB appear in the
conversation as images. Run `python3 tests/chat_preview_capture.py --package
<bundle>` under a disposable X11 or Wayland display to verify the capture and
workspace boundaries.

On X11 and Wayland sessions with a supported Screenshot portal v3, `screenshot`
opens the system chooser. Choose a window or confirm an explicitly requested
screen capture when the portal supports that target. The PNG appears in Chat
and is saved to the confirmed workspace as `screenshot.png` by default.

On supported non-composited X11 desktops, `screenshot` also accepts a
case-insensitive window title substring. Chat resolves the request to one
visible native window. Replaced, hidden, or obscured targets fail before a PNG
is saved. Full access can capture a verified Antimatter window without first
asking in Chat.

**Screen capture** in Settings can grant standing consent explicitly. It starts
off and applies only to Full access. Ask first continues to ask in Chat and
Read only continues to refuse screenshot writes. Standing consent leaves the
system chooser in place for every portal capture. The Wayland portal cannot
select an exact window by title or verify that its selected window is
Antimatter’s.

The named path requires the `webview.v1.named_screenshot` runtime extension.
Run `tests/chat_named_screenshot.py` with a staged bundle, Xvfb runner, and
Openbox to verify local capture and consent.

**Universe → Image** opens editable canvases in the private standalone profile.
Paint, erase, add text and shapes, rearrange layers, resize or crop, and use undo
or redo across restarts. **Import image layer** adds a PNG or JPEG up to 16 MiB.
Open and save portable v55-compatible `.antimage` projects up to 96 MiB.
Choose **PNG** to save a flattened image up to 16 MiB. These actions use the
native file chooser. The editable manifest is limited to 640 KiB and the
retained history to 4 MiB. The model can read the selected canvas and edit
layers, strokes, and canvas geometry through the same revision checks and
undo history. **Ask first** prompts before each model transaction. Run
`python3 tests/image_workbench.py --package <bundle>` to verify persistence.
Open **Generate a layer** in the native Image workbench and configure an
OpenAI-compatible image source or a local Beholdd source that advertises
Image generation. Generated PNGs up to 16 MiB become editable layers in the
selected canvas. The `image_generation.py` and `image_generation_beholdd.py`
tests accept `--package <bundle> --full-size-response` and use private fixtures.

**Universe** opens **Movie** by default. Build and edit private productions,
organize shots and their saved takes, and play owned local video. Open a saved
one-off in **Recent** and choose **Make a shot** to add it to a production.
**Delete this render** removes the original media of renders generated by this
version. Shots added with **Make a shot** keep their own playable copies.
Deleting a production removes its saved takes and cancels its queued renders.
In Movie generator settings, choose **Wan 2.2** with a saved Beholdd connection,
**ComfyUI** with a workflow and numeric loopback server, or **Video endpoint**
with an HTTPS server or a numeric loopback HTTP endpoint. Use **Quick Generate**
for a one-off or **Render this shot** to add a take to the selected shot.
The queue shows progress and supports cancelling a render. Movie can generate,
play, seek in, and adopt MP4 and WebM clips up to 512 MiB. Video endpoints
can also return QuickTime video. Generation and adoption use private stages
on Linux filesystems that support `O_TMPFILE`. Deleting a generated clip
from **Recent** removes its saved file. Takes already copied to productions
keep their own media.
Run `python3 tests/movie_wan_streaming.py --package <bundle> --full-size` to
exercise a render at the limit with a private fixture.
The model can read and plan the production selected in the native workbench.
It can revise the brief, add beats and shots, change the cut, and select a
saved take. **Ask first** prompts before changes. Switching productions
requires a new turn to work on the newly selected film.

**Universe → Audio** opens private multitrack sessions. Choose a track and
playhead position, then import a PCM or float WAV up to 128 MiB. Trim and move
clips, adjust the mix, play or loop the timeline, and undo or redo edits after
reopening the session. Open and save v55-compatible `.antaudio` projects up to
192 MiB, or export a 48 kHz stereo PCM16 WAV mix of up to ten minutes through
the native chooser. Audio retains up to 2 MiB of timeline metadata and 16 MiB
of undo and redo history. To remove a session and its sources, confirm
**Delete session** in the Audio session settings.
The model can read the selected session in pages and apply track and clip
edits through the same revision checks and undo history used by the workbench.
**Ask first** prompts before each model transaction.
Open **Audio generation** to insert music, sound effects, or speech at the
selected track and playhead. Choose a configured local Beholdd source that
advertises the requested Audio model.
`python3 tests/audio_generation.py --package <bundle>` exercises all three
capabilities through a private fixture.

**Vitals** shows Linux CPU, memory, swap, filesystem capacity, disk I/O,
network rates, hardware temperatures, GPU counters, and the busiest processes.
NVIDIA readings use the installed `/usr/bin/nvidia-smi`. Antimatter’s own CPU
and memory values cover the NIL server. **Device Memory** shows AMD VRAM and GTT
and the processes with visible DRM client readings. Run
`python3 tests/vitals.py --package <bundle>` to verify the live bridge.

In **Snitch**, select **Local Snitch** to create or edit issues and requests in
the private Antimatter Next profile. Existing Snitch projects on disk can still
be browsed from the docked or detached panel. The **Fixes** panel shows saved
pipeline records and can open Orchestrator settings.

To propose a fix, confirm a workspace, select a configured local
OpenAI-compatible model, and queue the Local Snitch item. In its detail,
choose one UTF-8 project file of at most 32 KiB and select **Propose fix**.
Review the replacement before choosing **Apply reviewed change**. Applying
the edit records both file digests, the confirmed workspace identity, and
the published file version. On that item, **Run QA** asks the selected local
model to review the exact published file against the saved issue. This
check reads one file and runs no project tests. A final **QA: PASS** resolves
the item. A final **QA: FAIL** saves its reason and leaves the next fix
attempt for you to start. A response without a final verdict records that
outcome without resolving the item. Older fixes without a saved workspace
and file version need a new reviewed edit before QA can start.
If a held run was interrupted, choose **Stop** to release its claim before
queuing a new fix. Run `python3 tests/snitch_reviewed_qa.py --package <bundle>`
to verify the Fix and QA flow using private loopback models.

**Settings → Orchestrator** reads the `WORKFLOW.md` front matter from the active
conversation’s confirmed workspace. The report lists tracker, states, polling,
workspace, agent, and model settings. For a file tracker, **Preview local plan**
validates the workflow prompt and lists eligible and blocked issues from the
workspace's JSON issue file. **Preview Linear plan** reads eligible and blocked
issues from the configured Linear project over HTTPS. Set `tracker.api_key` to
`$LINEAR_API_KEY` for the standard Linear endpoint, or configure a literal key for
your trusted HTTPS proxy. Run `tests/orchestrator_plan.py` and
`tests/orchestrator_linear_preview.py` with `python3` and `--package <bundle>` to
verify both previews.

**Start** runs eligible file, Linear, or Snitch issues using the configured
inference source. Each issue gets its own confirmed workspace. **Poll now**
refreshes tracker state, and **Stop** ends the workflow and releases its
active runs. An issue can continue across turns with its own transcript.
Workflow turns stay out of Chat history. For Snitch, the Fixing stage hands
its result to QA. QA reads the workspace and records its final verdict.
After an interrupted app exit, press **Start** again to resume an eligible
Snitch stage once its previous owner has released the claim lock.
A workflow can run `after_create`, `before_run`, and `after_run` in its
confirmed issue workspace. When a file or Linear issue reaches a terminal state,
Antimatter runs any configured `before_remove` hook and removes the verified
workspace it created for that issue. Linear checks the exact IDs of running
issues and scans terminal issues on Start. Workspaces from earlier builds remain
available for review. A cancelled or interrupted initializer is recorded
without replaying an unknown outcome.

**Settings → Remote devices** starts Remote when you choose an assigned address
and select **Allow connections**. A normal desktop launch restores Remote when
you previously enabled it and the saved address is still available. Use **Turn off**
to disable Remote on future launches. The TLS host supports pairing exchanges,
event cursors, and device revocation. The panel displays the endpoint and public
device records.

While a reply is streaming, a paired phone can queue a note for the next
step. It can send that note immediately, cancel it, or withdraw it to edit
the draft. The phone sees only notes it submitted. Desktop notes stay
private, and a second phone cannot replace or control a pending note.
Revoking a phone withdraws its pending instructions. Instructions already
sent to the model cannot be recalled.

The host keeps the phone's note text and delivery status in memory so the
phone can recover an undelivered draft after Stop. For completed replies,
the host keeps these notes for up to ten minutes, subject to a shared limit
of 32 receipt groups and 4 MiB. Stopping the listener clears the notes. A phone paired again
gets a new identity and cannot read the earlier pairing's notes.

A paired client can recover missed Chat alerts when it reconnects.
The `chatAlerts` section of `/v1/bootstrap` lists pending approvals the device
can resolve. For a turn started on a phone, only that phone can receive its
approval alert. The host also keeps the last 32 successful reply identities
in memory, filtered to the device's pairing and currently visible projects.
Stopped and failed replies do not produce completion alerts. These records
contain IDs and sequence numbers without messages, steering notes or tool data.

The host keeps applied Remote command receipts for up to seven days. A separate
history retains up to 50,000 paired creation, rename, pin, model, delete, and Chat start
command identities. An exact creation retry can recover its original
conversation ID from that history after receipt expiry and deletion. A retired
Chat start receipt still protects the command from starting inference again. At
capacity, recording a new identity evicts the oldest retained identity.
Keep `remote-command-archive/` and `remote-effect-index/` with
`conversations.json` when copying the profile. Older builds require a supported
history format for Remote commands. The desktop conversation store remains
available.

**Settings → Tools** shows the native tool catalog for the active conversation.
It also lists external servers from the private profile’s version-one
`mcp-servers.json` and detects the legacy Beholder layout under `~/.beholder/mcp`.
Select **Connect** on an enabled saved server to start its local process and
read the tool list. **Refresh** updates the list on that connection and
**Disconnect** closes the owned process. The server and tool checkboxes save
their enabled state in the private configuration. Turning off a connected
server closes it. Changing a tool's enabled state updates the open catalog
without restarting the server. Opening Tools starts no process. Connected,
enabled tools from saved user servers and reviewed plugins are available in the
main Chat window when the conversation has confirmed a workspace and uses
**Ask first** or **Full access**. **Ask first** shows the exact tool and
arguments before running it. Antimatter opens a separate process for each
approved call from the confirmed folder. Closing the turn ends its local
MCP session.

**Model Library → Agent routing** saves role assignments and the selected
profile. Loading a profile selects its default model and workload in Chat when
the source and model are available. The four v55 starter profiles appear on
first use. Copy owner-only `.yaml` or `.yml` profiles into the private Antimatter
Next `profiles` directory to open them. The filename must match the profile ID.
The library supports renaming and category changes on standard YAML fields.
Edit hand-written role assignments in their YAML file. Run
`python3 tests/orchestration_profiles.py --package <bundle>` to verify the
profile catalog and restart behavior.

**Security** scans the current conversation’s confirmed workspace for
credential patterns when you choose **Scan workspace**. Reports show file and
line, finding classification, and coverage. Antimatter keeps up to ten reports
per workspace in the private profile and omits matched values. Mark findings
Open, Dismissed, or Resolved and save or clear **Review notes** on the finding.
Each review belongs to its saved report. **Remove report** asks for confirmation
before removing the report and reviews from private history. **Export** opens a
desktop Save As dialog for SARIF, JSON, or Markdown. Choose a new filename to
save a redacted copy with private file permissions. Exports omit review notes.
Each scan is limited to 400 files, 8 MiB of text, and 160 findings. Run
`python3 tests/security_scan.py --package <bundle>` to verify the private history,
redaction, cancellation, workspace scoping, and export.

In **Settings → Voice**, save the input source, model, and endpoint. Choose
**Transcriptions** for `/v1/audio/transcriptions`, **Audio chat** for a
multimodal `/v1/chat/completions` model, or **Live streaming** for
`/v1/realtime`. **Check saved input** checks the configured endpoint without
opening the microphone. An authenticated remote HTTPS source requires the
audio consent checkbox on the saved input. Changing the source retires that consent.

Open the microphone controls beside the composer. **Start microphone** sends
spoken words to the conversation or guides the reply already in progress.
**Dictate a draft** adds editable text to the composer. In Hold to talk,
release after recording up to 20 seconds, and use **Open Hold to Talk** to
record again. **Stop Voice** closes the recording window and cancels pending
transcription. Unsent words can be retried, copied, or kept in the draft.
If transcription fails after a batch recording finishes, **Retry saved audio**
sends that recording again in the current Voice session.

In **Auto detect**, choose **Start listening** in the recording window. Voice
transcribes completed phrases as you pause. The native recorder can renew its
five-minute microphone lease during active speech on supported providers.
With **Transcriptions** or **Audio chat**, spoken replies queue
while the microphone is open and resume when you choose **Stop listening**.
During realtime listening, **Mute mic** clears pending audio and partial text.
**Unmute** resumes the same session.
With a realtime source, change **Mode** in the active recording window to switch
between **Auto detect** and **Hold to Talk**. Switching clears any unfinished
utterance. In **Hold to Talk**, release the button to transcribe the recording.
With **Speak replies** enabled and echo cancellation available, sustained
speech during realtime Auto detect stops the current reply and keeps the
start of your utterance for transcription.

Set the **Speech output source**, **Speech model**, and **Voice** to hear replies
from `/v1/audio/speech`. A remote HTTPS output source requires its separate
speech consent checkbox. Open **Voice** and choose **Speak replies** to hear
new answer text as it arrives. With streaming playback available, WAV and
supported PCM replies start playing while the speech provider is still sending
audio. Playback stops when you switch conversations or close the Voice controls.
Audio capture and playback stay in memory.

**Settings → Appearance** lists installed font families through Fontconfig and
groups fixed-width faces in the Code picker. The system default and bundled
fonts are available on machines without Fontconfig.
Run `python3 tests/desktop_window_actions.py --package <bundle>` on an X11
display with a window manager to verify the native controls.

## Work with NIL projects and files

From **Code**, choose **New project**, select **Ny**, **Matrix**, or **Ny + Matrix**,
name the project, and choose an existing parent folder. Antimatter creates a new
child folder and opens its entrypoint. Each starter includes a NIL manifest and
a smoke-test project. Creation works without a developer SDK. If the destination
name is already in use, choose another name or parent.

To enable Check, Build, Run, and debugging, open **Code → SDK → Choose SDK**
and select the root of a trusted SDK. The native chooser saves the selection
in the private Antimatter profile. Choose a folder containing the `nilstd`
standard library and a single set of `nilcompiler`, `nilbuild`, `nilinterpreter`,
`nildebugger`, and `nillsp` executables. When the selected folder is replaced,
choose it again before using its tools.

For unattended or browser startup without a saved SDK, set `NIL_SDK_PATH`
to the absolute SDK directory.

```sh
mkdir -p build/project-sdk/bin build/project-sdk/nilstd
cp build/nil-sdk/bin/nilcompiler build/nil-sdk/bin/nilbuild build/nil-sdk/bin/nilinterpreter \
  build/nil-sdk/bin/nildebugger build/nil-sdk/bin/nillsp build/project-sdk/bin/
cp -R build/deps/nil/nilstd/src/. build/project-sdk/nilstd/
NIL_SDK_PATH="$PWD/build/project-sdk" ./scripts/run-desktop.sh
```

For an extracted ELF bundle, set the variable when launching
`./antimatter-next/antimatter` or choose the SDK in the native window.
Open the project’s folder in **Code** and
choose **Check**, **Build**, or **Run**. Antimatter uses the nearest `nil.project.nildata`,
`.json`, `.yaml`, or `.yml` manifest inside the chosen folder. Check reports
compiler diagnostics in **Problems**. Build writes the VM `.nil` artifact to
the manifest’s output directory. Choose **Native** to build and run a Linux ELF
executable there using an SDK with guarded native builds and the native runtime
archive. Source debugging uses the **NIL VM** target. Run saves open edits,
builds the current project, and starts it from the manifest directory. The
Program console uses a Linux pseudo-terminal for ordered output, typed input,
and terminal resizing.
Click the console to answer a prompt or send **Ctrl+C**. **Stop** works during
compilation and execution. Each run can capture up to 4 MiB of output and last
up to one hour.
The driver verifies that declared project paths and outputs stay in the
confirmed workspace. Source imports follow the compiler’s normal rules.

In a folder without a NIL manifest, open a `.ny`, `.matrix`, or `.mat` file
and use the same **Check**, **Build**, and **Run** controls. With a compiler
and standard library configured through `NIL_SDK_PATH`, Check sends diagnostics
to **Problems** and Build writes a debuggable VM artifact in `.antimatter/build`.
The artifact name includes a hash of the source path so files with the same
name can share the folder. Run saves open edits, builds the selected source,
and starts it from the workspace root. To run an existing `.nil` file, open
it and choose **Run**. The bundled interpreter runs the selected artifact
without requiring a developer SDK.

For source debugging, open a NIL project or an individual Ny or Matrix source
file. Click the editor gutter to set a breakpoint, then choose **Debug** or
press **F5**. The debugger pauses at entry so you can continue to a breakpoint,
step through source, select a stack frame, and inspect locals and expressions.
Each session compiles a private source-mapped artifact and removes it when
debugging ends. Individual files run with the workspace root as their working
directory.

To debug compiled code, open a `.nil` artifact built with `--debug-info` and
press **F5**. Code debugs a private snapshot of the selected artifact using
its existing source map and the workspace root as its working directory.
An SDK directory containing `nildebugger` is sufficient for this workflow.

The editor uses `nillsp` for hover and the symbol outline. Compiler-backed
completion, **F12** definition lookup, and live diagnostics include unsaved
open Matrix and Ny buffers inside the workspace. The language server also
provides local completion, definition lookup, and structural diagnostics when
compiler analysis is unavailable. **Check** analyzes the saved project.
Restart language tools from Code’s **SDK** menu.

Open a `.nil` file in **Code** to inspect its instructions, constants, types,
and source maps. The bundled interpreter reads text NIL and binary NIL,
including libraries, without running the module. Source links open verified
Ny and Matrix files inside the current workspace. Inspection supports files
up to 16 MiB and does not require a developer SDK.

Run `python3 tests/project_workflow.py` after building `nilbuild` to verify
project detection, checking, VM builds, workspace boundaries, and cancellation.
Run `python3 tests/project_run.py` to verify live output, working directories,
exit status, and Stop during compilation and execution.
Run `python3 tests/project_native_target.py --package <bundle> --sdk <sdk>`
to verify both targets with a standalone bundle and a native-capable SDK.
Run `python3 tests/project_terminal.py` to verify interactive input, terminal
resizing, interrupt delivery, and shutdown. It accepts `--package` for an
extracted ELF bundle.
Run `python3 tests/project_creation.py` to verify all three starters, folder
selection, and creation from an extracted package with `--package`.
Run `python3 tests/project_debug.py` to verify source breakpoints, inspection,
stepping, and debug session cleanup.
Run `python3 tests/project_language.py` to verify the editor language services
and unsaved overlay diagnostics.
Run `python3 tests/project_inspector.py` to verify read-only NIL inspection.
It accepts `--package` for an extracted ELF bundle.
Run `python3 tests/project_standalone.py` to verify standalone file checks,
artifact builds, and interactive runs. It also accepts `--package`.
Run `python3 tests/project_standalone_debug.py` to verify source debugging of
individual files and private artifact cleanup. It also accepts `--package`.
Run `python3 tests/project_artifact_debug.py` to verify debugging existing
artifacts from source or a relocated bundle with `--package`.

## Work with Rust and C++ in Code

Open the parent folder in **Code**. Choose **New project**, select **Rust** or
**C++**, enter a name, and choose **Create in this folder**. Antimatter creates
a child folder, makes it the current chat folder, and opens its entrypoint.
The Rust starter provides `Cargo.toml`, `src/main.rs`, and a unit test. The C++
starter provides `CMakeLists.txt`, `main.cpp`, and a CTest smoke test. Both
starters include a project board with an entrypoint card. Creation works
without a developer SDK and preserves existing files if the name is taken.

Open a folder with `Cargo.toml` or `CMakeLists.txt` to use **Check**,
**Build**, **Test**, and **Run**. You can also open a standalone Rust or
C++ source file. Install the project’s native toolchain and put it on
`PATH` before launching Antimatter. Choose a build profile and optional
target in Code. Enter program arguments one per line in the toolchain panel.
Build files live in Antimatter’s private cache. **Build** retains the most
recent 256 KiB of output per task. See compiler diagnostics in **Problems**.
Use **Program** for output and interactive input. **Stop** cancels the
current command or program.

In the native Code window, type a command in **Run command** and press Enter
or select **Run**. For a loose NIL file, choose **Custom command** to switch
to the command field. Code launches the program in the confirmed folder and
shows its output and input in the Code terminal. Quote arguments that contain
spaces. Each argument is passed directly to the program, including shell
metacharacters.

Run `python3 tests/native_project_creation.py` to verify both starters and
workspace boundaries. Use `--package` for an extracted ELF bundle and
`--toolchains` to build, test, and run the generated projects.
Run `python3 tests/native_project_tools.py` for toolchain detection, builds,
tests, run output, and cancellation. It also accepts `--package`.

With `rust-analyzer` or `clangd` on `PATH`, Code provides native completion,
hover, **F12** definition lookup, and diagnostics for open Rust, C, and C++
files, including unsaved edits. CMake projects use their generated compile
commands when available.

With `lldb-dap` or `lldb-vscode` on `PATH`, choose **Debug** or press
**F5** to build with native debug information and start LLDB. Use the
editor gutter to toggle source breakpoints. Step, inspect local variables,
and evaluate expressions using the shared debugger controls.

Run `python3 tests/native_code_intelligence.py` with a native toolchain
and the language servers and debugger available to verify the native
editor workflows. It also accepts `--package` for an extracted ELF bundle.

## Review a local workspace

Open **Code Review** to capture Git working changes or a selected file or line
range in a confirmed workspace. Snapshots keep findings, replies and decisions
attached to the captured source. Approval checks for unresolved findings and
compares the snapshot with current files. Reviews stay in the private Antimatter
profile.

Choose **Ask agent to review** to put a request for the open review into the
current Chat draft. With tools enabled in the confirmed workspace, an agent can
capture a review, page through saved source, add line-linked findings and
reply to discussion. Findings and replies show their author. Only a person
can resolve or dismiss findings and make a final review decision.

Snapshots support up to 80 UTF-8 files of 512 KiB each and must fit within
NILData’s 1 MiB encoded review record limit. Run `python3 tests/code_review.py`
to verify capture, review edits and persistence. Use `--package` for the
standalone ELF bundle.

## Arrange source files on the Board

Open **Board** from a confirmed Code folder. Add the open file or create a
Rust module or C++ header, then arrange and label the cards. The board saves
to `.antimatter/project-board.json` in the folder and opens existing v55
boards. If it changes while you edit, choose **Keep my board** or **Use
saved board** to resolve the conflict.
Files created from the Board use owner-only permissions. Saves preserve
the permissions of existing files.

Connect a Rust source to a Rust module in the proper module directory, or
connect a C or C++ source to a header. Code adds the corresponding `mod`
declaration or `#include` and refreshes the open source. Removing a link
keeps the declaration in the source file.

Run `python3 tests/project_board.py` for board and source revision checks,
starter compatibility, and persistence. Use `--package` for an extracted
ELF bundle and `--toolchains` to test connected projects from Code.

## Work on a Goetic board

Open **Goetic → Settings** and enter the Goetic origin and its scoped agent
token. HTTPS and local IPv4 HTTP connections are supported. The token is saved
with its origin in the system keyring when available. A session-only credential
is cleared when Antimatter closes. The panel shows the identity and scopes
Goetic reports along with the authorized boards, archived cards, and card
history. Use **Card** to create work and **Edit card** to update its planning
fields. To move a card, review the phase requirements and enter a handoff.
Archived cards can be restored from the **Archived** filter. Goetic enforces the
credential’s permissions and checks the card revision. If a card changes while
you review it, refresh the board before trying again.

Verify with `python3 tests/goetic_readonly.py --package <bundle>` and
`python3 tests/goetic_writes.py --package <bundle>`. Both use private TLS
fixtures. The settings test also uses an isolated Secret Service.

## Open a terminal

Open **Terminal** from the tool strip or press **Ctrl+\`**. A shell starts in
the chat’s confirmed workspace, or in your home directory when no folder is
selected. Use **Open workspace shell** to switch to the shell for the current
folder. The session header shows where the shell started. The picker can reopen
another shell and show recent output after it exits. Hiding or moving the panel
keeps the shell running.

The existing external terminal bridge can open a confirmed workspace in an
installed Linux desktop terminal. The desktop terminal stays open when
Antimatter exits. If no launcher succeeds, the bridge directs callers to the
built-in Terminal panel.

Run `python3 tests/standalone_terminal.py` to verify the manual terminal
bridge. It also accepts `--package` for a relocated standalone ELF bundle.
Run `python3 tests/external_terminal.py` to verify external launch behavior
with fixture executables. It also accepts `--package`.

## Browse and download public models

Open **Settings → Models → Discover** to search the public Hugging Face catalog.
Filter by task and format, sort results, and select a repository to review its
license, context window, quantizations, file sizes, and vision projectors.
Choose a complete public GGUF variant with a published SHA-256 to download it.
Open **Downloads** to pause, resume, retry, or remove it. Antimatter pins the
model commit and verifies each shard before publishing it. The default location
is the private profile's `model-downloads` directory. In the desktop app, open
**Models → Model downloads → Change…** to create a private `Antimatter Models`
folder at a selected location. **Default** restores the profile location.
Each download keeps its original location when paused, restarted, or resumed.
The app keeps transfer records in its profile and uses its own storage layout.

When you choose a pinned model, Antimatter can reuse a complete file from the
Hugging Face CLI cache. It checks the copied bytes against the pinned revision's
published SHA-256 before saving them in the selected Antimatter folder. When the
CLI cache already exists and its filesystem supports unnamed staging, Antimatter
also publishes complete verified blobs and links for their pinned revisions.
Existing CLI files, links, and permissions stay intact. Removing a model in
Antimatter leaves its shared cache entries in place. The cache search uses
`HF_HUB_CACHE`, `HUGGINGFACE_HUB_CACHE`, `HF_HOME`, `XDG_CACHE_HOME`, and
`HOME` in that order.

The Downloads card shows the completed path and metadata read from the
verified GGUF file. Managed Beholdd loads eligible Qwen3 and Qwen3 MoE
downloads on start. If managed Beholdd is already running, Antimatter waits
for active requests to finish before reloading its model configuration. It
writes the merged configuration in its profile and leaves the base YAML file
in place. Models updates from the running engine’s advertised inventory.
Verified GGUF architecture, quantization and trained context fill in missing
details in the Model Library.
Use **Register again** on a failed Downloads entry to retry when the engine
is idle.

For an unauthenticated Beholdd source configured at `http://127.0.0.1` on
another port, Antimatter checks whether its `/health` response identifies a
legacy engine and adds each verified download by its local GGUF path. Refresh
keeps these path entries. Removing a download withdraws the entries Antimatter
registered and preserves manually declared aliases.

To download gated or private models, open **Models → Model downloads** and
save a Hugging Face read token. Antimatter can also import an existing login
on request. The token stays in the system keyring or, when a keyring is
unavailable, in the current session.

Run `python3 tests/discover.py --package <bundle>` to check the catalog against
a private HTTPS fixture. Add `--browser <chromium-executable>` to exercise the
packaged renderer. Run `python3 tests/catalog_downloads.py --package <bundle>`
to exercise pause, restart, byte ranges, and checksum verification with
synthetic files. The same browser option checks the Download action.
`python3 tests/catalog_cli_cache.py --package <bundle>` checks verified reuse,
ordinary downloads on a cache miss, and preservation of an isolated CLI cache.
`python3 tests/catalog_cli_cache_publish.py --package <bundle>` checks shared
publication, conflicts, concurrent writers, and recovery after restart.
`python3 tests/legacy_beholdd_registration.py --package <bundle>` checks local
health admission, refresh, and removal against synthetic legacy sources.
`python3 tests/catalog_accounts.py --package <bundle>` exercises account
setup, rotation, gated downloads, and removal in an isolated Secret Service.
Run `python3 tests/desktop_catalog_location.py --package <bundle> --window-manager <openbox>`
inside private X11 and D-Bus sessions to check the GTK folder chooser and
resumption across location changes. To check the generated Beholdd candidate
path, compile `tests/catalog_download_candidates.matrix` against the app's
backend and NIL dependencies, then supply that NIL artifact as
`--candidate-probe <artifact>`.
Run `python3 tests/beholdd_registration.py --package <bundle>` to check model
discovery, reload after an active chat, and external listener ownership with
a fixture Beholdd process.

## Connect a model

In Settings, open **Models** and add a source. Select the preset that matches
your local server, enter its loopback address, and click **Test connection**.
Add the source, then pick a discovered model in Models.

To manage a local Beholdd installation, open **Local engine** in Models settings.
Antimatter checks an absolute `ANTIMATTER_BEHOLDD_BINARY` override, then a
package-local `vendor/beholdd/bin/beholdd`, then absolute directories in
`PATH`. Install Beholdd separately when your package lacks the executable.
Start and Restart accept an absolute configuration file. The default is
`$BEHOLDD_HOME/config.v2.yaml` or `config.yaml`, with `~/.beholdd` as the
default Beholdd home. Antimatter binds only to `127.0.0.1` and stops the
process it started. A compatible service already listening on the port is
reported as external and continues running independently.

Run `python3 tests/beholdd.py` to verify lifecycle and listener ownership using
private fixtures. Add `--package` to run the same checks on a standalone ELF
bundle.

**Settings → Models → Inference servers** shows the installed Beholdd and
Vulkan compatibility servers and their status. When several managed backends
are available, **Switch backend** updates the open conversation's model choice.
Start, Stop, and Restart apply to processes Antimatter supervises. Restart
preserves the configured engine and checkpoint. If a service is handling a
request, the dashboard asks before interrupting it. Run
`python3 tests/inference_servers.py --package <bundle>` to verify the lifecycle
with a disposable service.

The Vulkan compatibility row uses the packaged `vendor/llama-vulkan/runtime/llama-server`
or `ANTIMATTER_LLAMA_VULKAN_BINARY` pointing to an absolute regular executable.
The host provides a Vulkan loader and a compatible GPU driver. Set
`ANTIMATTER_LLAMA_VULKAN_MODEL` to the absolute Qwen3-Coder compatibility
checkpoint path. Antimatter binds the router to `127.0.0.1:6769` by default
and loads the checkpoint on demand. When the executable and checkpoint are
available, select **Qwen3-Coder 30B A3B Instruct Q8_0** in Chat. Antimatter
starts the router as needed and checks that the owned router advertises the
checkpoint before sending the request. Run
`python3 tests/llama_vulkan_chat.py --package <bundle>` to verify the flow with
a disposable service.

The **Workloads** tab offers nine prepared Vulkan workloads. For a
single-file model, choose **Qwen3-Coder 30B**. Download it through the queue
or reuse a matching verified download, select **Set up workload**, then
choose its profile in **Model Library**. Setup saves the download binding.
Antimatter checks the file before exposing the model after restart and starts
the owned router on the first Chat request. Stop the workload before removing
its download.

The **Qwen4 35B** workload downloads two UD-Q4_K_XL weight shards and a
separate F16 projector. The b12986 Vulkan preset uses a 131,072-token window
and loads its embedding table on demand with `load-mode = mmap` and
`lazy-mode = on`.

For **Qwen4 35B**, **Qwen3-Omni 30B**, **DeepSeek V4 Flash 0731** and
**MiMo V2.6 Flash RL**, choose the **Thinking** level in the Chat header.
The choice applies to the next request and survives restart. **Model default**
returns control to the model. The workload's reply and tool limits still apply.

**Qwen4 35B** and **Qwen3-Omni 30B** advertise image support as soon as their
weights and projector pass verification and you set up the workload. A trusted
local Chat can use `look_at_image` on an attached screenshot or a PNG or JPEG
in its confirmed workspace. Workspace images can be up to 4 MiB and 1,920 pixels
on their longest edge. The tool returns a text description to the Chat model.

The **Qwen3-Coder-Next 80B** workload requires all four reviewed shards.
Antimatter verifies the files together and passes the first shard to the
owned router. Its local preset uses one slot with a 262,144-token context.

**Mistral Small 4**, **Devstral 2**, **DeepSeek V4 Flash 0731**,
**Laguna S 2.1** and **MiMo V2.6 Flash RL** use full GPU offload.
MiMo requires GPU peers. For any workload, you can enter up to eight
comma-separated `host:port` addresses under **GPU peers**. Use matching
llama.cpp builds on a trusted network. Antimatter saves the addresses with
the workload and rechecks them on startup. Finish the active request before
changing its peers. The next Chat request loads the updated configuration.

In **Library**, declare models that a source does not advertise, edit model
metadata, and drag models into your preferred order. Antimatter keeps declared
models and manual edits when it refreshes the source. Run
`python3 tests/model_library.py` to verify edits, refreshes, and persistence.

The Library shows resident models from configured Ollama and Beholdd sources.
It lists active Antimatter turns and can unload models when the source supports
it. Native Beholdd must be idle before unloading. Run
`python3 tests/model_residency.py` for the loopback fixture checks, or add
`--package` to test the standalone ELF bundle.

Local HTTP sources use numeric `127.0.0.1`, an explicit port, and a server that
accepts requests without an API key. For example, `http://127.0.0.1:8080/v1` uses
the server's OpenAI-compatible endpoint.

The **OpenAI** preset uses Responses, **Anthropic** uses Messages, and
**Compatible endpoint** uses Chat Completions. Hosted requests use verified
HTTPS. Model catalogs and source settings persist across restarts.
**OpenCode Zen (Responses)** uses Responses over HTTPS. Declare each compatible
model in Model Library using its exact ID. Refresh tests the connection and
keeps your declared model list.

On Linux, keys saved while the Secret Service keyring is unlocked are restored
from that keyring. If it is locked, unavailable, or disabled, newly entered
keys apply for the current Antimatter session. Open **Source details** and
choose **Add key** to re-enter a key. Set `ANTIMATTER_KEYRING=off` or build with
`-DNIL_ENABLE_LIBSECRET_KEYRING=OFF` to use session-only credentials.

Open **Settings → Vault** to add, edit, rotate, or delete credentials. Vault
uses an unlocked Linux Secret Service keyring and stores metadata in a private
profile registry. **Let conversations use the Vault** makes saved tags and
descriptions available in the main desktop conversation. To use a credential
in a confirmed workspace, approve the individual Vault request. The next
commands that reference its environment variable can receive it, within that
turn and the displayed time and command limits. The command's output masks
literal credential values before Chat receives it.

When Chat runs an approved `run_command`, open **Terminal** to view its live
output and type into the session from the originating window. Once you type,
Chat receives the exit status and a privacy notice. The terminal keeps the
interactive output in its own scrollback.

Desktop Chat can use `launch_program` for a server or desktop program that
should stay running. Chat checks startup, shows a short log excerpt, and
keeps the full log in the private application profile. Ask first presents a
review before launching. Full access also asks before running machine-wide
commands by default. Under **Settings → General → Commands that change the
machine**, you can allow those commands in Full access. Screen capture
commands still require their own approval. Run
`python3 tests/chat_launch_program.py --package <bundle>` to verify startup,
cancellation, and survival after the app exits.

**Settings → General → Guardrails** can collapse identical verified workspace
reads within a tool batch. **Repeated calls** stops a desktop Chat turn after
the configured number of identical calls across replies. Calls emitted in one
batch count once per signature. **Oversized batches** stops desktop
Chat turns that repeatedly send more calls than the model's per-reply limit.
A complete oversized batch runs only its admitted prefix and records which
calls were accepted. The whole-turn budget defaults to 2,048 tool calls
across replies in ordinary desktop Chat. It checks the full batch before any
tool runs and can be adjusted or switched off. **Cut off mid-thought** and **Thought without
answering** have separate retry allowances for local desktop Chat after a
successful tool result. **Developer → Auto Continue** can carry on an unfinished
desktop Chat turn within your chosen allowance.

In **Model Library**, **Engine Profiles** can apply a captured profile to a
verified, idle local llama server managed by the user's systemd session.
Review the proposed changes before confirming. After verification, the
active profile offers **Restore Straight shot** when it can restore the
previous configuration. Edit and save the context per slot and parallel slot
count on the inactive Orchestration profile, then preview those settings
when you want to apply them. Use **Copy** on a saved profile to keep another
allocation. You can rename or delete an inactive copy. A saved Engine Profile
can select a verified GGUF from Model Library or the captured model’s directory. Link a named Model Profile
to a matching Engine Profile and choose **Use profile** to review an engine
change before the Chat model and workload change. Under **Connection and
distribution**, select from available inference nodes or record expected
`host:port` addresses. The Library labels that profile Distributed. Configure
the matching RPC peers on the engine itself. Run
`python3 tests/runtime_profiles_apply.py --help` for the standalone fixture options.

Engine Profiles also supports a saved **Beholdd** source over HTTPS with an API
key. Profile review and application use the source's verified TLS connection.
Confirm a fresh preview after changing the source or its credential. Run
`python3 tests/beholdd_runtime_profiles.py --package <bundle>` to verify remote
profile capture and application with a private HTTPS fixture.

Desktop Chat can start a stopped direct `llama-server` user service for the
currently selected saved loopback model. Antimatter verifies the installed unit,
its executable and GGUF files, and then checks that the unit owns the listener
and advertises the selected model before sending the prompt. The registered
service remains under systemd management when Chat is cancelled or Antimatter
exits. If Antimatter cannot verify the service or its startup would stop another
unit, the source stays unavailable until you start it externally.

HTTPS uses the system trust store and verifies the configured hostname or IP.
For an explicitly managed private CA, launch with `ANTIMATTER_CA_FILE` set to an
absolute path to its PEM trust bundle. That bundle replaces the system trust
store for the process. Provider redirects fail at the configured endpoint.

Chat shows words as they arrive, keeps reasoning apart from the saved answer,
and closes the provider connection when the user presses Stop. NIL resolves
hostnames asynchronously, enforces monotonic deadlines, and incrementally
decodes HTTP and SSE.

The conversation's **Outputs** panel opens verified text from a successful
workspace write with the system text editor, with **Code** available when no
handler opens the document. For executable outputs it opens the containing
folder. Each action checks the current conversation, its confirmed workspace,
and the recorded file revision. Older output rows without verified publication
records remain visible. Run `python3 tests/conversation_outputs.py --package <bundle>`
to exercise the local open and reveal checks.

The chat header and **Inference debug** show observed first-token latency,
provider-reported token counts, and cache reuse for OpenAI Chat, OpenAI
Responses, and Anthropic Messages. Compatible loopback OpenAI Chat engines
can also report prefill and decode timing. Buffered replies can report token
counts even when there is no observed first-token event.

**Model Library** saves named workloads for configured OpenAI Chat, OpenAI
Responses, and Anthropic Messages sources and models. Choose a workload or set
the model’s default. Standing instructions, reply and tool-call limits, and
compatible **Thinking** settings apply to the next turn. The chat header
estimates prompt use for each round, including
rounds that follow a Memory tool. Prompt Studio uses the model’s default reply
limit. Run `python3 tests/named_model_workloads.py --package <bundle>` to verify
scope, persistence, and request settings.

When the source supplies a context window or execution limit, the profile
respects it. Otherwise the model family determines the expected context,
with 8,192 tokens for an unknown model. The default reply uses a quarter
of that window, up to 32,768 tokens. MiMo and Qwen3-Coder default to at
most 16,384. The usual 512-token minimum drops to one for models with a
declared execution limit. Prepared workloads keep their fixed limits.
For Chat Completions, Antimatter checks the fitted messages, tools and
reply against the model's execution limit before sending each round.
The provider's tokenizer makes the final decision. Run
`python3 tests/model_profile_limits.py --package <bundle>` to check the
Model Library calculations offline.

Choose **Drop older turns** in a Chat workload to shorten requests
that exceed the estimated context budget. Antimatter keeps the opening, the
latest turn, and its active Memory tool exchanges. The saved conversation
keeps its complete history. Run `python3 tests/context_compaction.py --package
<bundle>` to verify the outgoing requests and saved history.

Ordinary desktop Chat defaults to **Summarize older text** when a Model Profile
has no overflow choice and its connection supports summarization. **Keep history**
keeps the foreground prompt as assembled. Summarization works with
credential-free loopback OpenAI Chat and with authenticated HTTPS OpenAI Chat,
OpenAI Responses, and Anthropic Messages. The same model and connection
summarize the excerpt with tools off. Chat then sends the summary with the
opening and latest turns, while the saved history keeps its original messages.
If the summary fails, Chat sends the fitted history with a short notice.
Run `python3 tests/v55_default_foreground_summary.py --package <bundle>` to check
the default, and `python3 tests/hosted_foreground_summary.py --package <bundle>`
to check explicit hosted summarization and source changes.

From **Settings → General → Context**, optionally summarize a plain-text Chat
during idle time using its configured model. Antimatter keeps the visible
conversation and reuses the private summary only while the source, model, and
saved prefix still match. Text Chats from configured loopback OpenAI Chat
sources may contain settled tool cards. The summary uses message text and
leaves the cards in the saved conversation. The summary survives restart and
is removed with its conversation. Run
`python3 tests/idle_compaction.py --package <bundle>` and
`python3 tests/idle_compaction_tool_history.py --package <bundle>` for idle,
restart, and stale-history checks.

## Hear when a turn finishes

In **Settings → General → Notifications**, choose a built-in sound and set its
volume. By default, Antimatter stays quiet while the finished conversation is
on screen in the focused window. Linux desktop alerts use `notify-send` and
`stdbuf` on the desktop session bus. Alerts are silent so Antimatter can play
the selected sound at the configured volume.

When the desktop supports notification actions, clicking an alert brings
Antimatter forward and opens its conversation.

The desktop file picker can adopt a WAV, MP3, Ogg, FLAC or M4A sound up to
2 MiB. Antimatter keeps a private copy so the sound continues working if you
move or remove the original.

Run `python3 tests/notifications.py` to verify the preferences, focus rules,
and alerts against a private fake D-Bus notification service.

## Use a conversation Whiteboard

Enable **Whiteboard** under **Settings → General**, then open it from the
**Desk** menu in a conversation. Add, edit, drag, and delete notes on the
canvas. Boards stay in the Antimatter profile and are removed when their
conversation is deleted. Models can read the current conversation’s board and
add, move, edit, or remove its objects. **Read only** allows reads, and
**Ask first** prompts before each model edit. Objects the model adds record
which model and turn created them.

Run `python3 tests/whiteboard.py` to verify persistence and cleanup.
`python3 tests/whiteboard_tools.py` covers model tools over OpenAI Chat,
OpenAI Responses, and Anthropic Messages.

## Keep private chat notes

Open **Chat notes** in a conversation header to write Markdown. Notes save
independently of the transcript and stay in the local profile. If another
window saves a newer revision, the editor offers both versions. Deleting a
conversation removes its notes. Run `python3 tests/chat_notes.py` to verify the
512 KiB Markdown limit, conflicts, restart, and cleanup.

## Connect chats in one project

Open **Connected chats** in the Lambda transcript controls or the classic
chat header. Search eligible titles, filter by connection or activity, and
choose **Connect** beside a chat in the same confirmed folder. Filtering
the list stays on your desktop.

A connection lets either chat's selected model search and read visible
user and assistant messages in the other chat. For example, ask it to
find a build error in your connected chats and read the surrounding
messages. Search checks the current chat and its direct connections.
Results include short excerpts and message IDs. Narrow the search to
one chat or request older pages if results were truncated.

**Read only** permits searching and reading. **Ask first** and **Full
access** also let the model queue a note for a connected chat. Notes
join active turns between steps. Use
**Continue with notes** to read queued notes in an idle chat while keeping
your existing draft. Disconnecting or changing either working folder revokes
the connection and dismisses its queued notes.

Run `python3 tests/chat_coordination.py --package <elf-package>` for grants and
v55 persistence. `tests/chat_coordination_tools.py` checks search and note
delivery across all three Chat protocols. Run
`node tests/connected_chat_search.mjs` to check both desktop interfaces.

## Export a conversation's Carbon

Double-click the Carbon ID in the conversation header, or focus it and press
**Shift+Enter**, to save a Markdown record of chat activity. The native app keeps
the latest 256 events per conversation. The record includes observed HTTP
status codes, turn outcomes, model substitutions, and Memory operations
explicitly approved in Ask mode. Desktop Chat shows the selected and reported
model when a source answers with a different model. Carbon omits both model
names, prompts, replies, credentials, error bodies, and tool arguments and results.
Deleting a conversation removes its private Carbon.

Run `python3 tests/carbon.py --package <bundle>` to check capture and export
with a private HTTPS fixture.

## Reinterpret a prompt

Choose a configured model and select **Reinterpret** in Prompt Studio. One
tool-free model request returns Markdown to the editor. **Undo** restores the
previous draft. The request does not send or save a conversation or change the
saved prompt library. The input limit is 64 KiB.

## Port status

This development build covers the renderer, native WebView startup, first-run
setup, user, appearance and desktop preferences, the Prompt Library,
conversations, drafts, sidebar groups, local and hosted text chat through
OpenAI and Anthropic protocols, and the Code workspace file tree and text editor.
Local state uses NIL’s checked JSON and durable private file APIs. Vite builds six
renderer pages. The desktop launcher opens the main page.

In **Code**, choose a folder for the current chat. The Linux desktop opens the
system folder dialog. The standalone browser preview prompts for an absolute
local path. Antimatter remembers the confirmed folder across restarts and opens
UTF-8 files up to 4 MiB. Saves preserve file permissions and check the last
read revision before replacing the file. This build supports up to 64 confirmed
folders per profile and 2,048 entries per directory listing.
With model tools enabled in native Chat, the model can list directories
inside the confirmed workspace and read UTF-8 files up to 2 MiB, including
selected line ranges.

The Explorer can create and rename files and folders. Renaming a folder keeps
its open editor buffers attached to the moved files. A rename fails when the
destination already exists. Removing a folder permanently deletes its contents
after confirmation. Linux removal refuses to cross mounted directories and
limits each removal to 100,000 entries and 128 levels of nesting.

Pull requests lists and shows details for the confirmed chat folder when it is a
Git repository root with a credential-free github.com origin. It uses the
launcher account’s existing GitHub CLI login and reads up to 100 open requests.
GitHub CLI responses are bounded by NILData’s 1 MiB JSON limit.
With Chat tools enabled in that workspace, ask for a pull request by number
to read its description and page through the diff.

The **Agents** roster includes the eleven v55 starter profiles. Create,
edit, and remove agents in the main or detached roster. Agents are private
YAML files in the active profile's `agents` directory. The roster displays
that directory below the list.
Use **Import v55 YAML** to open a saved Agent from `~/.antimatter/agents`.
Review its standing brief, model and tool permissions in the editor before
importing it. A matching Agent ID offers **Replace agent** and checks that the
current profile has the same revision shown during review.

Open **Tasks** to send a manual text request to an Agent with a configured
model. Choose **Let the router choose** to use the current Chat model to
select an Agent and explain the match. The chosen Agent's saved model still
governs execution. The task sheet streams the reply and keeps completed reports
in the profile. Stop a queued or running task from the sheet. While a manual
task is running, **Guide this agent** adds context for the next response from
its configured model. The saved report includes guidance picked up by the run.
For a named Full Agent, **Use confirmed workspace** shows the file access
approved for that task. File writes and edits stay inside the selected folder.
In **Scheduled**, choose a one-time task or a repeating minute interval. An
interval can follow the clock or start after each run completes. Daily,
Weekly, and Cron schedules use the machine's local timezone. Use the schedule
sheet to pause, resume, edit timing, and reopen the latest report.
Open a saved entry in the schedule's run history to read that run's request
and reply.
For schedules created from the desktop, the workspace control shows when file
changes are allowed on each run. That approval survives restart and is checked
against the saved workspace, Agent profile, and inference source on every run.
Under **Tell me**, choose alerts after every run, for noteworthy reports and
failures, or never. Click a desktop alert to open its saved report.

The development target is the standalone Linux x86-64 ELF interpreter.
Anomalous ABI qualification, Android device qualification and installers for
other operating systems are outside this build. Phone commands stay in the
confirmed project sandbox. Registered external llama.cpp services remain
running when Antimatter quits.

Open an imported chat group in the sidebar and use its **Import** button.
Choose individual files or a session folder to preview conversations.

| Source | Supported files |
| --- | --- |
| Claude | Extracted Claude export JSON or Claude Code session JSONL |
| Codex | Current or archived rollout JSONL |
| OpenCode | Session JSON from `opencode export` or a local database on supported desktops |
| Cursor | Markdown exports or agent transcript JSONL |
| Antigravity | `transcript.jsonl` from a recorded session |
| Gemini CLI | Session JSON or JSONL, including edits and rewinds |

On the desktop, choose **Preview local chats** to find supported histories.
Check the locations in the separate window and choose **Review chats** to
inspect them. Antimatter skips links and looks for recognized session layouts.
The newest files that fit the batch limits appear first. Select the chats
and destination project before importing. Existing chats stay unchanged.

For OpenCode, the button appears when the desktop runtime supports read-only
SQLite. The dialog shows `$XDG_DATA_HOME/opencode/opencode.db`, or
`~/.local/share/opencode/opencode.db` when the data directory is unset.
Review up to 200 recent sessions. Antimatter skips pending reverts and
recognizes sessions you already imported from JSON. Media stays unloaded.
Tool history stays local and interrupted commands do not resume. If a session
is missing, the database is busy or the button is unavailable, choose a
session JSON export instead.

Cursor, Antigravity and Gemini imports copy conversation text and leave out
structured tool details. Some Cursor transcripts mix reasoning into replies.
Choose a Markdown export to bring in the visible conversation. Check imported
text for private details before continuing a chat with a provider.

Previews expire in 15 minutes. Each batch accepts up to 200 files, 32 MiB
per file and 64 MiB in total. The preview and the updated conversation store
must each fit within 24 MiB.

Open **Settings → Profile migration** to review your previous Antimatter
installation by folder. The setup wizard also links to this page. Choose
`~/.antimatter` for conversations, About you and Agents, then the previous
application data folder for sources, model profiles, Library order, prompts,
appearance, desktop controls, assistant and notification settings. The chat
review can read `sidebar.json` from either location through a native picker.
Confirm each import and any preference replacement. Enable imported sources
and re-enter their API keys in Models. Set up engine bindings, custom sounds,
and workspace access separately.

Use **Import from Antimatter v55** on a Chat Import page to choose a copy of
`~/.antimatter/conversations.json` or the v55 profile folder. The folder
option reads matching `tool-activity` files to restore completed tool records
with their saved arguments and results. Select the conversations to restore
into the chosen project. The review identifies pinned conversations, pinned
messages, and unsent text drafts. A restored message pin opens its copied
conversation from **Pinned**. Selected text drafts of up to 64 KiB open in the
composer. Select a version 1 or 2 snapshot of up to 32 MiB. The preview can hold
up to 24 MiB of history. Set up providers, workspaces, and permissions separately
in Antimatter Next.

In **Settings → Models → Sources**, choose **Import v55 sources** and open the
v55 application data folder containing `sources.json`. Select the connections
to copy. The import keeps source IDs, compatible endpoint definitions, and
manually declared models. You can also restore the selected manual model from
`model.json` when Next has no saved choice. Imported connections stay disabled
until you select **Enable connection**. Enter API keys again where required.

Use **Import v55 model profiles** in the same pane to review `model-profiles.json`
from that folder after configuring the matching local or HTTPS Chat sources and
models. This copies named profiles, per-model defaults, request settings, and
expected node labels, including the v55 default to summarize older history.
Existing profiles keep their settings. Link engine profiles separately.

Choose **Import v55 Library order** in the same pane and open `library-order.json`.
Next keeps its saved order first and appends newly imported ranks in their v55
order, including models that are currently unavailable.

In **Settings → Appearance**, choose **Import v55 desktop settings** and open the
`desktop.json` file from your Antimatter v55 application data folder. This
restores window settings, keyboard shortcuts, and the Send click modifier.
Choose **Import v55 appearance** in the same pane to restore the theme,
accent, schedule, composer layout, and fonts from v55’s `appearance.json`.
In **Settings → About You**, choose **Import v55 profile** to load your
name, pronouns, and About You text from a selected v55 `user.json`. Review
the fields and select **Save** to apply them.

In **Prompt Studio**, use **Import from Antimatter v55** and choose your
`prompt-library.json` from v55’s application data folder. Review the prompts
and select which ones to copy. The import keeps bodies, saved variable values,
and dates. A prompt already in your library keeps its current version.
The source file can be up to 8 MiB. Select prompts that fit within Next’s
200-prompt, 1 MiB library. No provider is needed for this import.

Memory stores one Markdown file per note inside the private Antimatter profile.
The Memory page can include note summaries and instructions from a confirmed
chat folder in the next model request. Both settings are enabled by default and
can be changed in Memory.
Project notes are scoped to the confirmed folder. The instructions file is
AGENTS.md, with CLAUDE.md used when AGENTS.md is unavailable.
The native **Open** control passes the displayed instructions to the system
text editor. Previously confirmed projects with saved notes can also show and
open their instructions.
**Open folder** uses the desktop file manager through GIO when launched as a
native Antimatter window.
OpenAI Chat, OpenAI Responses, and Anthropic Messages conversations can recall
full notes. In Ask first mode, the conversation displays an approval card before
a model can save or delete a note or update the user's name or pronouns. Full
access allows those changes directly.

An interactive Antimatter Chat can pause for a question when tools are on.
Choose an option, type a reply, discuss the decision, or dismiss it. The answer
goes to the same turn. Stopping the turn closes its pending question.

**Settings → Memory → Pensieve library** manages private notes, JSON schemas,
and references. Enable **Use library in chats** to let tool-enabled conversations
in a confirmed workspace recall matching global and project entries. The
conversation distinguishes user-authored guidance from shipped reference
schemas. The experimental Pensieve runtime is off by default. If the optional
local runtime and curriculum are installed, enable Pensieve in Memory settings
to validate the installation and recall versioned references in confirmed
project conversations. A conversation can ask Pensieve to run a compile check
with the selected NIL SDK. If the project sources stay the same during the
check, Pensieve records the diagnostics and entry source. The check does not
run the project. Turning Pensieve off keeps its existing local stores.
Run `python3 tests/pensieve_library.py --package <bundle>` for local editing and
`python3 tests/pensieve_recall.py --package <bundle>` for the recall workflow.

Settings → Skills lists personal skills from `~/.antimatter/skills` and project
skills from `.agents/skills` under the confirmed chat folder. **Read skill** shows
`SKILL.md` and local resources as text. **Use in chat** inserts the skill name in
the composer draft. In the native window, a trusted Chat turn with tools enabled
can use the read-tier `read_skill` tool. It receives skill names and summaries
first, then reads the selected document or resource within its admitted folder.

Settings → Plugins imports local skill folders and stdio MCP declarations through
the native folder chooser. Review a plugin before enabling it. For a reviewed
MCP server, choose **Connect** in Tools to start its local process and inspect
its tool catalog. Disable the plugin in Plugins to close its connections.
The private registry keeps disabled plugins listed across restarts and requires
a fresh review after a manifest or MCP configuration change.

Run `python3 tests/local_skill_plugins.py --package <bundle>` to exercise the
chooser, registry, approval and text reader. Run
`python3 tests/reviewed_plugin_mcp.py --package <bundle>` for managed server
discovery, refresh and approval revocation. The connected tools can run in
a confirmed Chat workspace. Antimatter cancels an active call if the plugin
loses its review or discovery connection. Run
`python3 tests/reviewed_plugin_mcp_chat.py --package <bundle>` to verify the
separate workspace process, approval, and cancellation.

Feature Management stores applications, defaults, overrides, and recent changes
in the private profile. Enable **Local SDK** to publish the v55 protocol at the
private Unix socket shown in Features. The socket closes when disabled or when
Antimatter exits. Run `python3 tests/features.py` to exercise the dashboard,
SDK requests, and restart.

The tracked renderer keeps its named v55 bridge contract. The Matrix backend
dispatches the operations it implements. Unavailable operations return an
explicit `501` error. The browser bridge relays supported local state changes
between same-origin windows. Each model turn uses its own cursor to retrieve
ordered fragments from the Matrix host. The renderer applies the v55 composer
availability rules when a provider is disconnected or needs a key.

The private conversation store holds up to 200 threads and 31 MiB of saved
data in a separate profile from v55. The main desktop window transfers larger
conversation snapshots in bounded chunks. Inline saves and import commits retain
the 24 MiB limit. The v55 transcript import copies the conversations you select
into the Next profile.

Chat autosaves return a compact receipt with the committed revisions and
confirmed workspace bindings. The desktop keeps its current messages and
drafts in memory. Explicit saves and reloads still return the full snapshot.

The desktop opens completed tool details on demand. It caches checked arguments
and results in the private desktop session against the saved conversation
revision. A native desktop checkpoint can move one large completed workspace
read result per conversation into private storage after the checkpoint is
confirmed. Existing inline transcripts remain readable and model request
history continues to use the same messages.
