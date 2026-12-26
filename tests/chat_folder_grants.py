#!/usr/bin/env python3
"""Verify session folder grants against the trusted native Chat bridge."""

from argparse import ArgumentParser
import json
from pathlib import Path
from tempfile import TemporaryDirectory

from agent_tasks import application
from chat_turn_budget import OWNER, PAGE, start
from elf_package import bridge
from image_preview import choose
from local_chat import MODEL, add_source
from memory_tools import call, names, provider, tool_results
from movie_media import private_dir, put_private
from workspace_bridge import create_threads

GRANTS = "tool-grants:"
REQUEST = "request_folder_access"
NOTE = "Selected outside file."
PRIVATE = "Unselected outside file."
EMPTY = {"roots": [], "outsideEnabled": False}


def verify(package, room):
    profile = private_dir(room / "profile")
    workspace = private_dir(room / "workspace")
    shared = private_dir(room / "shared")
    other = private_dir(room / "other")
    (profile / "private.txt").write_text("Antimatter private data.")
    moved = private_dir(room / "will-move")
    (shared / "read.txt").write_text(NOTE)
    (other / "private.txt").write_text(PRIVATE)
    (shared / "symbolic.txt").symlink_to(other / "private.txt")
    (other / "profile-link").symlink_to(profile, target_is_directory=True)
    outside = str(shared / "read.txt")
    target = shared / "new.txt"
    request = lambda key, path: call(key, REQUEST, path=str(path), reason="Fixture needs this folder.")
    read = lambda key, path: call(key, "read_file", path=str(path))
    plans = {
        "before-grant": [[read("before", outside)]],
        "read-after-picker": [[read("selected", outside), read("unselected", other / "private.txt"),
                               read("link", shared / "symbolic.txt"), read("traverse", shared / ".." / "other" / "private.txt")]],
        "after-revocation": [[read("after-revocation", outside)]],
        "approve-grant": [[request("approve", shared)], [read("read-approved", outside)]],
        "deny-grant": [[request("deny", other)]],
        "reject-profile": [[request("private-profile", profile)]],
        "reject-moved": [[request("moved", moved)]],
        "approved-write": [[call("write", "write_file", path=str(target), content="Chosen contents.")]],
        "revoked-write": [[call("revoked-write", "write_file", path=str(target), content="This must never publish.")]],
        "replacement-read": [[read("replacement", outside)]],
        "untethered-call": [],
        "outside-enabled": [[read("other", other / "private.txt"), read("profile", profile / "private.txt"),
                             read("private-link", other / "profile-link" / "private.txt")]],
        "outside-write": [[call("outside-write", "write_file", path=str(other / "new" / "out.txt"), content="Permitted file contents.")]],
        "outside-disabled": [[read("outside-disabled", other / "private.txt")]],
    }

    with provider(plans, first_user=True) as (url, seen), application(package, room / "server", profile) as (port, _):
        exchange = room / "server/exchange"
        source = add_source(port, url, MODEL)
        create_threads(port, "primary")
        choose(port, exchange, "primary", workspace)
        stored = bridge(port, "conversations:load")
        stored["threads"][0]["accessMode"] = "full"
        bridge(port, "conversations:save", stored)
        assert bridge(port, "chat:renderer-ready", OWNER, PAGE)
        assert bridge(port, GRANTS + "state", OWNER) == EMPTY
        bridge(port, GRANTS + "state", status=403)
        bridge(port, GRANTS + "choose", "f" * 48, status=403)

        def selected(folder, *, bogus_identity=False, status=200):
            receipt = bridge(port, GRANTS + "choose", OWNER)
            assert bridge(port, GRANTS + "poll", OWNER, receipt) == {"done": False, "root": None}
            stat = folder.stat()
            put_private(exchange / "folder-reply", json.dumps({
                "id": receipt, "kind": "verified-directory", "path": str(folder),
                "identity": f"{stat.st_dev}:{stat.st_ino + bogus_identity}",
            }).encode())
            return bridge(port, GRANTS + "poll", OWNER, receipt, status=status)

        def done(prompt, **options):
            turn = start(port, source, prompt, **options)
            turn.finish()
            return tool_results(seen[prompt][-1])

        def decide(turn, key, allowed):
            pending = turn.approval(key)
            assert pending["awaitingApproval"] is True
            if key == REQUEST:
                assert pending["caution"], pending
            args = [turn.token["id"], turn.token["receipt"], pending["approvalId"], allowed]
            assert not bridge(port, "tools:approve", *args)
            assert not bridge(port, "tools:approve", *args, OWNER, "not-the-current-page")
            assert bridge(port, "tools:approve", *args, OWNER, PAGE)
            assert not bridge(port, "tools:approve", *args, OWNER, PAGE)
            return pending

        assert NOTE not in json.dumps(done("before-grant"))
        selected(shared, bogus_identity=True, status=422)
        selected(profile, status=422)
        selected(room, status=422)
        result = selected(shared)
        assert result["done"] and result["root"]["roots"][0]["path"] == str(shared)
        assert "identity" not in result["root"]["roots"][0]
        results = done("read-after-picker")
        assert results[0]["content"] == NOTE
        assert PRIVATE not in json.dumps(results)
        assert bridge(port, GRANTS + "revoke", OWNER, str(shared)) == EMPTY
        assert NOTE not in json.dumps(done("after-revocation"))

        assert "private directories" in json.dumps(done("reject-profile", mode="full"))
        denied = start(port, source, "deny-grant", mode="full")
        decide(denied, REQUEST, False)
        denied.finish()
        assert bridge(port, GRANTS + "state", OWNER) == EMPTY
        allowed = start(port, source, "approve-grant", mode="read")
        pending = decide(allowed, REQUEST, True)
        assert json.loads(pending["args"]) == {"path": str(shared), "reason": "Fixture needs this folder."}
        allowed.finish()
        assert REQUEST in names(seen["approve-grant"][0])
        assert any(event["kind"] == "folder-grants-changed" for event in allowed.events)
        assert tool_results(seen["approve-grant"][-1])[-1]["content"] == NOTE

        relocated = start(port, source, "reject-moved", mode="full")
        relocated.approval(REQUEST)
        moved.rename(room / "retired")
        moved.mkdir(mode=0o700)
        decide(relocated, REQUEST, True)
        relocated.finish()
        assert "changed on disk" in json.dumps(tool_results(seen["reject-moved"][-1]))

        writing = start(port, source, "approved-write", mode="ask")
        decide(writing, "write_file", True)
        writing.finish()
        assert target.read_text() == "Chosen contents."
        revoked = start(port, source, "revoked-write", mode="ask")
        pending = revoked.approval("write_file")
        assert bridge(port, GRANTS + "revoke-all", OWNER) == EMPTY
        bridge(port, "tools:approve", revoked.token["id"], revoked.token["receipt"], pending["approvalId"], True, OWNER, PAGE)
        revoked.finish()
        assert target.read_text() == "Chosen contents."
        assert "expired" in json.dumps(tool_results(seen["revoked-write"][-1]))

        selected(shared)
        shared.rename(room / "old-shared")
        shared.mkdir(mode=0o700)
        (shared / "read.txt").write_text(PRIVATE)
        assert PRIVATE not in json.dumps(done("replacement-read"))
        bridge(port, GRANTS + "outside", OWNER, "other-page", True, status=403)
        assert bridge(port, GRANTS + "outside", OWNER, PAGE, True)["outsideEnabled"]
        results = done("outside-enabled")
        assert results[0]["content"] == PRIVATE
        assert "Antimatter private data." not in json.dumps(results)
        done("untethered-call", page=False)
        assert REQUEST not in names(seen["untethered-call"][0])
        pending_write = start(port, source, "outside-write", mode="ask")
        pending = pending_write.approval("write_file")
        assert not bridge(port, GRANTS + "outside", OWNER, PAGE, False)["outsideEnabled"]
        assert bridge(port, GRANTS + "outside", OWNER, PAGE, True)["outsideEnabled"]
        bridge(port, "tools:approve", pending_write.token["id"], pending_write.token["receipt"], pending["approvalId"], True, OWNER, PAGE)
        pending_write.finish()
        assert not (other / "new").exists()
        assert "expired" in json.dumps(tool_results(seen["outside-write"][-1]))
        assert bridge(port, GRANTS + "revoke-all", OWNER) == EMPTY
        assert PRIVATE not in json.dumps(done("outside-disabled"))
        selected(other)
        assert bridge(port, GRANTS + "outside", OWNER, PAGE, True)["outsideEnabled"]
    with application(package, room / "restart", profile) as (port, _):
        assert bridge(port, GRANTS + "state", OWNER) == EMPTY


if __name__ == "__main__":
    parser = ArgumentParser(description=__doc__)
    parser.add_argument("--package", type=lambda value: Path(value).resolve(strict=True), required=True)
    with TemporaryDirectory(prefix="am-session-folders-") as temporary:
        verify(parser.parse_args().package, Path(temporary))
    print("Native Chat verified session folder selection, model approval, confined file access, revocation, and restart.")
