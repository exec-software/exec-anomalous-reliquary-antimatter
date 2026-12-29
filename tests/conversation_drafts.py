#!/usr/bin/env python3
"""Exercise delayed conversation checkpoints on an isolated packaged server."""

from argparse import ArgumentParser
from pathlib import Path
from tempfile import TemporaryDirectory

from agent_tasks import application
from chat_attachment_capacity import bridge
from conversation_receipts import expected
from conversation_transfer import OWNER, PAGE, control, document, message, start_write, upload
from movie_media import private_dir


def draft(text, *attachments):
    return {"text": text, "attachments": list(attachments)}


def checkpoint(path):
    info = path.stat()
    return info.st_ino, info.st_mtime_ns, path.read_bytes()


def verify(package, root):
    profile = private_dir(root / "profile")
    path = profile / "conversations.json"
    with application(package, root / "first", profile) as (port, _):
        assert bridge(port, "chat:renderer-ready", OWNER, PAGE)

        def save(patch, *args, code=200):
            return bridge(port, "conversations:save", patch, *args, code=code)

        created = save(document(0, []))
        row = created["threads"][0] | {"messages": [message("note", "Keep this note.")]}
        edited = save(created | {"threads": [row]})
        earlier = save(edited | {"drafts": {"synthetic": draft("Old text")}})
        assert earlier["revision"] == 3 and earlier["threads"][0]["revision"] == 2

        clear = earlier | {"drafts": {}}
        cleared = save(clear)
        assert cleared == edited | {"revision": 4}
        before = checkpoint(path)
        assert save(clear, "receipt") == expected(cleared)
        assert save(earlier, "receipt") == expected(cleared)
        assert save(earlier) == cleared
        assert checkpoint(path) == before

        attachment = {"name": "note.txt", "content": "Private attachment", "size": 18}
        drafts = {"synthetic": draft("Newer unsent text", attachment)}
        latest = save(cleared | {"drafts": drafts})
        assert latest == cleared | {"revision": 5, "drafts": drafts}
        before = checkpoint(path)
        assert save(earlier, "receipt") == expected(latest)
        assert save(cleared) == latest
        assert save(earlier | {"drafts": []}, code=422)
        assert save(latest | {"revision": 6}, code=422)

        # This upload starts after the newer save. Its file generation is
        # current, but its submitted store revision and draft are stale.
        large = earlier | {"drafts": {"synthetic": draft("x" * (1024 * 1024))}}
        ticket, data = start_write(port, large)
        upload(port, ticket, data)
        assert control(port, "commit", ticket, "receipt") == expected(latest)
        assert control(port, "close", ticket) is None
        assert checkpoint(path) == before
        assert bridge(port, "conversations:load") == latest

        # Thread edits still merge independently. A new local row may carry
        # a first draft, but omitted, forged and dead identifiers cannot
        # remove or replace a saved draft.
        renamed = earlier["threads"][0] | {"title": "Renamed"}
        new = {"id": "local", "title": "Local", "createdAt": 3, "messages": []}
        local = draft("New chat")
        mixed = save(earlier | {"threads": [renamed, new],
                                "drafts": {"local": local, "orphan": draft("Ignore")}})
        assert mixed["revision"] == 6 and mixed["drafts"] == drafts | {"local": local}
        assert mixed["threads"] == [renamed | {"revision": 3}, new | {"revision": 1}]
        before = checkpoint(path)
        duplicate = new | {"revision": 0}
        assert save(earlier | {"threads": [renamed, duplicate],
                               "drafts": {"local": draft("Stale")}}) == mixed
        assert checkpoint(path) == before

    with application(package, root / "restart", profile) as (port, _):
        assert bridge(port, "conversations:load") == mixed
        assert checkpoint(path) == before
        # An explicit current checkpoint may still clear all drafts.
        empty = bridge(port, "conversations:save", mixed | {"drafts": {}})
        assert empty == mixed | {"revision": 7, "drafts": {}}
        before = checkpoint(path)

    with application(package, root / "after-clear", profile) as (port, _):
        assert bridge(port, "conversations:save", mixed, "receipt") == expected(empty)
        assert bridge(port, "conversations:load") == empty
        assert checkpoint(path) == before


if __name__ == "__main__":
    parser = ArgumentParser(description=__doc__)
    parser.add_argument("--package", required=True, type=Path)
    args = parser.parse_args()
    with TemporaryDirectory(prefix="antimatter-drafts-") as directory:
        verify(args.package.resolve(), Path(directory))
    print("Delayed inline and staged drafts, attachments, mixed edits and restart passed.")
