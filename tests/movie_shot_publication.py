#!/usr/bin/env python3
"""Verify production-shared Movie publication with synthetic private MP4 and WebM."""

from concurrent.futures import ThreadPoolExecutor
import fcntl
import hashlib
import json
import os
from pathlib import Path
import stat
import subprocess
import tempfile

from elf_package import private_env
from movie_media import private_dir, put_private
from movie_one_off_publication import encoded, make_clips, running, settled, STAMP


ROOT = Path(__file__).resolve().parents[1]
PRODUCTION = "fixture-production"


def save_file(file, value):
    put_private(file, encoded(value).encode())


def shot_job(name, shot):
    return running(f"job-{name}") | {"productionId": PRODUCTION, "shotId": shot, "generatorId": "wan-2-2-beholdd",
                                   "activity": "downloading"}


def verify(root, invoke, webm, mp4):
    profile = private_dir(root / "profile")
    universe = private_dir(profile / "universes")
    movie = private_dir(universe / "movie")
    assets = private_dir(private_dir(movie / "assets") / PRODUCTION)
    document = private_dir(movie / "productions") / f"{PRODUCTION}.json"
    queue = universe / "queue.json"

    existing_take = {"id": "existing-take", "path": "earlier.mp4", "seconds": 3, "width": 240, "height": 144}
    selected_shot = {"id": "shot-changed", "slug": "Latest title", "prompt": "Latest manually edited prompt",
                     "selectedTakeId": existing_take["id"], "takes": [existing_take], "at": STAMP, "opaque": [1]}
    production = {
        "version": 1, "id": PRODUCTION, "title": "Latest production break", "brief": "Keep this",
        "aspect": "16:9", "fps": 24, "createdAt": STAMP, "updatedAt": STAMP, "boards": [],
        "shots": [selected_shot, {"id": "shot-empty", "at": STAMP},
                  {"id": "shot-nearly-full", "at": STAMP, "takes": [{"id": f"previous-{i}"} for i in range(63)]},
                  {"id": "shot-deleted-during-publication", "at": STAMP}],
        "cut": [{"shotId": "shot-empty"}, {"shotId": "shot-changed", "seconds": 5}],
    }
    save_file(document, production)
    first = shot_job("first", "shot-changed")
    second = shot_job("second", "shot-empty")
    locked = shot_job("locked", "shot-nearly-full")
    deleted = shot_job("deleted", "shot-deleted")
    losing = shot_job("losing", "shot-deleted-during-publication")
    colliding = shot_job("collision", "shot-empty")
    legacy = {"id": "legacy-job", "state": "done", "opaque": True}
    library = [{"id": "existing-one-off", "opaque": [123]}]
    jobs = [first, second, locked, deleted, losing, colliding, legacy]
    initial = {"version": 1, "jobs": jobs, "oneOffs": library, "opaque": "private legacy metadata"}
    save_file(queue, initial)

    def publish(job, clip, mime, *, error=False, result=None):
        return invoke(profile, "publish", encoded(job), encoded(result or settled(job)), mime, clip, error=error)

    assert invoke(profile, "validate", PRODUCTION, "shot-empty") == []
    assert "no longer exists" in invoke(profile, "validate", PRODUCTION, "shot-deleted", error=True)
    assert "no longer exists" in publish(deleted, mp4, "video/mp4", error=True)
    assert "supported MP4 or WebM" in publish(first, webm, "video/mp4", error=True)
    assert "changed" in publish(first | {"progress": 0.2}, webm, "video/webm", error=True)
    collision = assets / "job-collision.webm"
    put_private(collision, b"protected user asset")
    assert "without replacing" in publish(colliding, webm, "video/webm", error=True)
    outside = root / "outside"
    put_private(outside, webm.read_bytes())
    collision.unlink()
    collision.symlink_to(outside)
    assert "without replacing" in publish(colliding, webm, "video/webm", error=True)
    assert collision.is_symlink() and outside.read_bytes() == webm.read_bytes()
    assert json.loads(queue.read_bytes()) == initial
    assert json.loads(document.read_bytes()) == production
    assert not (assets / "job-deleted.mp4").exists()

    notes = ["Wan runtime note"] + ["🌲" * 260] + [f"Extra {index}" for index in range(25)]
    finished = settled(first) | {"request": {"prompt": "do not replace trusted request"}, "notes": notes}
    with ThreadPoolExecutor(max_workers=2) as pool:
        a = pool.submit(publish, first, webm, "video/webm", result=finished)
        b = pool.submit(publish, second, mp4, "video/mp4")
        assert a.result() == ["job-first.webm", "indexed"]
        assert b.result() == ["job-second.mp4", "indexed"]

    saved = json.loads(document.read_bytes())
    one, two, full, _ = saved["shots"]
    expected_notes = [notes[0], notes[1][:250], *notes[2:20]]
    first_take = one["takes"][-1]
    assert first_take == {
        "id": "take-first", "path": "job-first.webm", "author": {"kind": "generator", "name": "Wan 2.2"},
        "at": first_take["at"], "generatorId": "wan-2-2-beholdd", "prompt": first["request"]["prompt"],
        "width": 240, "height": 144, "seconds": 3, "audio": False, "seed": 4294967295, "notes": expected_notes,
    }
    assert one == selected_shot | {"takes": [existing_take, first_take]}
    assert two["selectedTakeId"] == two["takes"][0]["id"] == "take-second"
    assert saved["cut"] == production["cut"] and saved["title"] == production["title"] and saved["brief"] == production["brief"]
    assert len(full["takes"]) == 63
    assert invoke(profile, "play", PRODUCTION, "shot-changed", "take-first") == ["video/webm", hashlib.sha256(webm.read_bytes()).hexdigest()]
    assert invoke(profile, "play", PRODUCTION, "shot-empty", "take-second") == ["video/mp4", hashlib.sha256(mp4.read_bytes()).hexdigest()]
    for clip in ("job-first.webm", "job-second.mp4"):
        assert stat.S_IMODE((assets / clip).stat().st_mode) == 0o600

    snapshot = json.loads(queue.read_bytes())
    rows = {row["id"]: row for row in snapshot["jobs"]}
    assert rows[first["id"]]["outputPath"] == "job-first.webm" and "activity" not in rows[first["id"]]
    assert rows[first["id"]]["notes"] == expected_notes and rows[first["id"]]["request"] == first["request"]
    assert rows[second["id"]]["outputPath"] == "job-second.mp4" and rows[legacy["id"]] == legacy
    assert snapshot["oneOffs"] == library and snapshot["opaque"] == initial["opaque"]
    assert publish(first, webm, "video/webm", result=finished) == ["job-first.webm", "indexed"]
    assert json.loads(document.read_bytes()) == saved and json.loads(queue.read_bytes()) == snapshot

    with queue.open("rb") as handle:
        fcntl.flock(handle, fcntl.LOCK_EX)
        assert publish(locked, mp4, "video/mp4") == ["job-locked.mp4", "attached"]
        assert json.loads(queue.read_bytes()) == snapshot
    attached = json.loads(document.read_bytes())
    assert len(attached["shots"][2]["takes"]) == 64
    assert attached["shots"][2]["takes"][-1]["path"] == "job-locked.mp4"
    assert "take limit" in invoke(profile, "validate", PRODUCTION, "shot-nearly-full", error=True)
    assert publish(locked, mp4, "video/mp4") == ["job-locked.mp4", "indexed"]
    assert json.loads(document.read_bytes()) == attached
    assert [row for row in json.loads(queue.read_bytes())["jobs"] if row["id"] == locked["id"]][0]["outputPath"] == "job-locked.mp4"

    before_removal = json.loads(queue.read_bytes())
    assert invoke(profile, "validate", PRODUCTION, losing["shotId"]) == []
    with document.open("rb") as handle:
        fcntl.flock(handle, fcntl.LOCK_EX)
        assert "changed before the take could be saved" in publish(losing, webm, "video/webm", error=True)
    assert (assets / "job-losing.webm").read_bytes() == webm.read_bytes()
    assert json.loads(document.read_bytes()) == attached
    removed = attached | {"shots": attached["shots"][:-1], "title": "After shot deletion"}
    save_file(document, removed)
    assert "no longer exists" in publish(losing, webm, "video/webm", error=True)
    assert json.loads(document.read_bytes()) == removed and json.loads(queue.read_bytes()) == before_removal


