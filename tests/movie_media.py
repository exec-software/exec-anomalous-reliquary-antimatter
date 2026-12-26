#!/usr/bin/env python3
"""Read and adopt synthetic, already-owned v55 Movie takes in a packaged ELF app."""

import argparse
import json
from pathlib import Path
import shutil
import subprocess
import tempfile

from desktop_window_actions import reject
from elf_package import DEFAULT_PACKAGE, bridge, packaged_server, private_env, request
from movie_workbench import OWNER

PRODUCTION = "prod-v55-fixture"
OTHER = "prod-other-fixture"
SHOT = "shot-v55-fixture"
TAKE = "take-v55-fixture"
ONE_OFF = "one-off-fixture"
TIMESTAMP = "2026-11-25T11:34:56.000Z"


def put_private(path, data):
    path.write_bytes(data)
    path.chmod(0o600)


def make_video(root, env):
    gst = shutil.which("gst-launch-1.0")
    if not gst:
        raise RuntimeError("The local video fixture uses GStreamer and vp8enc.")
    path = root / "generated.webm"
    subprocess.run([gst, "-q", "videotestsrc", "pattern=ball", "num-buffers=72", "!",
                    "video/x-raw,width=240,height=144,framerate=24/1", "!", "vp8enc", "deadline=1",
                    "!", "webmmux", "!", "filesink", f"location={path}"],
                   env=env, check=True, timeout=12)
    result = path.read_bytes()
    assert len(result) > 4096
    return result


def private_dir(path):
    path.mkdir(mode=0o700)
    return path


def seeded_movie(root, video):
    profile = private_dir(root / "profile")
    universes = private_dir(profile / "universes")
    movie = private_dir(universes / "movie")
    productions = private_dir(movie / "productions")
    one_offs = private_dir(movie / "one-offs")
    assets = private_dir(movie / "assets")
    own_folder = private_dir(assets / PRODUCTION)
    unrelated = private_dir(assets / OTHER)
    renders = private_dir(own_folder / "renders")
    put_private(renders / "clip.webm", video)
    put_private(unrelated / "clip.webm", video)
    put_private(one_offs / "finished.webm", video)
    outside = root / "outside.webm"
    put_private(outside, video)
    (own_folder / "linked.webm").symlink_to(outside)
    put_private(own_folder / "wrong.mp4", video)
    put_private(own_folder / "broken.webm", b"Not a video even though it has a video suffix.")
    too_large = own_folder / "oversize.webm"
    with too_large.open("wb") as stream:
        stream.write(video)
        stream.truncate(33554433)
    too_large.chmod(0o600)
    missing = {"id": "missing-take", "path": "missing.webm"}
    accepted = {"id": TAKE, "path": "renders/clip.webm", "seconds": 3, "width": 240, "height": 144,
                "audio": False, "prompt": "Original authored prompt", "at": TIMESTAMP, "generatorId": "fixture",
                "author": {"kind": "generator", "name": "fixture"}, "seed": 42, "notes": ["Kept provenance"]}
    takes = [accepted, missing, {"id": "linked-take", "path": "linked.webm"},
             {"id": "wrong-take", "path": "wrong.mp4"}, {"id": "oversize-take", "path": "oversize.webm"},
             {"id": "broken-take", "path": "broken.webm"}]
    shot = {"id": SHOT, "slug": "Stored video", "intent": "An original cut", "prompt": "",
            "seconds": 3, "author": {"kind": "person"}, "at": TIMESTAMP,
            "takes": [{**accepted, **take} for take in takes], "selectedTakeId": TAKE}
    original = {"version": 1, "id": PRODUCTION, "title": "Historical Movie fixture", "brief": "",
                "lookbook": "", "aspect": "16:9", "fps": 24, "notes": "", "createdAt": TIMESTAMP,
                "updatedAt": TIMESTAMP, "boards": [], "shots": [shot], "cut": [{"shotId": SHOT}]}
    put_private(productions / f"{PRODUCTION}.json", json.dumps(original).encode())
    put_private(productions / f"{OTHER}.json", json.dumps({**original, "id": OTHER, "shots": [], "cut": []}).encode())
    one_off = {"id": ONE_OFF, "path": "finished.webm", "label": "Finished fixture",
               "prompt": "A stored one-off render", "seconds": 3, "width": 240, "height": 144, "seed": 7,
               "generatorId": "fixture", "at": TIMESTAMP, "audio": False, "notes": ["Kept original notes"]}
    queue = universes / "queue.json"
    put_private(queue, json.dumps({"version": 1, "jobs": [{"state": "queued", "privateField": "ignored"}],
                                   "oneOffs": [one_off]}).encode())
    return profile, queue, outside, original, one_off


