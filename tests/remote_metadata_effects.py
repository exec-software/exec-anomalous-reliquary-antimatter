"""Qualify paired metadata identity after receipt expiry and atomic publication."""

import argparse
from concurrent.futures import ThreadPoolExecutor
from hashlib import sha256
import http.client
import json
from pathlib import Path
import signal
import subprocess
import sys
from tempfile import TemporaryDirectory
import time

from desktop_window_actions import until
from elf_package import bridge, private_env
from image_preview import choose
from keyring import keyring_daemon
from movie_media import private_dir, put_private
from movie_workbench import OWNER
from remote_creation_effects import CreationFixture
from remote_effect_fixtures import command_key, effect_record, page_prefix
from remote_metadata_receipts import STOP_AT_SELECTOR
from remote_turn_cancel import seed_receipts
from workspace_bridge import create_threads


def command_for(fixture, command_id, kind, thread_id, payload=None, *, device=None):
    thread = fixture.api("GET", "/v1/threads/" + thread_id, device=device)
    return fixture.scope | {"commandId": command_id, "kind": kind, "expectedThreadRevision": thread["revision"],
                             "payload": {"threadId": thread_id} | (payload or {})}


def witnesses(fixture, command_id):
    row = effect_record(fixture.profile, fixture.snapshot()["remoteThreadReceipts"], fixture.owner, command_id)
    return [row["metadata"]] if row else []


def committed_rows(fixture):
    return {row["id"]: row for row in fixture.snapshot()["threads"]}


def verify_commands(package, room):
    fixture = CreationFixture(package, room)
    with fixture.run() as (main, _):
        create_threads(main, "primary", "pin-target", "model-target", "delete-target", "survivor", "no-op")
        for thread in ("primary", "pin-target", "model-target", "delete-target", "survivor", "no-op"):
            choose(main, fixture.exchange, thread, fixture.workspace)
        bridge(main, "providers:add", {"id": "metadata-fixture", "name": "Metadata fixture", "kind": "openai-compatible",
                                      "protocol": "openai-chat", "baseUrl": "http://127.0.0.1:9/v1", "apiKey": "",
                                      "models": [{"id": "initial", "name": "Initial"}, {"id": "alternative", "name": "Alternative"}]})
        creation = fixture.submit()
        commands = (
            command_for(fixture, "expired-rename", "thread.rename", "primary", {"title": "Original rename"}),
            command_for(fixture, "expired-pin", "thread.set_pinned", "pin-target", {"pinned": True}),
            command_for(fixture, "expired-model", "thread.set_model", "model-target",
                        {"model": {"providerId": "metadata-fixture", "modelId": "initial"}}),
            command_for(fixture, "expired-delete", "thread.delete", "delete-target"),
        )
        for command in commands:
            result = fixture.submit(command)
            assert result["outcome"]["state"] == "applied" and not result["replayed"]
            assert fixture.submit(command) == result | {"replayed": True}
        no_op = command_for(fixture, "expired-noop", "thread.rename", "no-op", {"title": "no-op"})
        fixture.submit(no_op)
        assert fixture.scope["projectId"] == fixture.bootstrap()["selectedThread"]["projectId"]
        assert "delete-target" not in committed_rows(fixture)
        snapshot = committed_rows(fixture)

    original = {command["commandId"]: fixture.expire(command["commandId"])["fingerprint"] for command in (*commands, no_op)}
    with fixture.run() as (main, _):
        for command in commands:
            identifier = command["commandId"]
            route = "/v1/commands/" + identifier
            assert fixture.api("GET", route, status=404)["error"]["code"] == "NOT_FOUND"
            assert fixture.api("GET", route, status=404, device=fixture.other)["error"]["code"] == "NOT_FOUND"
            deleted = command["kind"] == "thread.delete"
            assert fixture.submit(command, status=404 if deleted else 409)["error"]["code"] == ("NOT_FOUND" if deleted else "REVISION_CONFLICT")
            if deleted:
                changed = command_for(fixture, identifier, command["kind"], "survivor")
            else:
                changed_fields = {"thread.rename": {"title": "Replacement"}, "thread.set_pinned": {"pinned": False},
                                  "thread.set_model": {"model": {"providerId": "metadata-fixture", "modelId": "alternative"}}}
                changed = command_for(fixture, identifier, command["kind"], command["payload"]["threadId"], changed_fields[command["kind"]])
            assert fixture.submit(changed, status=409)["error"]["code"] == "IDEMPOTENCY_CONFLICT"
            row, = witnesses(fixture, identifier)
            assert row["fingerprint"] == original[identifier]
        assert committed_rows(fixture) == snapshot and fixture.submit() == creation | {"replayed": True}

        cursor = fixture.bootstrap()["cursor"]
        assert fixture.api("GET", "/v1/commands/expired-noop", status=404)["error"]["code"] == "NOT_FOUND"
        result = fixture.submit(no_op)
        assert result["outcome"]["state"] == "applied" and not result["replayed"]
        assert fixture.api("GET", "/v1/commands/expired-noop") == result["outcome"]
        assert committed_rows(fixture) == snapshot and fixture.bootstrap()["cursor"] == cursor
        assert fixture.submit(command_for(fixture, commands[0]["commandId"], "thread.rename", "survivor", {"title": "Other device"}),
                              device=fixture.other)["outcome"]["state"] == "applied"
    with fixture.run() as (main, _):
        bridge(main, "remote:device-revoke", OWNER, fixture.owner.split(".", 1)[0])
        assert fixture.submit(commands[0], status=401)["error"]["code"] == "UNAUTHORIZED"
        assert fixture.api("GET", "/v1/threads/primary", device=fixture.other)["title"] == "Original rename"
        assert fixture.api("GET", "/v1/threads/survivor", device=fixture.other)["title"] == "Other device"
    index = fixture.snapshot()["remoteThreadReceipts"]["effectIndex"]
    prefix = page_prefix(index, command_key(fixture.owner, commands[0]["commandId"]))
    selector = index["pages"][prefix]
    damaged = fixture.profile / "remote-effect-index" / f"{prefix}-{selector['slot']}.json"
    put_private(damaged, damaged.read_bytes() + b" ")
    with fixture.run() as (main, _):
        blocked_id = next(f"blocked-rename-{i}" for i in range(4096)
                          if page_prefix(index, command_key(fixture.other, f"blocked-rename-{i}")) == prefix)
        proposal = command_for(fixture, blocked_id, "thread.rename", "primary", {"title": "Must stay unchanged"}, device=fixture.other)
        assert fixture.submit(proposal, status=503, device=fixture.other)["error"]["code"] == "HOST_BUSY"
        assert fixture.api("GET", "/v1/threads/primary", device=fixture.other)["title"] == "Original rename"
        assert "remoteThreadReceipts" not in bridge(main, "conversations:load")


