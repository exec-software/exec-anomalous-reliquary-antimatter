"""Qualify the full shared Remote effect pool and its snapshot selector."""

import argparse
from collections import defaultdict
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
from keyring import keyring_daemon
from movie_media import private_dir, put_private
from remote_creation_effects import CreationFixture
from remote_effect_fixtures import command_key, effect_record, effect_records, page_prefix
from remote_metadata_effects import command_for, committed_rows
from remote_metadata_receipts import STOP_AT_SELECTOR


LIMIT = 50_000


def seed_full_pool(fixture):
    snapshot = fixture.snapshot()
    history = snapshot["remoteThreadReceipts"]
    index = history["effectIndex"]
    rows = effect_records(fixture.profile, history)
    assert len(rows) == index["sequence"] == 2
    created = next(row["creation"] for row in rows if "creation" in row)
    renamed = next(row["metadata"] for row in rows if "metadata" in row)
    wall = int(time.time() * 1000) + 60 * 60 * 1000
    pages = defaultdict(list)

    for row in rows:
        pages[page_prefix(index, row["key"])].append(row | {"appliedAt": wall + LIMIT + row["sequence"]})
    for sequence in range(3, LIMIT + 1):
        key = command_key(fixture.owner, f"previous-effect-{sequence}")
        proof = {"creation": created} if sequence % 2 else {"metadata": renamed}
        pages[page_prefix(index, key)].append({"key": key, "appliedAt": wall + sequence, "sequence": sequence} | proof)

    heads = {}
    for prefix, page in pages.items():
        assert len(page) <= 512
        content = json.dumps(page, separators=(",", ":")).encode()
        put_private(fixture.profile / "remote-effect-index" / f"{prefix}-a.json", content)
        oldest = min(page, key=lambda row: (row["appliedAt"], row["sequence"]))
        heads[prefix] = {"slot": "a", "digest": sha256(content).hexdigest(), "count": len(page), "oldest": oldest["appliedAt"],
                         "sequence": oldest["sequence"], "firstKey": oldest["key"]}
    index.update(count=LIMIT, sequence=LIMIT, pages=heads)
    fixture.rewrite_snapshot(snapshot)
    return snapshot, "previous-effect-3"


