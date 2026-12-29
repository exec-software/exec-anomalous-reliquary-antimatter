#!/usr/bin/env python3
"""Verify message bookmarks across delayed desktop saves and a server restart."""

from argparse import ArgumentParser
from pathlib import Path
from tempfile import TemporaryDirectory

from agent_tasks import application
from chat_attachment_capacity import bridge
from conversation_drafts import checkpoint, draft
from conversation_receipts import expected
from conversation_transfer import OWNER, PAGE, control, document, message, start_write, upload
from movie_media import private_dir


def pin(thread, target, stamp):
    return {"id": f"pin-{target}", "threadId": thread, "messageId": target,
            "snippet": f"Private bookmark {target}", "sourceName": "Fixture", "createdAt": stamp}


def verify(package, root):
    profile = private_dir(root / "profile")
    path = profile / "conversations.json"
    with application(package, root / "first", profile) as (port, _):
        assert bridge(port, "chat:renderer-ready", OWNER, PAGE)

        def save(patch, *args, code=200):
            return bridge(port, "conversations:save", patch, *args, code=code)

        initial = document(0, [message("one", "First"), message("two", "Second")])
        initial["threads"][0]["pinnedAt"] = 100
        initial["threads"].append({"id": "other", "title": "Other", "createdAt": 2,
                                   "messages": [message("three", "Third")]})
        empty = save(initial)
        original = pin("synthetic", "one", 101)
        pinned = save(empty | {"pinned": [original]})
        assert pinned == empty | {"revision": 2, "pinned": [original]}
        assert pinned["threads"][0]["pinnedAt"] == 100
        before = checkpoint(path)
        assert save(empty, "receipt") == expected(pinned)
        assert save(empty) == pinned
        assert checkpoint(path) == before

        cleared = save(pinned | {"pinned": []})
        assert cleared == empty | {"revision": 3}
        before = checkpoint(path)
        assert save(pinned) == cleared
        assert save(pinned, "receipt") == expected(cleared)
        assert checkpoint(path) == before

        # Stored pin order deliberately differs from the thread list.
        current_pins = [pin("other", "three", 102), pin("synthetic", "two", 103)]
        drafts = {"synthetic": draft("Keep this draft")}
        latest = save(cleared | {"pinned": current_pins, "drafts": drafts})
        assert latest == cleared | {"revision": 4, "pinned": current_pins, "drafts": drafts}
        before = checkpoint(path)
        assert save(pinned) == latest
        assert save(pinned | {"pinned": {}}, code=422)
        assert save(latest | {"pinned": "invalid"}, "receipt", code=422)

        # Start the upload after the newer write so only the submitted
        # snapshot revision is stale, not the captured file generation.
        ticket, data = start_write(port, pinned)
        upload(port, ticket, data)
        assert control(port, "commit", ticket, "receipt") == expected(latest)
        assert control(port, "close", ticket) is None
        assert bridge(port, "conversations:load") == latest
        assert checkpoint(path) == before

        local = {"id": "local", "title": "New chat", "createdAt": 3,
                 "messages": [message("four", "Fourth"), message("five", "Fifth")]}
        local_pin = pin("local", "four", 104)
        # Removing a pin uses its global ID. Toggling one uses its thread
        # and message. Neither identity should bind to two bookmarks.
        collision = pin("local", "five", 105) | {"id": current_pins[0]["id"]}
        duplicate = local_pin | {"id": "other-pin-id"}
        local_draft = draft("New local draft")
        mixed = save(pinned | {
            "threads": pinned["threads"] + [local],
            "pinned": [collision, local_pin, duplicate, original, pin("orphan", "missing", 106)],
            "drafts": {"local": local_draft, "orphan": draft("Ignore")},
        })
        assert mixed == latest | {
            "revision": 5, "threads": latest["threads"] + [local | {"revision": 1}],
            "pinned": current_pins + [local_pin], "drafts": drafts | {"local": local_draft},
        }
        before = checkpoint(path)

    with application(package, root / "restart", profile) as (port, _):
        assert bridge(port, "conversations:load") == mixed
        assert bridge(port, "conversations:save", latest, "receipt") == expected(mixed)
        assert checkpoint(path) == before
        changed = bridge(port, "conversations:save", mixed | {"pinned": [original]})
        assert changed == mixed | {"revision": 6, "pinned": [original]}
        assert changed["threads"][0]["pinnedAt"] == 100


if __name__ == "__main__":
    parser = ArgumentParser(description=__doc__)
    parser.add_argument("--package", required=True, type=Path)
    args = parser.parse_args()
    with TemporaryDirectory(prefix="antimatter-message-pins-") as directory:
        verify(args.package.resolve(), Path(directory))
    print("Delayed inline and staged message pins, unpin, mixed drafts, pin order and restart passed.")
