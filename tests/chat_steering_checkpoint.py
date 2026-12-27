#!/usr/bin/env python3
"""Verify typed steering queue ownership after a failed checkpoint or Stop."""

from argparse import ArgumentParser
from pathlib import Path
from tempfile import TemporaryDirectory
import json

from agent_tasks import application
from chat_partial_recovery import stored_thread
from chat_steering import Reply, Turn, fixture
from chat_steering_history import follow, read_history, wire
from desktop_window_actions import until
from elf_package import bridge
from local_chat import MODEL, add_source
from movie_media import private_dir
from movie_workbench import OWNER
from workspace_bridge import create_threads


def start(port, url):
    source = add_source(port, url, MODEL)
    create_threads(port, "primary")
    assert bridge(port, "chat:renderer-ready", OWNER, "page")
    return source


def receipts(port):
    return stored_thread(port)["messages"][-1]["meta"]["typedGuidance"]


def verify(bundle, room):
    first = "Keep the accepted instruction."
    rejected = "Reject this replacement."
    stopped = "Never replay this pending instruction."
    plans = {
        "Checkpoint": [Reply("Working."), Reply.ready("Done.")],
        "Stop": [Reply("Partial."), Reply.ready("Context checked.")],
    }
    with fixture(plans, hold_timeout=45) as (url, seen):
        profile = private_dir(room / "checkpoint-profile")
        with application(bundle, room / "initial", profile) as (port, _):
            turn = Turn(port, start(port, url), "Checkpoint", tools=False)
            turn.partial("Working.")
            assert turn.invoke("chat:steer", first, False)
            pending, = receipts(port)
            assert pending["text"] == first and pending["status"] == "queued"

            # Make only this disposable snapshot unavailable while the stream is
            # held. A directory at its path also fails for privileged test runs.
            snapshot = profile / "conversations.json"
            parked = snapshot.rename(profile / "parked.json")
            snapshot.mkdir(mode=0o700)
            try:
                assert turn.invoke("chat:steer", rejected, True) is False
                # A failed explicit cancellation must leave the accepted note
                # queued, even when its caller still has the correct identity.
                assert turn.invoke("chat:steer-cancel", pending["id"]) is False
            finally:
                snapshot.rmdir()
                parked.rename(snapshot)
            assert turn.poll() == "running" and receipts(port) == [pending]
            assert list(map(json.loads, turn.events_of("typed-guidance"))) == [[pending]]
            assert len(seen["Checkpoint"]) == 1 and read_history(profile) == {}
            plans["Checkpoint"][0].release.set()
            turn.finish("Working.\n\nDone.", first)
            assert receipts(port) == [{**pending, "status": "delivered"}]
            assert wire(seen["Checkpoint"][1]) == [("user", "Checkpoint"), ("assistant", "Working."), ("user", first)]
            assert rejected not in json.dumps(seen["Checkpoint"])
            assert rejected not in read_history(profile)["checkpoint"][0].read_text()

        profile = private_dir(room / "stop-profile")
        with application(bundle, room / "stopping", profile) as (port, _):
            source = start(port, url)
            turn = Turn(port, source, "Stop", tools=False)
            turn.partial("Partial.")
            assert turn.invoke("chat:steer", stopped, False)
            pending, = receipts(port)
            assert pending["text"] == stopped and pending["status"] == "queued"
            assert turn.invoke("chat:cancel")
            until(lambda: turn.poll() == "cancelled", "Stop with a pending correction")
            plans["Stop"][0].release.set()
            final = {**pending, "status": "undelivered"}
            assert list(map(json.loads, turn.events_of("typed-guidance"))) == [[pending], [final]]
            assert receipts(port) == [final] and not turn.events_of("steered")
            assert len(seen["Stop"]) == 1 and read_history(profile) == {}

        with application(bundle, room / "reopened", profile) as (port, _):
            assert bridge(port, "chat:renderer-ready", OWNER, "page")
            assert receipts(port) == [final] and read_history(profile) == {}
            follow(port, source, "After restart", "follow")
            assert wire(seen["Stop"][1]) == [("user", "Stop"), ("assistant", "Partial."), ("user", "After restart")]
            assert stopped not in json.dumps(seen["Stop"]) and read_history(profile) == {}


if __name__ == "__main__":
    parser = ArgumentParser(description=__doc__)
    parser.add_argument("--package", type=Path, required=True)
    args = parser.parse_args()
    with TemporaryDirectory(prefix="antimatter-steering-checkpoint-") as folder:
        verify(args.package.resolve(strict=True), Path(folder))
    print("ELF Chat kept the accepted note after checkpoint failure and never replayed a pending note after Stop.")
