"""Exercise durable paired creation identity across expiry and process death."""

import argparse
from concurrent.futures import ThreadPoolExecutor
from contextlib import contextmanager
from hashlib import sha256
import http.client
import json
import os
from pathlib import Path
import signal
import subprocess
import sys
from tempfile import TemporaryDirectory

from desktop_window_actions import until
from elf_package import bridge, private_env, unused_port
from image_preview import choose
from keyring import keyring_daemon
from movie_media import private_dir, put_private
from movie_workbench import OWNER
from remote_metadata_receipts import STOP_AT_SELECTOR, host, running
from remote_effect_fixtures import command_key, effect_record, page_prefix
from remote_readonly import pair
from remote_tls_host import network
from remote_turn_cancel import seed_receipts
from workspace_bridge import create_threads


class CreationFixture:
    def __init__(self, bundle, room):
        self.bundle, self.room = bundle, room
        self.profile = private_dir(room / "profile")
        self.exchange = private_dir(room / "exchange")
        self.workspace = private_dir(room / "Creation workspace")
        self.snapshot_file = self.profile / "conversations.json"
        put_private(self.exchange / "window-authority", OWNER.encode())
        put_private(self.exchange / "remote-pairing-window", b"f" * 48)
        self.environment = os.environ | {"ANTIMATTER_STATE_DIR": str(self.profile), "ANTIMATTER_FOLDER_EXCHANGE": str(self.exchange),
                                         "ANTIMATTER_KEYRING": "on"}
        with running(bundle, room, self.environment) as (main, _):
            create_threads(main, "primary")
            choose(main, self.exchange, "primary", self.workspace)
            self.port = unused_port()
            self.pin = host(main, self.port)
            self.owner = pair(main, self.port, self.pin, self.exchange, ["chat"])
            self.other = pair(main, self.port, self.pin, self.exchange, ["chat"])
            boot = self.bootstrap()
            self.scope = {"protocolVersion": 1, "workspaceId": boot["workspace"]["id"], "projectId": boot["projects"][0]["id"]}
        self.command = self.scope | {"commandId": "original-create", "kind": "thread.create",
                                     "payload": {"clientThreadId": "owner-client-thread", "title": "One paired conversation"}}
        self.receipt_route = "/v1/commands/" + self.command["commandId"]
        self.effect_key = sha256((self.owner.split(".", 1)[0] + "\n" + self.command["commandId"]).encode()).hexdigest()

    @contextmanager
    def run(self, bundle=None, extra=None):
        env = self.environment | (extra or {})
        with running(bundle or self.bundle, self.room, env) as (main, proc):
            self.port = unused_port()
            host(main, self.port, self.pin)
            yield main, proc

    def api(self, method, route, *, body=None, status=200, device=None):
        return network(self.port, method, route, pin=self.pin, fields={"Authorization": "Bearer " + (device or self.owner)},
                       body=body, status=status)

    def submit(self, command=None, *, status=202, device=None):
        return self.api("POST", "/v1/commands", body=command or self.command, status=status, device=device)

    def bootstrap(self):
        return self.api("GET", "/v1/bootstrap?threadId=primary")

    def snapshot(self):
        return json.loads(self.snapshot_file.read_bytes())

    def rewrite_snapshot(self, snapshot):
        replacement = self.snapshot_file.with_suffix(".staged-json")
        put_private(replacement, json.dumps(snapshot).encode())
        replacement.replace(self.snapshot_file)

    def expire(self, command_id):
        state = self.snapshot()
        store = state["remoteThreadReceipts"]
        hot = store if isinstance(store, list) else store["hot"]
        row = next(row for row in hot if row["commandId"] == command_id)
        row["outcome"]["updatedAt"] -= 8 * 24 * 60 * 60 * 1000
        self.rewrite_snapshot(state)
        return row

    def delete(self, thread_id):
        created = next(row for row in self.bootstrap()["conversations"] if row["id"] == thread_id)
        assert self.submit(self.scope | {"commandId": "delete-created", "kind": "thread.delete", "expectedThreadRevision": created["revision"],
                                         "payload": {"threadId": thread_id}})["outcome"]["state"] == "applied"

    def rename(self, command_id):
        thread = self.bootstrap()["selectedThread"]
        return self.submit(self.scope | {"commandId": command_id, "kind": "thread.rename", "expectedThreadRevision": thread["revision"],
                                         "payload": {"threadId": thread["id"], "title": command_id}})

    def host_ids(self):
        return {row["id"] for row in self.snapshot()["threads"]}