def main():
    sdk = Path(os.environ.get("NIL_SDK", ROOT / "build/nil-sdk"))
    stdlib = Path(os.environ.get("NIL_STD", ROOT / "build/deps/nil/nilstd/src"))
    compiler = Path(os.environ.get("NIL_COMPILER", sdk / "bin/nilcompiler"))
    interpreter = Path(os.environ.get("NIL_INTERPRETER", sdk / "bin/nilinterpreter"))
    with tempfile.TemporaryDirectory(prefix="antimatter-movie-shot-publication-") as directory:
        root = Path(directory)
        env = private_env(root / "runtime")
        webm, mp4 = make_clips(root, env)
        for name, options in (("text", []), ("binary", ["--emit-binary-nil"])):
            scratch = private_dir(root / name)
            probe = scratch / "shot-publication.nil"
            subprocess.run([compiler, "--quiet", "--no-bundle", *options, "-I", stdlib, "-I", ROOT / "backend",
                            "-o", probe, ROOT / "tests/movie_shot_publication.matrix"], check=True, timeout=30)

            def invoke(profile, action, *arguments, error=False):
                result = subprocess.run([interpreter, "--no-ai", probe, "--", profile, action, *arguments],
                                        env=env, text=True, capture_output=True, timeout=20)
                assert result.returncode == int(error), (name, action, result.stdout[:1024], result.stderr)
                return result.stdout if error else result.stdout.splitlines()

            verify(scratch, invoke, webm, mp4)
    print("Movie shot publication preserved current edits, no-clobber media, and queue retries in textual and binary NIL.")


if __name__ == "__main__":
    main()