def verify_crash(package, predecessor, room, phase, probe):
    fixture = CreationFixture(package, room)
    with fixture.run() as (_, _):
        fixture.submit()
        rename = command_for(fixture, "rename-at-crash", "thread.rename", "primary", {"title": "Published once"})
        before = fixture.snapshot()
        creation = effect_record(fixture.profile, before["remoteThreadReceipts"], fixture.owner, fixture.command["commandId"])
    armed, stopped = room / "armed", room / "reached"
    extra = {"LD_PRELOAD": str(probe), "AM_RECEIPT_TEST_PHASE": phase,
             "AM_RECEIPT_TEST_ARMED": str(armed), "AM_RECEIPT_TEST_REACHED": str(stopped)}
    with fixture.run(extra=extra) as (_, process):
        put_private(armed, b"")
        with ThreadPoolExecutor(max_workers=1) as caller:
            attempted = caller.submit(fixture.submit, rename)
            until(stopped.is_file, f"metadata publication {phase}", timeout=20)
            snapshot = fixture.snapshot()
            if phase == "before":
                assert snapshot == before and snapshot["remoteThreadReceipts"]["version"] == 4
            else:
                history = snapshot["remoteThreadReceipts"]
                row, = witnesses(fixture, rename["commandId"])
                assert history["version"] == 4
                assert effect_record(fixture.profile, history, fixture.owner, fixture.command["commandId"]) == creation
                assert committed_rows(fixture)["primary"]["title"] == "Published once"
                assert row["fingerprint"] == history["hot"][-1]["fingerprint"]
            process.kill()
            assert process.wait(timeout=5) == -signal.SIGKILL
            try:
                attempted.result(timeout=5)
            except (OSError, http.client.HTTPException):
                pass
            else:
                raise AssertionError("The stopped selector commit sent a response")
    with fixture.run() as (_, _):
        assert fixture.submit(rename)["replayed"] == (phase == "after")
        assert committed_rows(fixture)["primary"]["title"] == "Published once"
    if predecessor and phase == "after":
        with fixture.run(predecessor) as (main, _):
            assert fixture.submit(rename, status=500)["error"]["code"] == "INTERNAL"
            assert fixture.api("GET", "/v1/bootstrap", status=500)["error"]["code"] == "INTERNAL"
            protected = fixture.snapshot()["remoteThreadReceipts"]
            bridge(main, "conversations:save", {"version": 1, "activeThreadId": rename["payload"]["threadId"]})
            assert "remoteThreadReceipts" not in bridge(main, "conversations:load")
            assert fixture.snapshot()["remoteThreadReceipts"] == protected


