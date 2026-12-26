#!/usr/bin/env python3
"""Verify bounded, revision-authorized conversation transfers on the ELF server."""

from argparse import ArgumentParser
from hashlib import sha256
import json
from pathlib import Path
import stat
import subprocess
from tempfile import TemporaryDirectory

from agent_tasks import application
from chat_attachment_capacity import bridge
from elf_package import request
from movie_media import private_dir, put_private
from movie_workbench import OWNER
from remote_desktop_view import chromium


MIB = 1024 * 1024
CHUNK = 512 * 1024
PAGE = "synthetic-snapshot-page"
NEXT_PAGE = "synthetic-next-snapshot-page"
OTHER_OWNER = "f" * 48
PATH = "/api/conversation-transfer"


def encode(value):
    return json.dumps(value, ensure_ascii=False, separators=(",", ":")).encode()


def control(port, action, *args, owner=OWNER, page=PAGE, code=200):
    return bridge(port, "conversation-transfer:" + action, owner, page, *args, code=code)


def chunk(port, ticket, offset, body=None, *, owner=OWNER, page=PAGE, code=200, origin=None):
    status, raw = request(port, "POST", PATH, headers={
        "Origin": f"http://127.0.0.1:{port}" if origin is None else origin,
        "Content-Type": "application/octet-stream",
        "X-Antimatter-Window": owner, "X-Antimatter-Page": page,
        "X-Antimatter-Transfer": ticket, "X-Antimatter-Offset": str(offset),
        "X-Antimatter-Operation": "read" if body is None else "write",
    }, body=body, timeout=35)
    assert status == code, (status, raw[:300])
    if code != 200:
        return json.loads(raw)["error"]
    if body is not None:
        assert json.loads(raw) == {"ok": True, "result": offset + len(body)}
    return raw


def start_write(port, value, **session):
    data = encode(value)
    return control(port, "begin-write", value["revision"], len(data), **session)["transfer"], data


def upload(port, ticket, data, **session):
    for offset in range(0, len(data), CHUNK):
        chunk(port, ticket, offset, data[offset:offset + CHUNK], **session)


def download(port, descriptor, **session):
    identity, size = descriptor["transfer"], descriptor["bytes"]
    parts = []
    for offset in range(0, size, CHUNK):
        packet = chunk(port, identity, offset, **session)
        assert len(packet) == min(CHUNK, size - offset)
        parts.append(packet)
    control(port, "close", identity, **session)
    return json.loads(b"".join(parts))


def message(identity, value):
    return {"id": identity, "role": "user", "content": value}


def document(revision, messages, title="Synthetic snapshot"):
    return {"version": 1, "revision": revision, "activeThreadId": "synthetic",
            "threads": [{"id": "synthetic", "title": title, "createdAt": 1, "messages": messages}],
            "pinned": [], "drafts": {}}


def large_document(revision, mib=26):
    first = "a" * (13 * MIB)
    tail = [message("part", "b" * (12 * MIB)), message("last", "c" * ((mib - 25) * MIB))]
    empty = encode(document(revision, [message("text", ""), *tail]))
    offset = empty.index(b'"content":"') + len(b'"content":"')
    # Deliberately split this four-byte character across two HTTP chunks.
    prefix = CHUNK - offset - 1
    return document(revision, [message("text", first[:prefix] + "🪐" + first[prefix:]), *tail])