def verify(package, room, phase, probe):
    fixture = CreationFixture(package, room)
    with fixture.run() as (_, _):
        fixture.submit()
        fixture.rename("real-metadata")
    previous, victim_id = seed_full_pool(fixture)
    previous_index = previous["remoteThreadReceipts"]["effectIndex"]
    victim_page = page_prefix(previous_index, command_key(fixture.owner, victim_id))
    with fixture.run() as (_, _):
        incoming = next(f"new-edit-{i}" for i in range(4096)
                        if page_prefix(previous_index, command_key(fixture.owner, f"new-edit-{i}")) != victim_page)
        rename = command_for(fixture, incoming, "thread.rename", "primary", {"title": "Committed at full capacity"})
    target_page = page_prefix(previous_index, command_key(fixture.owner, incoming))
    assert "creation" in effect_record(fixture.profile, previous["remoteThreadReceipts"], fixture.owner, victim_id)

    armed, reached = room / "armed", room / "reached"
    fault = {"LD_PRELOAD": str(probe), "AM_RECEIPT_TEST_PHASE": phase,
             "AM_RECEIPT_TEST_ARMED": str(armed), "AM_RECEIPT_TEST_REACHED": str(reached)}
    started = time.monotonic()
    with fixture.run(extra=fault) as (_, process):
        put_private(armed, b"")
        with ThreadPoolExecutor(max_workers=1) as caller:
            attempted = caller.submit(fixture.submit, rename)
            until(reached.is_file, f"full effect pool publication {phase}", timeout=15)
            physical = fixture.snapshot()
            if phase == "before":
                assert physical == previous
                assert committed_rows(fixture)["primary"]["title"] == "real-metadata"
            else:
                committed = physical["remoteThreadReceipts"]
                index = committed["effectIndex"]
                assert (index["count"], index["sequence"]) == (LIMIT, LIMIT + 1)
                assert {name for name, head in index["pages"].items() if head != previous_index["pages"][name]} == {target_page, victim_page}
                assert index["pages"][target_page]["slot"] == index["pages"][victim_page]["slot"] == "b"
                assert effect_record(fixture.profile, committed, fixture.owner, victim_id) is None
                assert "metadata" in effect_record(fixture.profile, committed, fixture.owner, incoming)
                assert committed_rows(fixture)["primary"]["title"] == "Committed at full capacity"
            process.kill()
            assert process.wait(timeout=5) == -signal.SIGKILL
            try:
                attempted.result(timeout=5)
            except (OSError, http.client.HTTPException):
                pass
            else:
                raise AssertionError("Command replied after the process stopped at publication")

    with fixture.run() as (main, _):
        committed = fixture.submit(rename)
        assert committed["replayed"] == (phase == "after")
        history = fixture.snapshot()["remoteThreadReceipts"]
        incoming_record = effect_record(fixture.profile, history, fixture.owner, incoming)
        assert incoming_record["appliedAt"] < min(head["oldest"] for name, head in previous_index["pages"].items() if name != target_page)
        assert effect_record(fixture.profile, history, fixture.owner, victim_id) is None
        creation_id = next(f"create-at-full-pool-{i}" for i in range(4096)
                           if page_prefix(previous_index, command_key(fixture.owner, f"create-at-full-pool-{i}")) == target_page)
        create = fixture.command | {"commandId": creation_id, "payload": {"clientThreadId": "new-full-pool", "title": "New at cap"}}
        result = fixture.submit(create)
        updated = fixture.snapshot()["remoteThreadReceipts"]
        changed = {name for name, head in updated["effectIndex"]["pages"].items() if head != history["effectIndex"]["pages"][name]}
        assert changed == {target_page}
        assert updated["effectIndex"]["count"] == len(effect_records(fixture.profile, updated)) == LIMIT
        assert effect_record(fixture.profile, updated, fixture.owner, incoming) is None
        created_id = result["receipt"]["result"]["threadId"]
        assert effect_record(fixture.profile, updated, fixture.owner, creation_id)["creation"]["threadId"] == created_id
        route = "/v1/commands/" + incoming
        assert fixture.api("GET", route) == committed["outcome"]
        assert fixture.api("GET", route, device=fixture.other, status=404)["error"]["code"] == "NOT_FOUND"
        folder = fixture.profile / "remote-effect-index"
        folder.rename(folder.with_name("unavailable-effects"))
        bridge(main, "conversations:save", {"version": 1, "activeThreadId": created_id})
        assert "remoteThreadReceipts" not in bridge(main, "conversations:load")
        assert fixture.snapshot()["activeThreadId"] == created_id
        assert fixture.snapshot()["remoteThreadReceipts"] == updated
        assert fixture.api("GET", route) == committed["outcome"]
    print(f"Verified shared {LIMIT:,} effect cap and paired outcome isolation after SIGKILL {phase} selector publication ({time.monotonic() - started:.2f}s).",
          flush=True)


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--package", type=Path, required=True)
    parser.add_argument("--isolated", type=Path)
    options = parser.parse_args()
    bundle = options.package.resolve(strict=True)
    if options.isolated:
        source, probe = options.isolated / "selector.c", options.isolated / "selector.so"
        source.write_text(STOP_AT_SELECTOR)
        subprocess.run(["cc", "-shared", "-fPIC", "-o", probe, source, "-ldl"], check=True, timeout=20)
        with keyring_daemon():
            for phase in ("before", "after"):
                verify(bundle, private_dir(options.isolated / phase), phase, probe)
    else:
        with TemporaryDirectory(prefix="antimatter-effect-index-") as temporary:
            root = Path(temporary)
            subprocess.run(["dbus-run-session", "--", sys.executable, Path(__file__).resolve(), "--package", bundle, "--isolated", root],
                           env=private_env(root / "env"), check=True, timeout=150)