def video_response(port, channel, *arguments):
    return request(port, "POST", "/api/bridge", body=json.dumps({"channel": channel, "args": arguments}), headers={
        "Origin": f"http://127.0.0.1:{port}", "Content-Type": "application/json", "Accept": "video/webm",
    })


def verify(bundle, root):
    env = private_env(root / "native")
    video = make_video(root, env)
    profile, queue, outside, original, one_off = seeded_movie(root, video)
    original_queue = queue.read_bytes()
    exchange = private_dir(root / "exchange")
    put_private(exchange / "window-authority", OWNER.encode())
    env |= {"ANTIMATTER_STATE_DIR": str(profile), "ANTIMATTER_FOLDER_EXCHANGE": str(exchange)}
    with packaged_server(bundle, root, env, use_fixture_exchange=True) as port:
        assert bridge(port, "movie:read", OWNER, PRODUCTION) == original
        reject(port, "movie:one-offs", 403)
        reject(port, "movie:take-video", 403, "a" * 48, PRODUCTION, SHOT, TAKE)
        reject(port, "movie:take-video", 404, OWNER, OTHER, SHOT, TAKE)
        reject(port, "movie:take-video", 404, OWNER, PRODUCTION, "another-shot", TAKE)
        for take_id in ("missing-take", "linked-take", "wrong-take", "oversize-take", "broken-take", "renders/clip.webm"):
            reject(port, "movie:take-video", 404, OWNER, PRODUCTION, SHOT, take_id)
        assert video_response(port, "movie:take-video", OWNER, PRODUCTION, SHOT, TAKE) == (200, video)
        assert bridge(port, "movie:one-offs", OWNER) == {"revision": 0, "jobs": [], "oneOffs": [one_off]}
        reject(port, "movie:one-off-video", 404, OWNER, "finished.webm")
        assert video_response(port, "movie:one-off-video", OWNER, ONE_OFF) == (200, video)
        reject(port, "movie:adopt-one-off", 403, "b" * 48, PRODUCTION, ONE_OFF)
        adopted = bridge(port, "movie:adopt-one-off", OWNER, PRODUCTION, ONE_OFF)
        assert adopted["shots"][0] == original["shots"][0]
        shot = adopted["shots"][-1]
        take = shot["takes"][0]
        assert adopted["cut"] == [{"shotId": SHOT}, {"shotId": shot["id"]}]
        assert shot["slug"] == one_off["label"] and shot["selectedTakeId"] == take["id"]
        assert shot["author"] == {"kind": "person"} and take["author"] == {"kind": "generator", "name": "fixture"}
        for field in ("seconds", "width", "height", "seed", "prompt", "at", "notes", "generatorId", "audio"):
            assert take[field] == one_off[field]
        assert take["path"] != one_off["path"]
        assert video_response(port, "movie:take-video", OWNER, PRODUCTION, shot["id"], take["id"]) == (200, video)
        assert queue.read_bytes() == original_queue and outside.read_bytes() == video
        assert video_response(port, "movie:one-off-video", OWNER, ONE_OFF) == (200, video)

    with packaged_server(bundle, root, env, use_fixture_exchange=True) as port:
        assert bridge(port, "movie:read", OWNER, PRODUCTION) == adopted
        assert video_response(port, "movie:take-video", OWNER, PRODUCTION, shot["id"], take["id"]) == (200, video)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--package", type=Path, default=DEFAULT_PACKAGE)
    args = parser.parse_args()
    with tempfile.TemporaryDirectory(prefix="antimatter-movie-media-") as temporary:
        verify(args.package.resolve(), Path(temporary))
    print("Packaged Movie read only owned video, copied its library take, preserved metadata, and reopened the new shot.")


if __name__ == "__main__":
    main()