def verify_expired(fixture, thread_id, original_fingerprint):
    assert fixture.api("GET", fixture.receipt_route, status=404)["error"]["code"] == "NOT_FOUND"
    assert fixture.api("GET", fixture.receipt_route, status=404, device=fixture.other)["error"]["code"] == "NOT_FOUND"
    changed = fixture.command | {"payload": fixture.command["payload"] | {"title": "Changed expired creation"}}
    assert fixture.submit(changed, status=409)["error"]["code"] == "IDEMPOTENCY_CONFLICT"
    before = fixture.host_ids()
    assert thread_id not in before
    renewed = fixture.submit()
    assert renewed["replayed"] is False and renewed["outcome"]["state"] == "applied"
    assert renewed["receipt"]["result"] == {"clientThreadId": fixture.command["payload"]["clientThreadId"], "threadId": thread_id}
    assert fixture.api("GET", fixture.receipt_route) == renewed["outcome"]
    assert fixture.host_ids() == before
    record = effect_record(fixture.profile, fixture.snapshot()["remoteThreadReceipts"], fixture.owner, fixture.command["commandId"])["creation"]
    assert record["fingerprint"] == original_fingerprint and record["threadId"] == thread_id
    return renewed


def verify_crash(package, legacy, room, probe, phase):
    fixture = CreationFixture(package, room)
    armed, reached = room / "armed", room / "reached"
    extra = {"LD_PRELOAD": str(probe), "AM_RECEIPT_TEST_PHASE": phase, "AM_RECEIPT_TEST_ARMED": str(armed),
             "AM_RECEIPT_TEST_REACHED": str(reached)}
    with fixture.run(extra=extra) as (_, process):
        put_private(armed, b"")
        with ThreadPoolExecutor(max_workers=1) as caller:
            interrupted = caller.submit(fixture.submit)
            until(reached.is_file, f"creation commit boundary {phase}", timeout=20)
            state = fixture.snapshot()
            if phase == "before":
                assert "remoteThreadReceipts" not in state and fixture.host_ids() == {"primary"}
            else:
                history = state["remoteThreadReceipts"]
                provisional = effect_record(fixture.profile, history, fixture.owner, fixture.command["commandId"])["creation"]["threadId"]
                assert history["version"] == 4 and fixture.host_ids() == {"primary", provisional}
            process.kill()
            assert process.wait(timeout=5) == -signal.SIGKILL
            try:
                interrupted.result(timeout=5)
            except (OSError, http.client.HTTPException):
                pass
            else:
                raise AssertionError("Interrupted creation returned a response at the commit boundary")

    with fixture.run() as (_, _):
        created = fixture.submit()
        thread_id = created["receipt"]["result"]["threadId"]
        assert created["replayed"] == (phase == "after")
        if phase == "after":
            assert thread_id == provisional
        assert fixture.host_ids() == {"primary", thread_id}
        fixture.delete(thread_id)
        other_command = fixture.command | {"commandId": "different-command"}
        assert fixture.submit(other_command, status=409)["error"]["code"] == "CLIENT_THREAD_CONFLICT"
    original = fixture.expire(fixture.command["commandId"])
    with fixture.run() as (_, _):
        renewed = verify_expired(fixture, thread_id, original["fingerprint"])

    if phase == "after":
        with fixture.run() as (_, _):
            assert fixture.submit() == renewed | {"replayed": True}
        fixture.expire(fixture.command["commandId"])
        with fixture.run() as (main, _):
            other_creation = fixture.submit(other_command)
            assert other_creation["receipt"]["result"]["threadId"] != thread_id
            assert fixture.submit(status=409)["error"]["code"] == "CLIENT_THREAD_CONFLICT"
            observer = fixture.submit(device=fixture.other)
            assert observer["receipt"]["result"]["threadId"] != thread_id and not observer["replayed"]
            bridge(main, "remote:device-revoke", OWNER, fixture.owner.split(".", 1)[0])
            assert fixture.submit(status=401)["error"]["code"] == "UNAUTHORIZED"
    if legacy and phase == "before":
        with fixture.run(legacy) as (main, _):
            assert fixture.submit(status=500)["error"]["code"] == "INTERNAL"
            assert fixture.api("GET", "/v1/bootstrap", status=500)["error"]["code"] == "INTERNAL"
            state = fixture.snapshot()
            bridge(main, "conversations:save", {"version": 1, "activeThreadId": "primary"})
            assert "remoteThreadReceipts" not in bridge(main, "conversations:load")
            assert fixture.snapshot()["remoteThreadReceipts"] == state["remoteThreadReceipts"]

    if phase == "before":
        index = fixture.snapshot()["remoteThreadReceipts"]["effectIndex"]
        prefix = page_prefix(index, fixture.effect_key)
        chosen = next(f"blocked-create-{i}" for i in range(4096) if page_prefix(index, command_key(fixture.owner, f"blocked-create-{i}")) == prefix)
        selector = index["pages"][prefix]
        damaged = fixture.profile / "remote-effect-index" / f"{prefix}-{selector['slot']}.json"
        put_private(damaged, damaged.read_bytes() + b" ")
        with fixture.run() as (main, _):
            assert fixture.api("GET", fixture.receipt_route)["receipt"]["result"]["threadId"] == thread_id
            assert fixture.submit(other_command | {"commandId": chosen}, status=503)["error"]["code"] == "HOST_BUSY"
            assert fixture.bootstrap()["selectedThread"]["title"] == "primary"
            assert "remoteThreadReceipts" not in bridge(main, "conversations:load")


