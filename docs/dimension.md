# Antimatter Next and Dimension

The package ID is `co.antimatter.next`. Both desktop bundles install the
declaration at `share/antimatter/antimatter.nildata`. Launcher uses the same
declaration from `lambda/dimension/antimatter.nildata` at build time. Editing
the installed declaration cannot register executable code in the renderer.

## Views and modules

The default **Desk** retains Antimatter's full layout. The Dimension projection
lists the three conversation cards in columns. **Chat** pairs the transcript
and composer. **Focus** shows the transcript alone. All three use the current
conversation. Changing the view never submits a message.

| Module | Declaration |
| --- | --- |
| `co.antimatter.next.conversations` | Sends a conversation on `chosen` |
| `co.antimatter.next.transcript` | Receives a `conversation` and exposes `reply` text |
| `co.antimatter.next.composer` | Receives `prefill` text and exposes `sent` text |
| `co.antimatter.next.settings` | Declares `select-interface` with the `preferences.write` requirement |

The hosted renderer checks the declared port IDs, directions and types
against the same definitions used by the wiring editor. It also checks
restored connections for missing ports, incompatible types and cycles.

On **Desk** and new **Chat** layouts, a completed reply offers **Insert into
draft** in the composer. It appends the text after any existing draft and
keeps attachments. Dismiss the offer with the adjacent close button. Saved
arrangements keep their own wiring. To add this connection to an older Chat
layout, connect **Transcript → Reply** to **Composer → Prefill** in **Wiring**.

**Sent** carries the text of an accepted composer submission. **Reply** carries
the completed foreground response. Neither output replays history, exposes
tool records or publishes thinking, attachment data or partial responses.
Changing conversations or views clears private values. A connected Note
can display them locally without writing them into its saved properties.
The Send card blocks private values, including ones relayed through a Note.
The wiring inspector shows a private marker in place of the text.

The hosted desktop binds `co.antimatter.next.settings:select-interface` to
the live window authority. It accepts one object containing only `surface`
with value `lambda` or `legacy`. A denied desktop call stops there. Only
the standalone browser server accepts `surface:set`. The desktop rejects
that route even after its window has retired. Neither a package
declaration nor a channel message supplies authority. Cross-application port
routing and third-party verb invocation still require a trusted host binding.

## Profile ownership

The Matrix service opens one Dimension store per host in a private
`dimension-settings` directory with mode `0700`. It binds the settings module
to the unnamed context `default` or to `instance-` followed by the exact
instance name, including `instance-a2e` and `instance-default`. The server
chooses the context. A renderer cannot supply a different one.

Only the initial context may read the previous `desktop-surface.json` and
`lambda-layout.json` when the corresponding scoped preference is missing.
Subsequent changes take precedence over that read-only fallback. Keep separate
state directories for independently running hosts. A failed store open
leaves the classic interface available and prevents preference writes.

The store holds the interface choice and a compact `v1.` reference for the
layout. Each layout is a separate private JSON file of up to 900 KiB.
Its name is derived from the context and reference. The service checks the
directory identity, file permissions and content digest before reading it.
It creates the new file before replacing the reference and then attempts
to remove the previous file. A stale writer must reload the latest version.
Lambda merges changes to independent keys and warns when two windows change
the same arrangement library.

## Reproducing the checks

The standalone build includes an unmodified MIT-licensed copy of Dimension's
`code/anomalous.settings/open.ny` at `backend/anomalous/settings.ny` so the
ELF build also works offline. Its SHA-256 is
`3382194064710888213ade8bae2b51d216d55f7525bdc60991c9599c8ab289ae`.
Update the copy and digest together when adopting a new SDK.

From the Next checkout, set `DIMENSION_ROOT` to the Dimension checkout and
`BUNDLE` to the extracted Linux desktop directory. Use the project's Node
runtime and a local Chrome installation for the renderer tests.

```sh
cmp backend/anomalous/settings.ny "$DIMENSION_ROOT/code/anomalous.settings/open.ny"
cmp lambda/dimension/antimatter.nildata "$BUNDLE/share/antimatter/antimatter.nildata"
NIL_SDK="$DIMENSION_ROOT/.execute/toolchain/nil-sdk/bin" \
  "$DIMENSION_ROOT/dimension" reactor "$BUNDLE/share/antimatter/antimatter.nildata"
python3 tests/dimension_application.py --dimension "$DIMENSION_ROOT" --package "$BUNDLE"
node tests/dimension_views.mjs
node tests/dimension_interface.mjs
node tests/lambda_storage.mjs
python3 tests/dimension_settings.py --package "$BUNDLE"
python3 tests/dimension_launcher.py "$BUNDLE"
```

The SDK test plans all five Chat ports and binds a one-use interface
approval to the declared module, action, arguments, profile and target
generation. A test host also rotates the session, checks its private
receipts and verifies that revocation prevents further use.
The running desktop still checks its own live window authority. Native
Anomalous desktop qualification requires a separate guest run.

To test both real windows without a VM, set `A2E_BUNDLE` to the extracted
signed A2E directory. This check opens both launchers under a private X11
display using the same temporary home. It changes the A2E interface, checks
Linux kept its own setting, restarts A2E twice and rejects the previous
window's authority on every launch.

```sh
dbus-run-session -- xvfb-run -a -s "-screen 0 1440x960x24 -nolisten tcp" \
  python3 tests/desktop_interface_restart.py "$BUNDLE" "$A2E_BUNDLE"
```
