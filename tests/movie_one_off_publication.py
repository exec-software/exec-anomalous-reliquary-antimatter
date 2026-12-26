#!/usr/bin/env python3
"""Exercise private Movie queue and media publication with locally rendered fixture clips."""

from concurrent.futures import ThreadPoolExecutor
import hashlib
import json
import os
from pathlib import Path
import stat
import subprocess
import tempfile

from elf_package import private_env
from movie_media import make_video, private_dir, put_private

ROOT = Path(__file__).resolve().parents[1]
STAMP = "2026-11-25T11:34:56.000Z"


def encoded(value):
    return json.dumps(value, ensure_ascii=False, separators=(",", ":"))


def running(job_id):
    return {
        "id": job_id, "state": "running", "progress": 0.8, "productionId": None, "shotId": None,
        "label": "λ in a fixture", "generatorId": "fixture", "request": {"prompt": "A synthetic clip"},
        "notes": ["Fixture provenance"], "outputPath": None, "finishedAt": None, "seed": None,
        "error": None, "unrecognizedField": {"kept": True},
    }


def settled(job):
    return {
        **job, "state": "done", "finishedAt": 1795620000000, "seed": 4294967295,
        "outputInfo": {"width": 240, "height": 144, "seconds": 3, "audio": False, "frames": 72, "fps": 24},
        "outputPath": "../fixture-path-is-ignored.mp4", "label": "Worker cannot replace the stored label",
    }


def make_clips(root, env):
    webm = root / "source.webm"
    put_private(webm, make_video(root, env))
    mp4 = root / "source.mp4"
    subprocess.run(["gst-launch-1.0", "-q", "videotestsrc", "pattern=ball", "num-buffers=72", "!",
                    "video/x-raw,width=240,height=144,framerate=24/1", "!", "x264enc", "speed-preset=ultrafast",
                    "!", "mp4mux", "!", "filesink", f"location={mp4}"], check=True, env=env, timeout=15)
    mp4.chmod(0o600)
    assert mp4.read_bytes()[4:8] == b"ftyp"
    return webm, mp4


