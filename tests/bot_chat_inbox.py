"""Verify the standalone Bot Chat inbox with only private disposable files."""

from argparse import ArgumentParser
import json
from pathlib import Path
from tempfile import TemporaryDirectory

from agent_tasks import application
from chat_turn_budget import OWNER
from desktop_window_actions import until
from elf_package import bridge
from movie_media import private_dir, put_private


def verify(bundle, room):
    profile = private_dir(room / "profile")
    inbox = profile / "bot-chat-inbox"
    with application(bundle, room / "server", profile) as (port, _):
        def drop(name, **values):
            target = inbox / name
            put_private(target, json.dumps(values).encode())
            return target

        def revision():
            return bridge(port, "bot-chat:inbox-revision", OWNER)

        until(inbox.is_dir, "private Bot Chat Inbox setup", timeout=5)
        assert (inbox.stat().st_mode & 0o777) == 0o700
        bridge(port, "bot-chat:inbox-revision", "f" * 48, status=403)
        assert revision() == 0
        data = {"channel": "general", "author": "Outside fixture", "body": "Only local public discussion.",
                "clientMessageId": "external-001"}
        waiting = drop("first.json", **data)
        assert waiting.exists() and revision() == 0
        outside = room / "private.json"
        put_private(outside, json.dumps(data | {"body": "Outside the inbox."}).encode())
        (inbox / "link.json").symlink_to(outside)
        malformed = inbox / "malformed.json"
        put_private(malformed, b'{"channel":')
        oversized = inbox / "oversized.json"
        put_private(oversized, b"x" * 65537)
        unknown = drop("unknown.json", **(data | {"channel": "unknown"}))
        state = bridge(port, "bot-chat:configure", OWNER, {"enabled": True})
        channel = state["channels"][0]["id"]

        def history():
            return bridge(port, "bot-chat:read", OWNER, channel, {})["messages"]

        until(lambda: revision() == 1 and not waiting.exists() and not unknown.exists(), "one Inbox sweep", timeout=9)
        posts = history()
        assert len(posts) == 1
        assert posts[0]["sender"] == {"kind": "external", "name": "Outside fixture"}
        assert posts[0]["body"] == data["body"] and posts[0]["mentionThreadIds"] == []
        rejected = inbox / "rejected"
        assert (rejected.stat().st_mode & 0o777) == 0o700
        assert sorted(path.name.split("-")[-1] for path in rejected.iterdir()) == [
            "malformed.json", "oversized.json", "unknown.json",
        ]
        assert (inbox / "link.json").is_symlink() and outside.is_file()
        duplicate = drop("duplicate.json", **data)
        reply = drop("reply.json", **(data | {"clientMessageId": "external-002", "replyTo": posts[0]["id"],
                                              "author": "Another fixture\u202e", "body": "Explicit local reply."}))
        until(lambda: revision() == 2 and not duplicate.exists() and not reply.exists(), "exact external replay and reply", timeout=9)
        posts = history()
        assert len(posts) == 2 and posts[1]["replyTo"] == posts[0]["id"]
        assert posts[1]["sender"] == {"kind": "external", "name": "Another fixture"}
        bridge(port, "bot-chat:update-channel", OWNER, channel, {"postingPaused": True})
        paused = drop("paused.json", **(data | {"clientMessageId": "external-paused"}))
        until(lambda: not paused.exists(), "paused channel rejects an external message", timeout=9)
        assert revision() == 2 and len(history()) == 2
        assert any(path.name.endswith("-paused.json") for path in rejected.iterdir())


if __name__ == "__main__":
    parser = ArgumentParser(description=__doc__)
    parser.add_argument("--package", type=Path, required=True)
    args = parser.parse_args()
    with TemporaryDirectory(prefix="antimatter-bot-chat-inbox-") as scratch:
        verify(args.package.resolve(strict=True), Path(scratch))
    print("Private Bot Chat Inbox provenance, durable replay, bounded files, rejection, and paused channels passed.")