def expire_archived(fixture, command):
    state = fixture.snapshot()
    history = state["remoteThreadReceipts"]
    file = fixture.profile / "remote-command-archive" / f"receipts-{history['slot']}.json"
    cold = json.loads(file.read_bytes())
    entry = next(row for row in cold if row["commandId"] == command["commandId"])
    for index in range(2048 - len(cold)):
        identifier = f"full-legacy-archive-{index}"
        outcome = entry["outcome"] | {"receipt": entry["outcome"]["receipt"] | {"commandId": identifier}}
        cold.append(entry | {"commandId": identifier, "outcome": outcome})
    entry["outcome"]["updatedAt"] -= 8 * 24 * 60 * 60 * 1000
    updated = json.dumps(cold, separators=(",", ":")).encode()
    put_private(file, updated)
    history["digest"] = sha256(updated).hexdigest()
    fixture.rewrite_snapshot(state)
    return entry


def verify_legacy(package, legacy, room, version):
    fixture = CreationFixture(legacy, room)
    with fixture.run() as (_, _):
        if version in {2, 3}:
            fixture.submit()
        rename = command_for(fixture, "legacy-rename", "thread.rename", "primary", {"title": "First legacy title"})
        fixture.submit(rename)
        if version == 1:
            initial = fixture.snapshot()["remoteThreadReceipts"]
            synthetic = seed_receipts(fixture.profile)
            snapshot = fixture.snapshot()
            snapshot["remoteThreadReceipts"] = initial + synthetic[:384 - len(initial)]
            fixture.rewrite_snapshot(snapshot)
            fixture.rename("force-legacy-archive")
        history = fixture.snapshot()["remoteThreadReceipts"]
        assert history["version"] == version if isinstance(history, dict) else version == 0

    if version == 1:
        original = expire_archived(fixture, rename)
        with fixture.run() as (_, _):
            duplicate = command_for(fixture, rename["commandId"], "thread.rename", "primary", {"title": "Previously reused title"})
            assert fixture.submit(duplicate)["outcome"]["state"] == "applied"
        later = fixture.expire(rename["commandId"])
        assert later["fingerprint"] != original["fingerprint"]
    else:
        original = fixture.expire(rename["commandId"])
    with fixture.run(package) as (_, _):
        assert fixture.api("GET", "/v1/commands/legacy-rename", status=404)["error"]["code"] == "NOT_FOUND"
        edit = command_for(fixture, "first-v4-write", "thread.rename", "primary", {"title": "First v4 edit"})
        start = time.monotonic()
        fixture.submit(edit)
        assert fixture.snapshot()["remoteThreadReceipts"]["version"] == 4
        if version == 1:
            print(f"First v4 metadata write from a 2,048-row archive took {time.monotonic() - start:.2f}s.", flush=True)
    with fixture.run(package) as (_, _):
        rows = witnesses(fixture, rename["commandId"])
        assert len(rows) == 1 and rows[0]["fingerprint"] == original["fingerprint"]
        before = committed_rows(fixture)
        for title in ("Attempted replacement", "Previously reused title"):
            retry = command_for(fixture, rename["commandId"], "thread.rename", "primary", {"title": title})
            assert fixture.submit(retry, status=409)["error"]["code"] == "IDEMPOTENCY_CONFLICT"
        assert committed_rows(fixture) == before


