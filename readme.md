# Antimatter for Anomalous

Antimatter brings model conversations, source files and a terminal into
one desktop workspace. You can keep a chat beside the code it refers to,
switch to a focused transcript and return to the same draft while a reply
is still coming in.

This repository contains **Antimatter Next**, the Matrix and Ny port of
[Antimatter](https://github.com/exec-software/exec-antimatter) for
[Anomalous](https://github.com/exec-software/exec-anomalous). Its current
desktop runs on x86-64 Linux using the NIL interpreter and WebKitGTK.
The [hosted A2E build](docs/a2e.md) tests signed application delivery and
startup. The full desktop still runs on Linux.

[Build the renderer](#build-the-renderer) · [Linux desktop](#run-the-linux-development-build) ·
[User and developer guide](docs/guide.md) · [Port status](docs/guide.md#port-status) ·
[Support Execute Software on Ko-fi](https://ko-fi.com/execsoftware)

## Work in Antimatter

New profiles start with **Atoma**. You can change the assistant’s name and
working style under **Settings → General → Your assistant**. Existing profiles
keep their settings. [How the assistant profile works](docs/guide.md#choose-your-assistant)

| Task | Where to start |
| --- | --- |
| Connect a model | Open **Settings → Models**, add a source and test its connection. [Configure a provider](docs/guide.md#connect-a-model). |
| Arrange the desktop | Press **Ctrl+O** in Lambda to open the launcher. Choose **Chat** for the transcript and composer or **Focus** for the transcript alone. [Switch interfaces](docs/guide.md#choose-the-desktop). |
| Start a project | In **Code**, choose **New project** and select Ny, Matrix or both. [Set up a development SDK](docs/guide.md#work-with-nil-projects-and-files) to build, run and debug. |
| Review changes | [Open a local workspace](docs/guide.md#review-a-local-workspace) or [arrange files on a board](docs/guide.md#arrange-source-files-on-the-board). |

Lambda and the classic interface share conversations and active requests.
To try the classic interface, open **Settings → Interface** in the Core
toolbar. Review Matrix card source before running it. The program runs
locally with your account's permissions.

## Build the renderer

Use Git, Node.js 22 and npm. You can build the interface from this checkout
without installing the desktop SDK or downloading model weights.

```sh
git clone https://github.com/exec-software/exec-anomalous-reliquary-antimatter.git
cd exec-anomalous-reliquary-antimatter
npm ci
npm run build
```

The build type-checks the TypeScript sources and writes six HTML entry
points and their assets to `dist/`. The main page is `dist/index.html`.
Chat, file access and terminal sessions require the application host.

## Run the Linux development build

The desktop uses matching builds of
[NIL Framework](https://github.com/exec-software/exec-nilf),
[NIL Web](https://github.com/exec-software/exec-nilf-web) and
[NIL WebView](https://github.com/exec-software/exec-nilf-webview).
Clone NIL with `--recurse-submodules`. For an existing checkout, run
`git submodule update --init --recursive` inside the framework repository.
Use the [tested public revisions and build flags](docs/guide.md#select-the-desktop-sdk)
while the framework and Web reviews are open. Djinn can bootstrap with
a smaller set of dependencies.
Check the [SDK requirements](docs/guide.md#sdk-prerequisites) and
[Linux packages](docs/guide.md#run-the-linux-development-build) before
building. The desktop uses GTK4 and WebKitGTK 6.0.

After installing the renderer dependencies and configuring the SDK paths,
run these commands from the repository root.

```sh
./setup.sh
.execute/djinn.an inspect
.execute/djinn.an build linux
./artifacts/current/linux/antimatter
```

To try a separate profile, launch with
`ANTIMATTER_INSTANCE=preview ./artifacts/current/linux/antimatter`.
If you already have a standalone Linux archive, follow the
[installation and update guide](docs/guide.md#run-the-standalone-elf-build).

## Verify a desktop package

With Python 3 and a built Linux package, run the package checks against
the directory produced by Djinn.

```sh
python3 tests/elf_package.py --package artifacts/current/linux
```

The [desktop checks](docs/guide.md#check-desktop-chat) use disposable
profiles and local providers. See [Dimension integration](docs/dimension.md)
for storage and packaging details. You can [build Particle](particle/README.md)
and [continue a desktop chat in the terminal](docs/guide.md#continue-desktop-chat-from-particle).
Shared history uses the primary profile. Named profiles stay separate.

## Contributing and license

Meet the [contributors](contributors.md) and read the
[contribution guide](contributing.md) before submitting changes.
Keep credentials, local profiles and model files outside Git. Antimatter
Next is distributed under the [MIT License](license). See the
[project notice](notice.md) for attribution and dependency details.
