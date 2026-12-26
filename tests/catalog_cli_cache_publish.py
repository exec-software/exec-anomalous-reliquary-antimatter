#!/usr/bin/env python3
"""Qualify shared HF publication without accessing any host model cache."""

import argparse
from concurrent.futures import ThreadPoolExecutor
from hashlib import sha256
import json
import os
from pathlib import Path
import stat
import tempfile

from catalog_cli_cache import cache_file, object_requests
from catalog_downloads import CONTENT, FILENAME, REVISION, assert_installed, choose, download_origin, paths, state
from desktop_window_actions import until
from elf_package import packaged_server, private_env
from smoke import bridge


def cache_paths(root, name):
    repo = root / f"models--fixture--{name}"
    return repo / "blobs" / sha256(CONTENT).hexdigest(), repo / "snapshots" / REVISION / FILENAME


def published(cache, name):
    blob, snapshot = cache_paths(cache, name)
    until(snapshot.is_symlink, f"publish pinned alias for {name}", timeout=15)
    assert snapshot.readlink() == Path(os.path.relpath(blob, snapshot.parent))
    assert blob.read_bytes() == CONTENT and snapshot.read_bytes() == CONTENT
    assert stat.S_IMODE(blob.stat().st_mode) == 0o600
    return blob, snapshot


def considered(profile, identity):
    marker = paths(profile, identity)[2]
    until(lambda: json.loads(marker.read_bytes()).get("cacheConsideredFiles") == 1,
          "record completion of the optional cache write", timeout=15)


def verify(package, root):
    profile = root / "profile"
    cache = root / "synthetic HF cache"
    cache.mkdir(mode=0o755)
    trust = root / "tls"
    trust.mkdir(mode=0o700)
    fresh_blob, fresh_alias = cache_paths(cache, "NewObject")
    refs = fresh_blob.parent.parent / "refs"
    refs.mkdir(parents=True)
    for directory in (refs.parent, refs):
        directory.chmod(0o755)
    old_ref = refs / "main"
    old_ref.write_text("b" * 40, encoding="ascii")
    old_ref.chmod(0o644)

    cache_file(cache, "CorruptExisting", placement="corrupt")
    corrupt_blob, corrupt_alias = cache_paths(cache, "CorruptExisting")
    original_corrupt = corrupt_blob.read_bytes()
    corrupt_stamp = corrupt_blob.stat()
    cache_file(cache, "WrongAlias", placement="wrong")
    wrong_blob, wrong_alias = cache_paths(cache, "WrongAlias")
    wrong_target = wrong_alias.readlink()
    wrong_stamp = wrong_alias.lstat()
    cache_file(cache, "GroupWritable", placement="blob")
    unsafe_blob, unsafe_alias = cache_paths(cache, "GroupWritable")
    unsafe_blob.parent.chmod(0o775)

    with download_origin(trust) as (upstream, _, requests, replies, started, release):
        replies.update({"NewObject": "wait", "CorruptExisting": "complete", "WrongAlias": "complete",
                        "GroupWritable": "complete", "SameDigestRace": "complete"})
        env = private_env(root / "runtime") | {"ANTIMATTER_STATE_DIR": str(profile), "HF_HUB_CACHE": str(cache),
            "ANTIMATTER_TEST_CATALOG_PORT": str(upstream), "ANTIMATTER_CA_FILE": str(trust / "root.pem")}
        with packaged_server(package, root, env) as port:
            fresh = choose(port, "NewObject")
            assert started.wait(8)
            assert not fresh_blob.exists() and not fresh_alias.exists()
            assert set(refs.parent.iterdir()) == {refs}
            release.set()
            assert state(port, fresh, "failed")["bytesDone"] > 0
            assert not fresh_blob.exists() and not fresh_alias.exists()
            replies["NewObject"] = "complete"
            bridge(port, "hub:resume", fresh)
            assert_installed(profile, fresh, state(port, fresh, "ready"))
            published(cache, "NewObject")
            considered(profile, fresh)
            assert set(fresh_blob.parent.iterdir()) == {fresh_blob}
            assert old_ref.read_text(encoding="ascii") == "b" * 40 and stat.S_IMODE(old_ref.stat().st_mode) == 0o644

            for name in ("CorruptExisting", "WrongAlias", "GroupWritable"):
                identity = choose(port, name)
                assert_installed(profile, identity, state(port, identity, "ready"))
                considered(profile, identity)
                assert len(object_requests(requests, name)) == 1, name

        # Recreate the durable pending marker of a process stopped before sharing
        # the blob. The already verified Antimatter file remains on disk.
        fresh_marker = paths(profile, fresh)[2]
        pending = json.loads(fresh_marker.read_bytes())
        pending["cacheConsideredFiles"] = 0
        fresh_marker.write_text(json.dumps(pending), encoding="utf-8")
        fresh_alias.unlink()
        fresh_blob.unlink()
        before_restart = len(requests)
        second_profile = root / "second profile"
        second_env = private_env(root / "second runtime") | {key: env[key] for key in (
            "HF_HUB_CACHE", "ANTIMATTER_TEST_CATALOG_PORT", "ANTIMATTER_CA_FILE"
        )} | {"ANTIMATTER_STATE_DIR": str(second_profile)}
        with packaged_server(package, root, env) as port, packaged_server(package, root, second_env) as second:
            assert_installed(profile, fresh, state(port, fresh, "ready"))
            published(cache, "NewObject")
            considered(profile, fresh)
            assert len(requests) == before_restart
            bridge(port, "hub:remove", fresh, True)
            assert not paths(profile, fresh)[0].exists()
            assert fresh_blob.read_bytes() == fresh_alias.read_bytes() == CONTENT

            with ThreadPoolExecutor(max_workers=2) as workers:
                first = workers.submit(choose, port, "SameDigestRace")
                other = workers.submit(choose, second, "SameDigestRace")
                first_id, other_id = first.result(timeout=10), other.result(timeout=10)
            assert_installed(profile, first_id, state(port, first_id, "ready"))
            assert_installed(second_profile, other_id, state(second, other_id, "ready"))
            raced_blob, raced_alias = published(cache, "SameDigestRace")
            considered(profile, first_id)
            considered(second_profile, other_id)
            assert set(raced_blob.parent.iterdir()) == {raced_blob}
            assert set(raced_alias.parent.iterdir()) == {raced_alias}

    current_corrupt = corrupt_blob.stat()
    assert corrupt_blob.read_bytes() == original_corrupt and corrupt_alias.is_symlink()
    assert (current_corrupt.st_ino, current_corrupt.st_mode, current_corrupt.st_mtime_ns) == (
        corrupt_stamp.st_ino, corrupt_stamp.st_mode, corrupt_stamp.st_mtime_ns)
    assert wrong_alias.readlink() == wrong_target and wrong_alias.lstat().st_ino == wrong_stamp.st_ino
    assert wrong_blob.read_bytes() == CONTENT
    assert not unsafe_alias.exists() and stat.S_IMODE(unsafe_blob.parent.stat().st_mode) == 0o775


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--package", type=Path, required=True)
    args = parser.parse_args()
    with tempfile.TemporaryDirectory(prefix="hf-cache-publication-") as directory:
        verify(args.package.resolve(strict=True), Path(directory))
    print("Verified CLI blobs and pinned links survived restart, collision, concurrent publication, and app removal.")
