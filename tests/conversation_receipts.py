#!/usr/bin/env python3
"""Exercise compact acknowledgements against the real NIL conversation store."""

from argparse import ArgumentParser
from copy import deepcopy
from pathlib import Path
from tempfile import TemporaryDirectory

from agent_tasks import application
from chat_attachment_capacity import bridge
from conversation_transfer import (
    NEXT_PAGE, OWNER, PAGE, control, document, download, encode, message, start_write, upload,
)
from image_preview import choose
from movie_media import private_dir


def expected(snapshot):
    # Title is internal bridge metadata. The public receipt contains no title.
    fields = ("id", "title", "revision", "directory", "workspaceBinding")
    return {
        "revision": snapshot["revision"],
        "threads": [{k: row[k] for k in fields if k in row} for row in snapshot["threads"]],
    }


def verify(package, root):
    profile = private_dir(root / "profile")
    workspace = private_dir(root / "Chosen folder")
    launch = root / "first"
    with application(package, launch, profile) as (port, _):
        assert bridge(port, "chat:renderer-ready", OWNER, PAGE)
        initial = document(0, [message("question", "Private question")], 'Résumé "λ"')
        initial["threads"][0]["workspaceBinding"] = {"confirmed": True, "path": "/forged"}
        initial["threads"].append({"id": "other", "title": "Other", "createdAt": 2, "messages": []})
        initial["drafts"] = {"synthetic": {"text": "Private draft", "attachments": []}}
        bridge(port, "conversations:save", initial, "invalid", code=400)
        assert bridge(port, "conversations:load")["revision"] == 0
        receipt = bridge(port, "conversations:save", initial, "receipt")
        saved = bridge(port, "conversations:load")
        assert receipt == expected(saved)
        assert "workspaceBinding" not in receipt["threads"][0]
        assert "Private" not in str(receipt)
        assert bridge(port, "conversations:save", saved, "receipt") == receipt

        choose(port, launch / "exchange", "synthetic", workspace)
        bound = bridge(port, "conversations:load")
        row = bound["threads"][0]
        assert row["workspaceBinding"]["confirmed"] is True
        grant = row["workspaceBinding"]
        row["workspaceBinding"] = {"path": "/forged", "confirmed": True}
        row["title"] = "After rename"
        ack = bridge(port, "conversations:save", bound, "receipt")
        accepted = bridge(port, "conversations:load")
        assert ack == expected(accepted) and ack["threads"][0]["workspaceBinding"] == grant

        # A delayed renderer cannot pass off an obsolete row as its saved result.
        stale = deepcopy(saved)
        stale["threads"][0]["title"] = "Ignored old name"
        stale_ack = bridge(port, "conversations:save", stale, "receipt")
        accepted = bridge(port, "conversations:load")
        assert stale_ack == expected(accepted)
        assert stale_ack["threads"][0]["title"] == "After rename"

        pending = deepcopy(accepted)
        pending["threads"][0]["messages"].append(message("response", "large 🪐" * 170000))
        pending["threads"].pop()
        ticket, data = start_write(port, pending)
        upload(port, ticket, data)
        control(port, "commit", ticket, "receipt", page=NEXT_PAGE, code=403)
        control(port, "commit", ticket, "invalid", code=400)
        assert bridge(port, "conversations:load") == accepted

        # A receipt never reserves a response download slot. Existing readers
        # keep their own generation even after publication of a new revision.
        reads = [control(port, "begin-read") for _ in range(2)]
        ack = control(port, "commit", ticket, "receipt")
        assert len(encode(ack)) < 2048 and len(data) > 1024 * 1024
        assert ack["notesDeleted"] == ["other"]
        assert control(port, "close", ticket) is None
        for reader in reads:
            assert download(port, reader) == accepted
        persisted = bridge(port, "conversations:load")
        assert ack == expected(persisted) | {"notesDeleted": ["other"]}
        assert persisted["threads"][0]["messages"] == pending["threads"][0]["messages"]
        assert "notesDeleted" not in persisted

        ticket, data = start_write(port, persisted | {"activeThreadId": None})
        upload(port, ticket, data)
        latest = bridge(port, "conversations:save", {"drafts": {}}, "receipt")
        assert "changed" in control(port, "commit", ticket, "receipt", code=422)
        assert latest == expected(bridge(port, "conversations:load"))
        assert "notesDeleted" not in latest
        print(f"Staged {len(data)} bytes, acknowledged in {len(encode(ack))} bytes.")
    with application(package, root / "restart", profile) as (port, _):
        restored = bridge(port, "conversations:load")
        assert restored["activeThreadId"] == "synthetic"
        assert restored["threads"] == persisted["threads"] and restored["drafts"] == {}
        assert expected(restored) == latest
        assert bridge(port, "conversations:save", {"revision": restored["revision"]}) == restored


if __name__ == "__main__":
    parser = ArgumentParser()
    parser.add_argument("--package", type=Path, required=True)
    args = parser.parse_args()
    with TemporaryDirectory(prefix="antimatter-receipt-") as directory:
        verify(args.package.resolve(), Path(directory))
    print("Inline and staged receipts, stale writes, deletion, workspace authority and restart passed.")
