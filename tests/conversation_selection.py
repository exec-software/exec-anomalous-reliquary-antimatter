#!/usr/bin/env python3
"""Verify selection and thread order across delayed inline and staged saves."""

from argparse import ArgumentParser
from pathlib import Path
from tempfile import TemporaryDirectory

from agent_tasks import application
from chat_attachment_capacity import bridge
from conversation_drafts import draft
from conversation_message_pins import pin
from conversation_receipts import expected
from conversation_transfer import OWNER, PAGE, control, document, download, message, start_write, upload
from movie_media import private_dir


def file_state(path):
    info = path.stat()
    return info.st_ino, info.st_mtime_ns, info.st_ctime_ns, path.read_bytes()


def verify(package, root):
    profile = private_dir(root / "profile")
    path = profile / "conversations.json"

    with application(package, root / "first", profile) as (port, _):
        assert bridge(port, "chat:renderer-ready", OWNER, PAGE)

        def save(patch, *args):
            return bridge(port, "conversations:save", patch, *args)

        initial = document(0, [])
        initial["threads"][0]["pinnedAt"] = 10
        created = save(initial)
        row = created["threads"][0] | {"messages": [message("note", "Keep this note")]}
        edited = save(created | {"threads": [row]})
        written = save(edited | {"drafts": {"synthetic": draft("First draft")}})
        bookmarked = save(written | {"pinned": [pin("synthetic", "note", 11)]})
        old = save(bookmarked | {"drafts": {"synthetic": draft("Keep this draft")}})
        assert old["revision"] == 5 and old["threads"][0]["revision"] == 2

        renamed = save(old | {"threads": [old["threads"][0] | {"title": "Renamed"}]})
        second = {"id": "second", "title": "Selected", "createdAt": 2, "messages": []}
        latest = save(renamed | {"activeThreadId": "second", "threads": [second, *renamed["threads"]]})
        assert latest == renamed | {"revision": 7, "activeThreadId": "second",
                                    "threads": [second | {"revision": 1}, *renamed["threads"]]}
        before = file_state(path)

        # Selection and order are independent, including when one is omitted.
        for patch in (old, {"revision": 5, "threads": old["threads"]},
                      {"revision": 5, "activeThreadId": "synthetic"},
                      {"revision": 5, "activeThreadId": None},
                      old | {"threads": latest["threads"]},
                      {"revision": 5, "threads": latest["threads"][::-1]}):
            assert save(patch, "receipt") == expected(latest)
            assert save(patch) == latest
            assert file_state(path) == before

        for mode in ((), ("receipt",)):
            ticket, data = start_write(port, old)
            upload(port, ticket, data)
            result = control(port, "commit", ticket, *mode)
            if mode:
                assert result == expected(latest)
                assert control(port, "close", ticket) is None
            else:
                assert download(port, result) == latest
            assert file_state(path) == before

    with application(package, root / "restart", profile) as (port, _):
        assert bridge(port, "conversations:load") == latest
        assert file_state(path) == before

        # The first thread can still be edited against its own current row
        # revision. Its saved position and the host selection survive the merge.
        changed = renamed["threads"][0] | {"title": "Edited again"}
        local = {"id": "local", "title": "Local", "createdAt": 3, "messages": []}
        merged = bridge(port, "conversations:save", renamed | {"threads": [local, changed]})
        assert merged == latest | {"revision": 8, "threads": [
            latest["threads"][0], changed | {"revision": 4}, local | {"revision": 1},
        ]}

        current = merged | {"activeThreadId": "synthetic", "threads": merged["threads"][::-1]}
        selected = bridge(port, "conversations:save", current)
        assert selected == current | {"revision": 9}
        cleared = bridge(port, "conversations:save", {"revision": 9, "activeThreadId": None})
        assert cleared == selected | {"revision": 10, "activeThreadId": None}
        before = file_state(path)
        assert bridge(port, "conversations:save", selected) == cleared
        assert file_state(path) == before

        # Legacy patches without a store revision still select a live chat.
        chosen = bridge(port, "conversations:save", {"activeThreadId": "second"})
        assert chosen == cleared | {"revision": 11, "activeThreadId": "second"}

        # The bound applies to the merged rows. Updating a full list needs
        # no free slot, but an additional chat must leave the file untouched.
        extra = [local | {"id": f"local-{i}"} for i in range(197)]
        full = bridge(port, "conversations:save", {"revision": 10, "threads": extra})
        assert full == chosen | {"revision": 12, "threads": [
            *chosen["threads"], *(item | {"revision": 1} for item in extra),
        ]}
        before = file_state(path)
        assert bridge(port, "conversations:save", chosen, "receipt") == expected(full)
        overflow = {"revision": 11, "threads": [local | {"id": "overflow"}]}
        assert bridge(port, "conversations:save", overflow, code=422)
        assert file_state(path) == before


if __name__ == "__main__":
    parser = ArgumentParser(description=__doc__)
    parser.add_argument("--package", required=True, type=Path)
    args = parser.parse_args()
    with TemporaryDirectory(prefix="antimatter-selection-") as directory:
        verify(args.package.resolve(), Path(directory))
    print("Delayed selection and order, staged and inline saves, mixed edits and restart passed.")