def verify(root, invoke, webm, mp4):
    profile = private_dir(root / "profile")
    base = {"version": 1, "jobs": [], "oneOffs": []}
    assert invoke(profile, "read") == base
    old_job = {"id": "v55-finished", "state": "done", "request": {"prompt": "Older fixture"}, "opaque": {"kept": 1}}
    old_record = {
        "id": old_job["id"], "path": "existing.webm", "label": "Existing render", "prompt": "v55 fixture",
        "seconds": 3, "width": 240, "height": 144, "seed": None, "generatorId": "fixture",
        "at": STAMP, "audio": False, "notes": [], "opaque": {"kept": 2},
    }
    first, second, race = (running(label) for label in ("job-webm", "job-mp4", "job-race"))
    initial = {**base, "jobs": [old_job, first, second, race], "oneOffs": [old_record], "opaque": "keep"}
    assert invoke(profile, "save", encoded(initial)) == initial
    queue = profile / "universes" / "queue.json"
    assert stat.S_IMODE(queue.stat().st_mode) == 0o600
    updated = {**initial, "opaque": "concurrent queue owner"}
    error = invoke(profile, "stale", encoded(updated), encoded(initial), error=True)
    assert "changed" in error and invoke(profile, "read") == updated
    original = queue.read_bytes()
    folder = profile / "universes" / "movie" / "one-offs"
    assert invoke(profile, "publish", encoded(first), encoded(settled(first)), "video/mp4", webm, error=True)
    assert invoke(profile, "publish", encoded({**first, "progress": 0.1}), encoded(settled(first)), "video/webm", webm, error=True)
    invalid_output = {**settled(first), "outputInfo": {"seconds": 0, "audio": False}}
    assert invoke(profile, "publish", encoded(first), encoded(invalid_output), "video/webm", webm, error=True)
    oversize = root / "oversize.mp4"
    with oversize.open("wb") as stream:
        stream.write(mp4.read_bytes())
        stream.truncate(33554433)
    assert "32 MiB" in invoke(profile, "publish", encoded(first), encoded(settled(first)), "video/mp4", oversize, error=True)
    assert not folder.exists() and queue.read_bytes() == original
    outside = private_dir(root / "outside")
    private_dir(folder.parent)
    folder.symlink_to(outside, target_is_directory=True)
    assert invoke(profile, "publish", encoded(first), encoded(settled(first)), "video/webm", webm, error=True)
    assert folder.is_symlink() and not list(outside.iterdir()) and queue.read_bytes() == original
    folder.unlink()
    private_dir(folder)
    put_private(folder / old_record["path"], webm.read_bytes())
    keep = folder / "fixture-path-is-ignored.mp4"
    put_private(keep, b"private user data")

    for clip, mime, job in ((webm, "video/webm", first), (mp4, "video/mp4", second)):
        finished = settled(job) | {"notes": ["Fixture output provenance"]}
        publication = invoke(profile, "publish", encoded(job), encoded(finished), mime, clip)
        record = publication["oneOffs"][0]
        saved = [row for row in publication["jobs"] if row["id"] == job["id"]][0]
        assert record["id"] == job["id"] and record["path"] == saved["outputPath"]
        assert record["path"].startswith("render-") and record["path"].endswith(clip.suffix)
        assert saved == {**job, "state": "done", "progress": 1, "seed": 4294967295, "outputPath": record["path"],
                         "finishedAt": finished["finishedAt"], "outputInfo": finished["outputInfo"], "notes": finished["notes"]}
        assert record == {
            "id": job["id"], "label": job["label"], "generatorId": job["generatorId"], "prompt": job["request"]["prompt"],
            "path": record["path"], "at": record["at"], "notes": finished["notes"], "seconds": 3, "width": 240,
            "height": 144, "seed": 4294967295, "audio": False,
        }
        assert record["at"].endswith("Z") and "T" in record["at"]
        output = folder / record["path"]
        assert output.read_bytes() == clip.read_bytes() and stat.S_IMODE(output.stat().st_mode) == 0o600
        assert invoke(profile, "play", job["id"]) == [mime, hashlib.sha256(clip.read_bytes()).hexdigest()]
        assert invoke(profile, "play", output.name, error=True)
        assert publication["jobs"][0] == old_job and publication["oneOffs"][-1] == old_record
        assert publication["opaque"] == updated["opaque"]
        assert invoke(profile, "read") == publication
        assert keep.read_bytes() == b"private user data"
        before_retry = queue.read_bytes()
        assert invoke(profile, "publish", encoded(job), encoded(finished), mime, clip, error=True)
        assert queue.read_bytes() == before_retry

    arguments = (profile, "publish", encoded(race), encoded(settled(race)), "video/webm", webm)
    with ThreadPoolExecutor(max_workers=2) as workers:
        results = list(workers.map(lambda _: invoke(*arguments, collect=True), range(2)))
    assert sorted(result.returncode for result in results) == [0, 1]
    published = invoke(profile, "read")
    assert [item["id"] for item in published["oneOffs"]] == [race["id"], second["id"], first["id"], old_job["id"]]
    removed_path = folder / published["oneOffs"][0]["path"]
    removed = invoke(profile, "remove", race["id"])
    assert removed == {**published, "oneOffs": published["oneOffs"][1:]}
    assert invoke(profile, "play", race["id"], error=True) and removed_path.read_bytes() == webm.read_bytes()
    assert invoke(profile, "remove", race["id"], error=True) and invoke(profile, "read") == removed

    # v55's 8 MiB store admits larger legacy queues than the former Movie reader.
    large = {**removed, "opaque": ["x" * 8192] * 112}
    put_private(queue, encoded(large).encode())
    assert invoke(profile, "read") == large
    assert invoke(profile, "play", old_job["id"]) == ["video/webm", hashlib.sha256(webm.read_bytes()).hexdigest()]
    queue.chmod(0o644)
    assert "private" in invoke(profile, "read", error=True)
    queue.unlink()
    outside_queue = outside / "queue.json"
    put_private(outside_queue, encoded(initial).encode())
    queue.symlink_to(outside_queue)
    assert invoke(profile, "read", error=True)
    assert invoke(profile, "remove", old_job["id"], error=True)
    assert queue.is_symlink() and outside_queue.read_text() == encoded(initial)


def main():
    sdk = Path(os.environ.get("NIL_SDK", ROOT / "build/nil-sdk"))
    stdlib = Path(os.environ.get("NIL_STD", ROOT / "build/deps/nil/nilstd/src"))
    compiler = Path(os.environ.get("NIL_COMPILER", sdk / "bin/nilcompiler"))
    interpreter = Path(os.environ.get("NIL_INTERPRETER", sdk / "bin/nilinterpreter"))
    with tempfile.TemporaryDirectory(prefix="antimatter-movie-publication-") as directory:
        root = Path(directory)
        env = private_env(root / "runtime")
        webm, mp4 = make_clips(root, env)
        for name, options in (("text", []), ("binary", ["--emit-binary-nil"])):
            scratch = private_dir(root / name)
            probe = scratch / "movie-publication.nil"
            subprocess.run([compiler, "--quiet", "--no-bundle", *options, "-I", stdlib, "-I", ROOT / "backend",
                            "-o", probe, ROOT / "tests/movie_one_off_publication.matrix"], check=True, timeout=30)

            def invoke(profile, action, *arguments, error=False, collect=False):
                result = subprocess.run([interpreter, "--no-ai", probe, "--", profile, action, *arguments],
                                        env=env, text=True, capture_output=True, timeout=20)
                if collect:
                    return result
                assert result.returncode == int(error), (result.stdout[:1024], result.stderr)
                if error:
                    return result.stdout
                if action == "play":
                    return result.stdout.splitlines()
                return json.loads(result.stdout)

            verify(scratch, invoke, webm, mp4)
    print("Movie publication and removal passed on text and binary NIL with synthetic MP4 and WebM, stale queue CAS, and a publisher race.")


if __name__ == "__main__":
    main()