def verify_backfill(package, legacy, room, archive):
    fixture = CreationFixture(legacy, room)
    with fixture.run() as (_, _):
        created = fixture.submit()
        thread_id = created["receipt"]["result"]["threadId"]
        fixture.delete(thread_id)
        if archive:
            initial = fixture.snapshot()["remoteThreadReceipts"]
            synthetic = seed_receipts(fixture.profile)
            state = fixture.snapshot()
            state["remoteThreadReceipts"] = initial + synthetic[:384 - len(initial)]
            fixture.rewrite_snapshot(state)
            fixture.rename("ordinary-metadata-pressure")
            assert fixture.snapshot()["remoteThreadReceipts"]["version"] == 1
    original = fixture.expire(fixture.command["commandId"])
    with fixture.run(package) as (_, _):
        assert fixture.api("GET", fixture.receipt_route, status=404)["error"]["code"] == "NOT_FOUND"
        fixture.rename("first-write-with-aged-create")
        history = fixture.snapshot()["remoteThreadReceipts"]
        assert history["version"] == 4 and bool(history["slot"]) == archive
        assert all(row["commandId"] != fixture.command["commandId"] for row in history["hot"])
        assert effect_record(fixture.profile, history, fixture.owner, fixture.command["commandId"])["creation"]["threadId"] == thread_id
    with fixture.run(package) as (_, _):
        verify_expired(fixture, thread_id, original["fingerprint"])


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--package", type=Path, required=True)
    parser.add_argument("--legacy", type=Path, help="Exact predecessor with unarchived command history")
    parser.add_argument("--legacy-archive", type=Path, help="Exact predecessor that publishes version-1 cold archives")
    parser.add_argument("--isolated", type=Path)
    args = parser.parse_args()
    bundle = args.package.resolve(strict=True)
    legacy = args.legacy.resolve(strict=True) if args.legacy else None
    legacy_archive = args.legacy_archive.resolve(strict=True) if args.legacy_archive else None
    if args.isolated:
        scratch = args.isolated
        source, probe = scratch / "selector.c", scratch / "selector.so"
        source.write_text(STOP_AT_SELECTOR)
        subprocess.run(["cc", "-shared", "-fPIC", "-o", probe, source, "-ldl"], check=True, timeout=20)
        with keyring_daemon():
            for phase in ("before", "after"):
                verify_crash(bundle, legacy, private_dir(scratch / phase), probe, phase)
                print(f"Creation and its durable identity remained atomic after SIGKILL {phase} publication.", flush=True)
            if legacy:
                verify_backfill(bundle, legacy, private_dir(scratch / "ordinary"), archive=False)
                print("Expired creation identities carried forward from ordinary history without recreating deleted threads.", flush=True)
            if legacy_archive:
                verify_backfill(bundle, legacy_archive, private_dir(scratch / "archived"), archive=True)
                print("Expired creation identities carried forward from a real version-1 archive without recreating deleted threads.", flush=True)
    else:
        with TemporaryDirectory(prefix="antimatter-creation-effects-") as temporary:
            room = Path(temporary)
            subprocess.run(["dbus-run-session", "--", sys.executable, Path(__file__).resolve(), "--package", bundle,
                            "--isolated", room, *(["--legacy", legacy] if legacy else []),
                            *(["--legacy-archive", legacy_archive] if legacy_archive else [])],
                           env=private_env(room / "env"), check=True, timeout=220)
