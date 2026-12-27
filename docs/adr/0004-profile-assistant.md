# 0004 · Remember the main assistant per profile

Proposed on 2026-12-27 for the Linux desktop and the signed setup reader.

## Problem

A new installation should introduce Atoma. Changing a fallback alone would
also rename existing assistants. First launch can end before the wizard
finishes, leaving enough incidental files to look like an upgrade. The
editor previously supplied an independent name, and the model could receive
a different identity from the one displayed in Chat.

## Decision

Under the profile lock, check for setup, user, conversation and provider
records before the renderer starts. Create a private setup file exclusively
when all are absent. Keep the incomplete decision across restarts. Read
version-one records and Next records, validate assistant fields, and expose
only the public setup state. A missing record on upgrade, an unreadable
entry or invalid assistant data falls back to Antimatter with no personality.
Reading those profiles never repairs or rewrites them.

Keep a zero-argument default in the signed Matrix edition. The desktop
reads the host's saved name for Chat, the workbench and the editor. Compose
the main assistant's identity once ahead of workload and conversation
instructions before fitting the request to the context window. Preserve
separate roles for summaries, rewrites and specialist agents. A generic
Antimatter profile with no personality sends no identity text.

## Tradeoffs

The marker check favors preserving a profile when its history is uncertain.
A genuinely new profile needs a writable private directory. The brief
uses some of the model's input budget and the selected provider receives
it. Model permissions and persisted conversation messages remain unchanged.
Matrix and TypeScript each need a copy of the release default so a signed
reader and an offline renderer can start independently.

## Verification

Run the following from a checkout with renderer dependencies and a paired
Djinn build. Use a disposable X11 session for the desktop checks.

```sh
node tests/assistant_setup.mjs
linux=artifacts/current/linux
python3 -B tests/assistant_setup.py --package "$linux"
python3 -B tests/named_instances.py --package "$linux" --gui
python3 -B tests/model_workloads.py --package "$linux"
python3 -B tests/named_model_workloads.py --package "$linux"
python3 -B tests/a2e_compare.py "$linux" artifacts/current/anomalous --gui
```

Check that restarting an unfinished profile resumes setup and that editing
one profile leaves a second profile unchanged. Restart after completing
setup and verify that interactive Chat uses the saved identity even without
a thread ID. Reading the profile and sending those turns must leave the
setup file unchanged. Compare the signed setup
result with Linux. Verify the exact Chat, Responses and Messages inputs
including the case where the identity exceeds a tiny context window.
