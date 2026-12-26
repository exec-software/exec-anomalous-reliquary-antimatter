"""Verify native Connected chats grants and v55 note history in a private profile."""

from argparse import ArgumentParser
import json
from pathlib import Path
from tempfile import TemporaryDirectory

from agent_tasks import application
from elf_package import bridge
from image_preview import choose
from movie_media import private_dir, put_private
from movie_workbench import OWNER
from workspace_bridge import create_threads


def verify(bundle, room):
    profile = private_dir(room / "profile")
    shared = private_dir(room / "shared")
    private = private_dir(room / "another-project")
    journal = profile / "chat-coordination.json"
    with application(bundle, room / "server", profile) as (port, _):
        create_threads(port, "primary", "peer", "other")
        bridge(port, "chat-coordination:state", "f" * 48, "primary", status=403)
        assert bridge(port, "chat-coordination:state", OWNER, "primary") == {
            "threadId": "primary", "workspace": None, "peers": [], "messages": [],
        }
        exchange = room / "server/exchange"
        for thread, folder in (("primary", shared), ("peer", shared), ("other", private)):
            choose(port, exchange, thread, folder)
        state = bridge(port, "chat-coordination:state", OWNER, "primary")
        assert state["peers"] == [{"id": "peer", "title": "peer", "directory": str(shared), "connected": False, "running": False}]
        bridge(port, "chat-coordination:connect", OWNER, "primary", "other", status=422)
        assert not journal.exists()
        live = bridge(port, "chat-coordination:connect", OWNER, "primary", "peer")
        peer = live["peers"][0]
        assert peer["connected"] and peer["linkId"]
        counterpart = bridge(port, "chat-coordination:state", OWNER, "peer")["peers"][0]
        assert counterpart["connected"] and counterpart["linkId"] == peer["linkId"]
        assert bridge(port, "chat-coordination:connect", OWNER, "peer", "primary")["peers"][0]["linkId"] == peer["linkId"]
        assert journal.stat().st_mode & 0o777 == 0o600

        stored = json.loads(journal.read_text())
        original = stored["links"][0]
        assert original["threadIds"] == ["peer", "primary"] and original["workspace"] == str(shared)
        # A v55 file has notes and link IDs without NIL workspace-grant metadata.
        original.pop("firstGrant")
        original.pop("secondGrant")
        note = {
            "id": "legacy-note", "sourceThreadId": "primary", "targetThreadId": "peer", "sourceTitle": "primary",
            "targetTitle": "peer", "sourceRunId": "legacy-run", "body": "Private project note.", "createdAt": 1700000000000,
            "status": "queued", "linkId": peer["linkId"], "clientMessageId": "old-tool-occurrence", "leaseRunId": "old-claim",
        }
        stored["messages"] = [note, note | {"id": "move-note", "clientMessageId": "old-other-occurrence"}]
        put_private(journal, json.dumps(stored).encode())
        state = bridge(port, "chat-coordination:state", OWNER, "peer")
        assert len(state["messages"]) == 2
        assert all("clientMessageId" not in entry and "leaseRunId" not in entry and "linkId" not in entry for entry in state["messages"])
        bridge(port, "chat-coordination:dismiss", OWNER, "primary", "legacy-note", status=422)
        state = bridge(port, "chat-coordination:dismiss", OWNER, "peer", "legacy-note")
        assert state["messages"][0]["status"] == "dismissed"
        assert "leaseRunId" not in json.loads(journal.read_text())["messages"][0]

        # A link cannot become valid again when the same real folder is selected later.
        choose(port, exchange, "peer", private)
        choose(port, exchange, "peer", shared)
        state = bridge(port, "chat-coordination:state", OWNER, "primary")
        assert not state["peers"][0]["connected"] and state["messages"][1]["status"] == "dismissed"
        fresh = bridge(port, "chat-coordination:connect", OWNER, "primary", "peer")["peers"][0]
        assert fresh["connected"] and fresh["linkId"] != peer["linkId"]
    with application(bundle, room / "restart", profile) as (port, _):
        assert bridge(port, "chat-coordination:state", OWNER, "peer")["peers"][0]["linkId"] == fresh["linkId"]
        assert not bridge(port, "chat-coordination:disconnect", OWNER, "peer", "primary")["peers"][0]["connected"]
        broken = b'{"version":1,"unreadable":'
        put_private(journal, broken)
        bridge(port, "chat-coordination:state", OWNER, "peer", status=422)
        assert journal.read_bytes() == broken and bridge(port, "conversations:load")["threads"]
        for broken in (
            {"version": 1, "links": [{"id": "unreadable"}], "messages": []},
            {"version": 1, "links": [], "messages": [note, note]},
            {"version": 1, "links": [], "messages": [note | {"body": "a\0b"}]},
        ):
            encoded = json.dumps(broken).encode()
            put_private(journal, encoded)
            bridge(port, "chat-coordination:state", OWNER, "peer", status=422)
            assert journal.read_bytes() == encoded


if __name__ == "__main__":
    parser = ArgumentParser(description=__doc__)
    parser.add_argument("--package", type=lambda value: Path(value).resolve(strict=True), required=True)
    args = parser.parse_args()
    with TemporaryDirectory(prefix="am-connected-chats-") as scratch:
        verify(args.package, Path(scratch))
    print("Native private chat grants, v55 note projections, revocation, restart, and unreadable state passed.")