def verify_full_legacy_index(package, legacy, room, version):
    fixture = CreationFixture(legacy, room)
    with fixture.run():
        fixture.submit()
        rename = command_for(fixture, "legacy-rename", "thread.rename", "primary", {"title": "First legacy title"})
        if version == 3:
            fixture.submit(rename)
    state = fixture.snapshot()
    history = state["remoteThreadReceipts"]
    assert history["version"] == version
    first_creation = history["creationEffects"][fixture.effect_key]
    for index in range(2047):
        history["creationEffects"][command_key(fixture.owner, f"legacy-creation-{index}")] = first_creation
    expected_total = 2049
    if version == 3:
        first_rename, = history["metadataEffects"]
        history["metadataEffects"].extend(first_rename | {"commandId": f"legacy-metadata-{index}"} for index in range(4095))
        expected_total += 4096
    fixture.rewrite_snapshot(state)

    with fixture.run(package):
        edit = command_for(fixture, "first-bounded-v4-write", "thread.rename", "primary", {"title": "First edit after a full legacy index"})
        started = time.monotonic()
        fixture.submit(edit)
        elapsed = time.monotonic() - started
        updated = fixture.snapshot()["remoteThreadReceipts"]
        assert updated["version"] == 4 and updated["effectIndex"]["count"] == expected_total
        assert effect_record(fixture.profile, updated, fixture.owner, fixture.command["commandId"])["creation"] == first_creation
        assert effect_record(fixture.profile, updated, fixture.owner, "legacy-creation-2046")["creation"] == first_creation
        if version == 3:
            assert effect_record(fixture.profile, updated, fixture.owner, "legacy-metadata-4094")["metadata"]["fingerprint"] == first_rename["fingerprint"]
    print(f"First v4 write carried all {expected_total - 1:,} effect proofs from a full format-{version} predecessor ({elapsed:.2f}s).", flush=True)


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--package", type=Path, required=True)
    parser.add_argument("--q22", type=Path)
    parser.add_argument("--v1", type=Path)
    parser.add_argument("--v2", type=Path)
    parser.add_argument("--v3", type=Path)
    parser.add_argument("--isolated", type=Path)
    args = parser.parse_args()
    bundle = args.package.resolve(strict=True)
    legacy = [(version, path.resolve(strict=True)) for version, path in enumerate((args.q22, args.v1, args.v2, args.v3)) if path]
    if args.isolated:
        compile_source, probe = args.isolated / "selector.c", args.isolated / "selector.so"
        compile_source.write_text(STOP_AT_SELECTOR)
        subprocess.run(["cc", "-shared", "-fPIC", "-o", probe, compile_source, "-ldl"], check=True, timeout=20)
        with keyring_daemon():
            verify_commands(bundle, private_dir(args.isolated / "all-operations"))
            print("Expired rename, pin, model and delete identities kept their first fingerprints and applied no duplicate effects.", flush=True)
            for phase in ("before", "after"):
                verify_crash(bundle, dict(legacy).get(3) or dict(legacy).get(2), private_dir(args.isolated / phase), phase, probe)
                print(f"Metadata and its witness remained atomic after SIGKILL {phase} publication.", flush=True)
            for version, producer in legacy:
                verify_legacy(bundle, producer, private_dir(args.isolated / f"legacy-{version}"), version)
                print(f"Retained expired witnesses from legacy metadata layout {version}.", flush=True)
                if version in {2, 3}:
                    verify_full_legacy_index(bundle, producer, private_dir(args.isolated / f"full-legacy-{version}"), version)
    else:
        with TemporaryDirectory(prefix="antimatter-metadata-effects-") as temporary:
            room = Path(temporary)
            names = ("--q22", "--v1", "--v2", "--v3")
            extra = [token for version, path in legacy for token in (names[version], path)]
            subprocess.run(["dbus-run-session", "--", sys.executable, Path(__file__).resolve(), "--package", bundle,
                            "--isolated", room, *extra], env=private_env(room / "env"), check=True, timeout=240)
