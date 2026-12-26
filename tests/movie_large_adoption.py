#!/usr/bin/env python3
"""Exercise the v55 clip size when copying a private Recent render to a shot."""

from argparse import ArgumentParser
from hashlib import file_digest
import json
from pathlib import Path
from tempfile import TemporaryDirectory

from desktop_window_actions import reject
from elf_package import bridge, packaged_server, private_env, request
from movie_media import ONE_OFF, PRODUCTION, make_video, private_dir, put_private, seeded_movie
from movie_workbench import OWNER


LIMIT = 512 * 1024 * 1024


def expanded_webm(path, video, size):
    payload = size - len(video) - 6
    with path.open("wb") as clip:
        # EBML Void with a five-byte size. The sparse payload is still part of
        # the clip and the copied bytes must include it.
        clip.write(video)
        clip.write(b"\xec" + ((1 << 35) | payload).to_bytes(5, "big"))
        clip.truncate(size)
    path.chmod(0o600)


def digest(path):
    with path.open("rb") as clip:
        return file_digest(clip, "sha256").hexdigest()


def verify(package, root):
    environment = private_env(root / "runtime")
    video = make_video(root, environment)
    profile, queue, _, original, take = seeded_movie(root, video)
    one_offs = profile / "universes/movie/one-offs"
    admitted = one_offs / take["path"]
    expanded_webm(admitted, video, LIMIT)
    oversize = one_offs / "oversize-recent.webm"
    expanded_webm(oversize, video, LIMIT + 1)
    index = json.loads(queue.read_bytes())
    index["oneOffs"].append(take | {"id": "oversize-recent", "path": oversize.name})
    put_private(queue, json.dumps(index).encode())
    before = queue.read_bytes()
    exchange = private_dir(root / "exchange")
    put_private(exchange / "window-authority", OWNER.encode())
    environment |= {
        "ANTIMATTER_STATE_DIR": str(profile),
        "ANTIMATTER_FOLDER_EXCHANGE": str(exchange),
    }
    with packaged_server(package, root, environment, use_fixture_exchange=True) as port:
        reject(port, "movie:adopt-one-off", 403, "_" * 48, PRODUCTION, ONE_OFF)
        reject(port, "movie:adopt-one-off", 422, OWNER, PRODUCTION, "oversize-recent")
        changed = bridge(port, "movie:adopt-one-off", OWNER, PRODUCTION, ONE_OFF, timeout=45)
        shot = changed["shots"][-1]
        added = shot["takes"][0]
        copied = profile / "universes/movie/assets" / PRODUCTION / added["path"]
        assert changed["shots"][:-1] == original["shots"]
        assert queue.read_bytes() == before
        assert copied.stat().st_size == LIMIT and copied.stat().st_ino != admitted.stat().st_ino
        assert copied.stat().st_mode & 0o777 == 0o600 and digest(copied) == digest(admitted)
        playback = bridge(port, "movie:video-url", OWNER, PRODUCTION, shot["id"], added["id"])
        assert request(port, "GET", playback, headers={"Range": "bytes=-128"}) == (206, bytes(128))

    with packaged_server(package, root, environment, use_fixture_exchange=True) as port:
        reopened = bridge(port, "movie:read", OWNER, PRODUCTION)
        assert reopened["shots"][-1] == shot


if __name__ == "__main__":
    parser = ArgumentParser(description=__doc__)
    parser.add_argument("--package", type=Path, required=True)
    args = parser.parse_args()
    with TemporaryDirectory(prefix="antimatter-large-movie-adoption-") as temporary:
        verify(args.package.resolve(strict=True), Path(temporary))
    print("Movie copied the exact 512 MiB Recent clip, rejected one byte over, and reopened the adopted take.")
