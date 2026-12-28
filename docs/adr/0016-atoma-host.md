# 0016 · Run the paired workspace and scheduler without a desktop

Proposed on 2026-12-27 for standalone Linux.

## Problem

Paired conversations and scheduled tasks need a running owner. Desktop
startup waits for a window before restoring the listener. Browser mode
has a local HTTP bridge and intentionally leaves Remote disabled. Two
owners of one profile could race to update a chat or run a task twice.

## Decision

Accept `--atoma-host` as a distinct launch mode on Linux. Pass the choice
as a program argument. Require the ordinary profile, its exclusive server
lock, a saved enabled Remote configuration and the operating-system keyring.
Use the existing listener, device records, workspace grants and TLS identity.
Reject named instances. Never create a browser listener, desktop exchange
or new pairing UI in host mode.

Wait for the authenticated listener to start before advancing scheduled
tasks or reporting readiness. Use the same provider, workspace review,
paired inference and agent code as the desktop. Exit through the shared
cleanup path if the listener fails. Retain desktop-only controls, the
confirmed phone workspace sandbox and the private scope of steering notes.
Only the assistant's display name is added to authenticated bootstrap
responses. Model requests use the main profile's identity.

## Tradeoffs

Stop the host before editing that profile on the desktop. Keyring access
can depend on an active login session. The host cannot grant new workspaces,
capture local voice input or satisfy prompts requiring the desktop. Jobs
interrupted by a crash can retry under the existing scheduler rules. The
optional user service delegates normal shutdown to the launcher and allows
time for owned workers to retire.

## Verification

Build with `.execute/djinn.an build linux`, then run the checks below with
Chrome, a session bus and a disposable keyring available.

```sh
node tests/assistant_setup.mjs
python3 -B tests/atoma_host.py --package artifacts/current/linux
python3 -B tests/remote_host_restart.py --package artifacts/current/linux
```

The isolated test holds the browser port unavailable. It checks rejected
starts, lock contention, a scheduled report, repeated launches, the same
device and certificate pin, and a streamed phone turn visible on reopening.
The desktop restart test checks the separate window-authorized restore
path. The sample user unit is opt-in and uses the installed Next launcher.
