#!/usr/bin/env python3
"""Exercise the packaged Doom panel bridge without an existing game or profile."""

from argparse import ArgumentParser
from base64 import b64encode
from hashlib import sha256
import json
from pathlib import Path
import struct
from tempfile import TemporaryDirectory

from elf_package import HOST, bridge, packaged_server, private_env, request

OWNER = "c" * 48
GAME = "freedoom2-0.13.0"
ASSETS = {
    "javascript": "c5ed72bfc6875566aff22244083907cc5111aa87e33f4007e420368102faf51b",
    "wasm": "6922e97650ff306d0fef584eb515d52fd1e09bb77bc7e8287b658e09977b54f7",
    "data": "a8772e088847032510d97ba2312406a6998f21cbab44d4ff10696faa9c0ecd4b",
}


def read_transfer(port, transfer):
    parts = []
    for offset in range(0, transfer["bytes"], 1024 * 1024):
        status, content = request(port, "POST", "/api/bridge", headers={
            "Origin": f"http://{HOST}:{port}",
            "Content-Type": "application/json",
            "Accept": "application/octet-stream",
        }, body=json.dumps({"channel": "doom:read", "args": [OWNER, transfer["id"], offset]}))
        assert (status, len(content)) == (200, min(1024 * 1024, transfer["bytes"] - offset)), (status, content[:256])
        parts.append(content)
    return b"".join(parts)


def save(port, token, slots, status=200):
    encoded = json.dumps(slots, separators=(",", ":"))
    receipt = bridge(port, "doom:save-begin", OWNER, token, len(encoded))
    for offset in range(0, len(encoded), 262144):
        chunk = encoded[offset:offset + 262144]
        assert bridge(port, "doom:save-chunk", OWNER, receipt, offset, chunk) == offset + len(chunk)
    bridge(port, "doom:save-finish", OWNER, receipt, status=status, timeout=12)


def verify(package, runtime, room):
    profile = room / "profile"
    exchange = room / "exchange"
    profile.mkdir(mode=0o700)
    exchange.mkdir(mode=0o700)
    authority = exchange / "window-authority"
    authority.write_text(OWNER)
    authority.chmod(0o600)
    env = private_env(room) | {
        "ANTIMATTER_FOLDER_EXCHANGE": str(exchange),
        "ANTIMATTER_STATE_DIR": str(profile),
    }
    if runtime:
        env["ANTIMATTER_DOOM_RUNTIME"] = str(runtime)
    else:
        env["ANTIMATTER_BUNDLE_DIR"] = str(package)
    saved = profile / "doom-saves" / f"{GAME}.json"
    slot = {"name": "doomsav2.dsg", "base64": b64encode(bytes(range(256)) * 5120).decode()}
    with packaged_server(package, room, env, use_fixture_exchange=True) as port:
        bridge(port, "doom:runtime", OWNER, "javascript", status=403)
        bridge(port, "desktop:update", {"doomEnabled": True}, OWNER)
        bridge(port, "doom:runtime", "another-owner", "javascript", status=403)
        bridge(port, "doom:runtime", OWNER, "../package.json", status=422)
        for asset, digest in ASSETS.items():
            ticket = bridge(port, "doom:runtime", OWNER, asset)
            bridge(port, "doom:read", OWNER, ticket["id"], 1, status=422)
            assert sha256(read_transfer(port, ticket)).hexdigest() == digest, asset
            bridge(port, "doom:read", OWNER, ticket["id"], 0, status=422)

        wad = room / "fixture.wad"
        wad_bytes = struct.pack("<4sII", b"IWAD", 1, 12) + b"\0" * 16
        wad.write_bytes(wad_bytes)
        receipt = bridge(port, "doom:choose-wad", OWNER)
        assert not bridge(port, "doom:poll-wad", OWNER, receipt)["done"]
        reply = exchange / "folder-reply"
        reply.write_text(json.dumps({"id": receipt, "kind": "file", "path": str(wad), "error": ""}))
        reply.chmod(0o600)
        picked = bridge(port, "doom:poll-wad", OWNER, receipt)["wad"]
        assert picked["name"] == wad.name and picked["gameId"] == sha256(wad_bytes).hexdigest()
        assert read_transfer(port, picked["transfer"]) == wad_bytes

        first = bridge(port, "doom:open-session", OWNER, GAME)
        assert json.loads(read_transfer(port, first["transfer"])) == []
        session = bridge(port, "doom:open-session", OWNER, GAME)
        bridge(port, "doom:save-begin", OWNER, first["token"], 2, status=422)
        save(port, session["token"], [slot, slot], status=422)
        assert not saved.exists()
        save(port, session["token"], [slot])
        assert saved.stat().st_mode & 0o777 == 0o600
        assert json.loads(saved.read_bytes()) == {"version": 1, "gameId": GAME, "saves": [slot]}

        newer = {"name": "doomsav3.dsg", "base64": "AQI="}
        save(port, session["token"], [slot, newer])
        before = saved.read_bytes()
        assert json.loads(before)["saves"] == [slot, newer]
        swapped = saved.with_suffix(".saved")
        saved.rename(swapped)
        saved.write_bytes(before)
        saved.chmod(0o600)
        save(port, session["token"], [], status=422)
        assert saved.read_bytes() == swapped.read_bytes() == before

    with packaged_server(package, room, env, use_fixture_exchange=True) as port:
        session = bridge(port, "doom:open-session", OWNER, GAME)
        assert json.loads(read_transfer(port, session["transfer"])) == [slot, newer]
        bridge(port, "doom:open-session", OWNER, "../../elsewhere", status=422)
        authority.write_text("d" * 48)
        bridge(port, "doom:save-begin", OWNER, session["token"], 2, status=403)
        assert saved.read_bytes() == before


if __name__ == "__main__":
    parser = ArgumentParser(description=__doc__)
    parser.add_argument("--package", type=Path, required=True)
    parser.add_argument("--runtime", type=Path)
    args = parser.parse_args()
    with TemporaryDirectory(prefix="am-doom-bridge-") as directory:
        verify(args.package.resolve(), args.runtime and args.runtime.resolve(), Path(directory))
    print("Verified exact Freedoom runtime, native IWAD selection, and private v55-shaped game saves.")
