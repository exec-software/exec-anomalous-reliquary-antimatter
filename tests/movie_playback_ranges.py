#!/usr/bin/env python3
"""Verify authorized ranged playback in the standalone packaged Movie workbench."""

from argparse import ArgumentParser
from contextlib import contextmanager
from hashlib import sha256
from http.client import HTTPConnection
from pathlib import Path
import re
from tempfile import TemporaryDirectory

from elf_package import bridge, packaged_server, private_env
from movie_media import OTHER, ONE_OFF, PRODUCTION, SHOT, TAKE, make_video, private_dir, put_private, seeded_movie
from movie_workbench import OWNER


VIDEO_URL = re.compile(r"/api/movie/video/[0-9a-f-]{36}\Z")
MOVIE_LIMIT = 512 * 1024 * 1024


@contextmanager
def media(port, target, method="GET", **headers):
    client = HTTPConnection("127.0.0.1", port, timeout=10)
    try:
        client.request(method, target, headers=headers)
        yield client.getresponse()
    finally:
        client.close()


def mint(port, production=None, shot=None, take=ONE_OFF, *, owner=OWNER, status=200):
    url = bridge(port, "movie:video-url", owner, production, shot, take, status=status)
    if status == 200:
        assert VIDEO_URL.fullmatch(url), url
    return url


def digest(stream):
    digestor = sha256()
    size = 0
    while block := stream.read(1 << 16):
        digestor.update(block)
        size += len(block)
    return digestor.digest(), size


def verify(bundle, room):
    environment = private_env(room / "runtime")
    video = make_video(room, environment)
    profile, queue, _, _, _ = seeded_movie(room, video)
    exchange = private_dir(room / "exchange")
    authority = exchange / "window-authority"
    put_private(authority, OWNER.encode())
    environment |= {"ANTIMATTER_STATE_DIR": str(profile), "ANTIMATTER_FOLDER_EXCHANGE": str(exchange)}

    with packaged_server(bundle, room, environment, use_fixture_exchange=True) as port:
        mint(port, owner="0" * 48, status=403)
        mint(port, OTHER, SHOT, TAKE, status=404)
        mint(port, PRODUCTION, "wrong-shot", TAKE, status=404)
        mint(port, PRODUCTION, None, ONE_OFF, status=404)
        mint(port, "", "", ONE_OFF, status=404)
        mint(port, take="finished.webm", status=404)
        for take in ("missing-take", "linked-take", "wrong-take", "broken-take"):
            mint(port, PRODUCTION, SHOT, take, status=404)

        one_off = mint(port)
        production = mint(port, PRODUCTION, SHOT, TAKE)
        assert one_off != production and mint(port) == one_off
        for path in (one_off, production):
            with media(port, path) as reply:
                assert reply.status == 200 and reply.read() == video
                assert reply.getheader("Content-Type") == "video/webm"
                assert reply.getheader("Cache-Control") == "no-store"
                assert reply.getheader("Cross-Origin-Resource-Policy") == "same-origin"
                assert reply.getheader("Accept-Ranges") == "bytes"
            with media(port, path, "HEAD", Range="bytes=1-3") as reply:
                assert reply.status == 200 and reply.getheader("Content-Length") == str(len(video))
                assert reply.getheader("Content-Range") is None and reply.read() == b""
            for span, start, finish in (
                ("bytes=1-3", 1, 3),
                ("bytes=128-", 128, len(video) - 1),
                ("bytes=-7", len(video) - 7, len(video) - 1),
            ):
                with media(port, path, Range=span) as reply:
                    assert reply.status == 206 and reply.read() == video[start:finish + 1]
                    assert reply.getheader("Content-Length") == str(finish - start + 1)
                    assert reply.getheader("Content-Range") == f"bytes {start}-{finish}/{len(video)}"
            with media(port, path, Range=f"bytes={len(video)}-") as reply:
                assert reply.status == 416 and reply.read() == b""
                assert reply.getheader("Content-Range") == f"bytes */{len(video)}"

        with media(port, "/api/movie/video/00000000-0000-4000-8000-000000000000") as reply:
            assert reply.status == 404
        with media(port, one_off + "?take=" + TAKE) as reply:
            assert reply.status == 404
        with media(port, one_off, "POST") as reply:
            assert reply.status == 405 and reply.getheader("Allow") == "GET, HEAD"
        with media(port, one_off, Host="localhost") as reply:
            assert reply.status == 403
        with media(port, one_off, Origin="http://127.0.0.1:1") as reply:
            assert reply.status == 404
        with media(port, one_off, **{"Sec-Fetch-Site": "same-site"}) as reply:
            assert reply.status == 404

        large_file = profile / "universes/movie/assets" / PRODUCTION / "oversize.webm"
        large = mint(port, PRODUCTION, SHOT, "oversize-take")
        with large_file.open("rb") as expected, media(port, large) as reply:
            assert reply.status == 200 and int(reply.getheader("Content-Length")) > 32 * 1024 * 1024
            assert digest(reply) == digest(expected)
        with large_file.open("r+b") as stream:
            stream.truncate(MOVIE_LIMIT)
        with media(port, large, Range="bytes=0-1") as reply:
            assert reply.status == 404, "Old lease mixed bytes across a file change."
        capped = mint(port, PRODUCTION, SHOT, "oversize-take")
        assert capped != large
        with media(port, capped, "HEAD") as reply:
            assert reply.status == 200 and reply.getheader("Content-Length") == str(MOVIE_LIMIT)
        with media(port, capped, Range="bytes=-2") as reply:
            assert reply.status == 206 and reply.read() == bytes(2)
            assert reply.getheader("Content-Range") == f"bytes {MOVIE_LIMIT - 2}-{MOVIE_LIMIT - 1}/{MOVIE_LIMIT}"
        with large_file.open("r+b") as stream:
            stream.truncate(MOVIE_LIMIT + 1)
        mint(port, PRODUCTION, SHOT, "oversize-take", status=404)

        replacement = queue.with_name("replacement.webm")
        put_private(replacement, video)
        take_file = profile / "universes/movie/one-offs/finished.webm"
        replacement.replace(take_file)
        with media(port, one_off, Range="bytes=0-1") as reply:
            assert reply.status == 404, "Another inode inherited the old lease."
        one_off = mint(port)
        revoked = "b" * 48
        put_private(authority, revoked.encode())
        with media(port, one_off, Range="bytes=0-1") as reply:
            assert reply.status == 404
        current = mint(port, owner=revoked)
        assert current != one_off

        # Indexed membership is rechecked independently of the stable media file.
        queue.rename(queue.with_name("queue.retired"))
        with media(port, current, Range="bytes=0-1") as reply:
            assert reply.status == 404
        with media(port, mint(port, PRODUCTION, SHOT, TAKE, owner=revoked), Range="bytes=0-1") as reply:
            assert reply.status == 206
        mint(port, owner=revoked, status=404)


if __name__ == "__main__":
    parser = ArgumentParser(description=__doc__)
    parser.add_argument("--package", type=Path, required=True)
    args = parser.parse_args()
    with TemporaryDirectory(prefix="antimatter-movie-playback-") as temporary:
        verify(args.package.resolve(strict=True), Path(temporary))
    print("Private Movie playback passed ownership, scope, 200/206/416/HEAD, complete transfer, and 512 MiB bounds.")