def verify(package, root):
    profile = private_dir(root / "owned-profile")
    launch = root / "first-launch"
    path = profile / "conversations.json"
    with application(package, launch, profile) as (port, _):
        control(port, "begin-read", code=403)
        control(port, "read-selection", ["synthetic"], code=403)
        assert bridge(port, "chat:renderer-ready", OWNER, PAGE)
        assert control(port, "begin-read", True) is None
        check = document(0, [message("initial", "Old profile data")])
        saved = bridge(port, "conversations:save", check)
        assert saved["revision"] == 1 and path.is_file()
        baseline = path.read_bytes()
        for invalid in (b"\xff", b"\x00"):
            corrupt = encode(saved).replace(b"Old profile data", b"Invalid " + invalid)
            broken = control(port, "begin-write", saved["revision"], len(corrupt))["transfer"]
            upload(port, broken, corrupt)
            assert "invalid UTF-8" in control(port, "commit", broken, code=422)
            assert path.read_bytes() == baseline
        pending = saved | {"activeThreadId": None}
        ticket, data = start_write(port, pending)
        control(port, "begin-write", 1, 2, code=422)
        control(port, "commit", ticket, code=422)
        chunk(port, ticket, 1, data, code=422)
        chunk(port, ticket, 0, data, code=403, page=NEXT_PAGE)
        chunk(port, ticket, 0, data, code=403, origin="http://elsewhere.invalid")
        assert path.read_bytes() == baseline
        upload(port, ticket, data)
        chunk(port, ticket, 0, data, code=422)
        followed = bridge(port, "conversations:save", saved | {"drafts": {"synthetic": {"text": "Earlier edit", "attachments": []}}})
        current = path.read_bytes()
        assert followed["revision"] == 2
        for invalid in ([], [""], ["bad\nkey"], [2], {"id": "synthetic"}):
            control(port, "read-selection", invalid, code=422)
        assert control(port, "read-selection", ["synthetic"]) == {"stored": followed}
        missing = control(port, "read-selection", ["not-found"])["stored"]
        assert missing == followed | {"threads": []}
        assert "changed" in control(port, "commit", ticket, code=422)
        assert path.read_bytes() == current

        ticket, data = start_write(port, followed | {"activeThreadId": None})
        upload(port, ticket, data)
        replacement = profile / "synthetic-replacement"
        put_private(replacement, current)
        replacement.replace(path)
        assert "changed" in control(port, "commit", ticket, code=422)
        assert path.read_bytes() == current

        ticket, data = start_write(port, followed)
        upload(port, ticket, data)
        put_private(launch / "exchange" / "window-authority", OTHER_OWNER.encode())
        control(port, "commit", ticket, code=403)
        assert bridge(port, "chat:renderer-ready", OTHER_OWNER, NEXT_PAGE)
        control(port, "commit", ticket, page=NEXT_PAGE, owner=OTHER_OWNER, code=422)
        assert path.read_bytes() == current
        put_private(launch / "exchange" / "window-authority", OWNER.encode())
        assert bridge(port, "chat:renderer-ready", OWNER, "restored-snapshot-page")
        session = {"page": "restored-snapshot-page"}

        large = large_document(2, 31)
        large["threads"][0]["messages"][-1]["content"] = "c" * (6 * MIB - 16 * 1024)
        large["threads"][0]["revision"] = followed["threads"][0]["revision"]
        large["threads"].append({"id": "second", "title": "Unrelated small conversation", "createdAt": 2,
                                 "messages": [message("small", "Only this small thread was requested.")]})
        large["drafts"]["second"] = {"text": "Unrelated draft", "attachments": []}
        ticket, data = start_write(port, large, **session)
        utf8 = "🪐".encode()
        location = data.index(utf8)
        assert location % CHUNK == CHUNK - 1
        upload(port, ticket, data, **session)
        result = control(port, "commit", ticket, **session)
        stored = download(port, result, **session)
        assert stored["revision"] == 3 and stored["threads"][0]["messages"] == large["threads"][0]["messages"]
        assert 31 * MIB - 16 * 1024 < path.stat().st_size < 31 * MIB
        assert stat.S_IMODE(path.stat().st_mode) == 0o600
        assert bridge(port, "conversations:load") == stored
        selected = control(port, "read-selection", ["second", "second"], **session)["stored"]
        assert selected == stored | {"threads": [stored["threads"][1]]}
        assert len(encode(selected)) < 16384
        large_selection = control(port, "read-selection", ["synthetic"], **session)
        chunk(port, large_selection["transfer"], 0, code=403, page=NEXT_PAGE)
        assert download(port, large_selection, **session) == stored | {"threads": [stored["threads"][0]]}
        stable = sha256(path.read_bytes()).digest()
        refused = large_document(3, 31)
        refused["threads"][0]["revision"] = stored["threads"][0]["revision"]
        ticket, data = start_write(port, refused, **session)
        upload(port, ticket, data, **session)
        assert "exceeds 31 MiB" in control(port, "commit", ticket, code=422, **session)
        assert sha256(path.read_bytes()).digest() == stable
        reader = control(port, "begin-read", True, **session)
        assert reader and reader["bytes"] == path.stat().st_size
        control(port, "close", reader["transfer"], **session)
        chunk(port, reader["transfer"], 0, code=422, **session)

    with application(package, root / "restarted-launch", profile) as (port, _):
        assert bridge(port, "chat:renderer-ready", OWNER, PAGE)
        chunk(port, reader["transfer"], 0, code=422)
        assert download(port, control(port, "begin-read", True)) == stored
        assert sha256(path.read_bytes()).digest() == stable

    fresh = private_dir(root / "fresh-profile")
    with application(package, root / "fresh-launch", fresh) as (port, _):
        assert bridge(port, "chat:renderer-ready", OWNER, PAGE)
        assert not (fresh / "conversations.json").exists()
        ticket, data = start_write(port, large_document(0))
        upload(port, ticket, data)
        descriptor = control(port, "commit", ticket)
        assert descriptor["bytes"] > 26 * MIB
        assert json.loads((fresh / "conversations.json").read_bytes())["revision"] == 1
        assert sorted(path.name for path in fresh.iterdir() if path.name.startswith(".ny-")) == []


def verify_renderer(package, root, browser):
    profile = private_dir(root / "renderer-profile")
    with application(package, root / "renderer-launch", profile) as (port, _), chromium(root, browser) as debug:
        bridge(port, "setup:complete")
        starting = document(0, [message("small", "Small visible conversation")])
        starting["threads"].append({"id": "unrelated", "title": "Unrelated scoped fixture", "createdAt": 2,
                                    "messages": [message("other", "Unrelated retained transcript.")]})
        starting["drafts"]["unrelated"] = {"text": "Retained unrelated draft", "attachments": []}
        bridge(port, "conversations:save", starting)
        subprocess.run([package / "vendor/nodejs/bin/node", Path(__file__).with_name("conversation_transfer_renderer.mjs"),
                        debug, f"http://127.0.0.1:{port}/", OWNER], check=True, timeout=160)


if __name__ == "__main__":
    parser = ArgumentParser(description=__doc__)
    parser.add_argument("--package", required=True, type=Path)
    parser.add_argument("--browser", help="Qualify the large snapshot through the packaged renderer using this Chromium binary.")
    args = parser.parse_args()
    with TemporaryDirectory(prefix="am-conversation-transfer-") as directory:
        package = args.package.resolve(strict=True)
        if args.browser:
            verify_renderer(package, Path(directory), args.browser)
        else:
            verify(package, Path(directory))
            print("Owned conversation transfers verified near-31 MiB UTF-8 readback, restart, revision conflicts, and private over-cap rollback.")
