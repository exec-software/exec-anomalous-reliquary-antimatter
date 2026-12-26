#!/usr/bin/env python3
"""Test private, streamed Lambda backgrounds against the packaged ELF server."""

import argparse
from base64 import b64decode, b64encode
from hashlib import sha256
from pathlib import Path
import struct
from tempfile import TemporaryDirectory
from zlib import compress, crc32

from agent_tasks import application
from elf_package import DEFAULT_PACKAGE, bridge
from movie_media import private_dir
from movie_workbench import OWNER


def picture():
    # A real lossless 512 x 400 image spanning four upload and two download chunks.
    def chunk(kind, data):
        return struct.pack(">I", len(data)) + kind + data + struct.pack(">I", crc32(kind + data))

    header = struct.pack(">2I5B", 512, 400, 8, 2, 0, 0, 0)
    rows = (b"\0" + b"\x91\x20\x3f" * 512) * 400
    return b"\x89PNG\r\n\x1a\n" + chunk(b"IHDR", header) + chunk(b"IDAT", compress(rows, 0)) + chunk(b"IEND", b"")


def call(port, action, *, owner=OWNER, status=200, **fields):
    return bridge(port, "lambda-background:action", owner, {"action": action, **fields}, status=status, timeout=30)


def verify(package, root):
    profile = private_dir(root / "profile")
    png = picture()
    with application(package, root / "first", profile) as (port, _):
        call(port, "get", owner="incorrect", status=403)
        empty = call(port, "get")
        assert empty["choice"]["source"] == "none" and not empty["media"]
        live = empty["choice"] | {"source": "web", "url": "https://example.com/", "treatment": "crt"}
        for invalid in ["file:///tmp/x", "http://localhost/", "data:text/html,test", "https://", "https://host\n"]:
            call(port, "set", choice=live | {"url": invalid}, status=422)
        assert call(port, "set", choice=live)["choice"] == live
        image = live | {"source": "image", "url": "local", "name": "wall.png"}
        call(port, "set", choice=image, media="../outside", status=422)
        call(port, "upload", choice=image, mime="image/png", bytes=536870913, status=422)
        call(port, "upload", choice=image, mime="text/html", bytes=12, status=422)
        bad = call(port, "upload", choice=image, mime="image/png", bytes=12)
        call(port, "chunk", receipt=bad, offset=0, data=b64encode(b"x" * 12).decode(), status=422)
        assert call(port, "get")["choice"] == live

        receipt = call(port, "upload", choice=image, mime="image/png", bytes=len(png))
        call(port, "chunk", receipt=receipt, offset=1, data="eA==", status=422)
        call(port, "chunk", receipt="wrong", offset=0, data="eA==", status=422)
        call(port, "finish", receipt=receipt, status=422)
        for offset in range(0, len(png), 196608):
            data = png[offset:offset + 196608]
            assert call(port, "chunk", receipt=receipt, offset=offset, data=b64encode(data).decode()) == offset + len(data)
        stored = call(port, "finish", receipt=receipt)
        assert stored["sha256"] == sha256(png).hexdigest()
        assert stored["choice"] == image
        call(port, "finish", receipt=receipt, status=422)
        media = stored["media"]
        owned = profile / "lambda-media" / f"{media}.bin"
        assert owned.read_bytes() == png
        for path in [owned, profile / "lambda-background.json"]:
            assert path.stat().st_mode & 0o777 == 0o600
        call(port, "set", choice=image, media="wrong", status=422)
        adjusted = call(port, "set", choice=image | {"dim": 0.15, "fit": "contain"}, media=media)

    with application(package, root / "second", profile) as (port, _):
        assert call(port, "get") == adjusted
        call(port, "download", media="../not-owned", status=422)
        ticket = call(port, "download", media=media)
        received = bytearray()
        while len(received) < len(png):
            data = call(port, "chunk", offset=len(received), receipt=ticket)
            assert data
            received.extend(b64decode(data, validate=True))
        assert received == png
        call(port, "chunk", offset=0, receipt=ticket, status=422)

        # A same-length substitution still fails verification at the end.
        owned.write_bytes(png[:-1] + bytes([png[-1] ^ 1]))
        ticket = call(port, "download", media=media)
        assert call(port, "chunk", receipt=ticket, offset=0)
        call(port, "chunk", receipt=ticket, offset=589824, status=422)
        assert call(port, "set", choice=empty["choice"]) == empty
        assert not owned.exists()


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--package", type=Path, default=DEFAULT_PACKAGE)
    args = parser.parse_args()
    with TemporaryDirectory(prefix="lambda-profile-check-") as directory:
        verify(args.package.resolve(), Path(directory))
    print("Lambda background ownership, HTTPS, private media, restart, integrity and cleanup passed.")
