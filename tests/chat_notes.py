#!/usr/bin/env python3
"""Check per-chat notes, conflict handling, the full byte budget, and cleanup."""

import argparse
from base64 import b64decode, b64encode
from concurrent.futures import ThreadPoolExecutor
from hashlib import sha256
import json
from pathlib import Path
import stat
import tempfile

from elf_package import packaged_server, private_env, request
from smoke import bridge, serve
from workspace_bridge import create_threads


def send_note(port, thread_id, revision, markdown, *, status=200):
    encoded = b64encode(markdown).decode("ascii") if isinstance(markdown, bytes) else markdown
    actual, payload = request(port, "POST", "/api/bridge", headers={
        "Origin": f"http://127.0.0.1:{port}", "Content-Type": "application/json",
    }, body=json.dumps({"channel": "chat-notes:save", "args": [{
        "threadId": thread_id, "expectedRevision": revision, "markdownBase64": encoded,
    }]}), timeout=30)
    response = json.loads(payload)
    assert actual == status, (actual, payload[:100])
    return response.get("result") if status == 200 else response["error"]


def read_note(port, thread_id):
    status, payload = request(port, "POST", "/api/bridge", headers={
        "Origin": f"http://127.0.0.1:{port}", "Content-Type": "application/json",
    }, body=json.dumps({"channel": "chat-notes:get", "args": [thread_id]}), timeout=30)
    assert status == 200, (status, payload[:100])
    return json.loads(payload)["result"]


def check(root, package):
    profile = root / "profile"
    thread = "notes-λ"
    filename = profile / f"chat-note-{sha256(thread.encode()).hexdigest()}.json"

    def server():
        if package:
            return packaged_server(package, root, private_env(root / "runtime") | {"ANTIMATTER_STATE_DIR": str(profile)})
        return serve(profile)

    with server() as port:
        create_threads(port, thread, "other")
        bridge(port, "chat-notes:get", "bogus", status=422)
        bridge(port, "chat-notes:get", "wrong\n", status=422)
        bridge(port, "chat-notes:get", thread, status=403, headers={"Origin": "https://example.invalid"})
        assert read_note(port, thread) == {"threadId": thread, "revision": 0, "updatedAt": None, "markdownBase64": ""}
        assert not filename.exists()
        for invalid in (b"\0", b"\xed\xa0\x80", b"\xc0\x80", b"\xf4\x90\x80\x80", "AB==", "AA*A"):
            send_note(port, thread, 0, invalid, status=422)
        send_note(port, thread, -1, b"negative revision", status=422)

        first = "# Plan λ\r\n\nNotes 👋".encode()
        with ThreadPoolExecutor(2) as pool:
            results = list(pool.map(lambda value: send_note(port, thread, 0, value), (first, b"second")))
        winner = next(result for result in results if result["saved"])
        loser = next(result for result in results if not result["saved"])
        assert loser == {"saved": False, "reason": "conflict", "note": winner["note"]}
        saved = winner["note"]
        assert saved["revision"] == 1 and saved["updatedAt"] > 0
        assert send_note(port, thread, 1, b64decode(saved["markdownBase64"])) == winner
        assert stat.S_IMODE(filename.stat().st_mode) == 0o600
        assert read_note(port, "other")["revision"] == 0
        assert all("markdownBase64" not in entry for entry in bridge(port, "conversations:load")["threads"])

        # Control bytes require several times as much space when escaped into JSON.
        # The bounded transport still accepts a full-size, valid UTF-8 note.
        large = b"\x01" * (512 * 1024 - 4) + "🧪".encode()
        send_note(port, thread, 1, large + b"!", status=422)
        stored = send_note(port, thread, 1, large)["note"]
        assert stored["revision"] == 2 and b64decode(stored["markdownBase64"]) == large

    with server() as port:
        assert read_note(port, thread) == stored
        current = bridge(port, "conversations:load")
        retained = [entry for entry in current["threads"] if entry["id"] != thread]
        result = bridge(port, "conversations:save", {**current, "threads": retained})
        assert result["notesDeleted"] == [thread] and not filename.exists()
        assert "notesDeleted" not in bridge(port, "conversations:load")
        bridge(port, "chat-notes:get", thread, status=422)
    print("Chat Notes verified full-size UTF-8 notes, revision conflicts, restart, and cleanup.")


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--package", type=Path, help="Test a relocated standalone ELF bundle")
    options = parser.parse_args()
    with tempfile.TemporaryDirectory(prefix="antimatter-chat-notes-") as temporary:
        check(Path(temporary), options.package and options.package.resolve())
