#!/usr/bin/env python3
"""Verify the Movie model tools with a private desktop authority and synthetic provider."""

import argparse
from pathlib import Path
import tempfile

from elf_package import DEFAULT_PACKAGE, bridge, packaged_server, private_env
from local_chat import MODEL, add_source
from memory_tools import TOOLS, Turn, call, names, provider, tool_results
from movie_media import OTHER, PRODUCTION, SHOT, TAKE, private_dir, put_private, seeded_movie
from movie_workbench import OWNER
from whiteboard_tools import BOARD_TOOLS
from workspace_bridge import create_threads


MOVIE_TOOLS = {"movie_read", "movie_set_brief", "movie_add_beat", "movie_add_shot", "movie_update_shot",
               "movie_remove_shot", "movie_order_cut", "movie_select_take"}


def run(bundle, room):
    profile, _, _, original, _ = seeded_movie(room, b"Only private Movie metadata is used here." * 130)
    exchange = private_dir(room / "exchange")
    put_private(exchange / "window-authority", OWNER.encode())
    env = private_env(room / "runtime") | {
        "ANTIMATTER_STATE_DIR": str(profile), "ANTIMATTER_FOLDER_EXCHANGE": str(exchange),
    }
    scenarios = {
        "unselected": [],
        "without-authority": [[call("read", "movie_read")]],
        "read": [[call("read", "movie_read"), call("forced", "movie_remove_shot", id=SHOT)]],
        "brief": [[call("brief", "movie_set_brief", title="A trusted production", brief="Open on the harbor", look="Blue hour")]],
        "beat": [[call("beat", "movie_add_beat", title="Harbor", summary="Dawn arrives.")]],
        "update": [[call("update", "movie_update_shot", id=SHOT, prompt="New creative prompt", size="WIDE", seconds=2.5)]],
        "slug": [[call("select", "movie_select_take", shot=SHOT, take="")]],
        "restore": [[call("select", "movie_select_take", shot=SHOT, take=TAKE)]],
        "wrong-take": [[call("select", "movie_select_take", shot=SHOT, take="not-a-take")]],
        "spoof": [[call("create", "movie_add_shot", slug="Injected", productionId=OTHER)]],
        "decline": [[call("remove", "movie_remove_shot", id=SHOT)]],
        "switch": [[call("brief", "movie_set_brief", title="Must never land on either file")]],
        "deleted": [[call("brief", "movie_set_brief", title="Must never recreate a file")]],
    }

    def service():
        return packaged_server(bundle, room, env, use_fixture_exchange=True)

    def operation(port, name, *arguments):
        return bridge(port, "movie:" + name, OWNER, *arguments)

    with provider(scenarios) as (url, requests), service() as port:
        create_threads(port, "primary", "full")
        loaded = bridge(port, "conversations:load")
        next(thread for thread in loaded["threads"] if thread["id"] == "full")["accessMode"] = "full"
        bridge(port, "conversations:save", loaded)
        bridge(port, "whiteboard:set-enabled", True)
        source = add_source(port, url, MODEL)

        def model_turn(name, approval=None, **kwargs):
            turn = Turn(port, source, name, owner=OWNER, **kwargs)
            if approval:
                activity = turn.approval(approval)
                assert activity["serverName"] == "Movie" and activity["tier"] == "write"
                assert turn.invoke("tools:approve", activity["approvalId"], True)
            turn.finish()
            return turn

        model_turn("unselected")
        assert names(requests["unselected"][0]) == TOOLS | BOARD_TOOLS
        operation(port, "layout", {"documentId": PRODUCTION})
        unrelated = operation(port, "read", OTHER)

        turn = Turn(port, source, "without-authority")
        turn.finish()
        assert names(requests["without-authority"][0]) == TOOLS | BOARD_TOOLS
        assert [event["status"] for event in turn.activities()] == ["denied"]
        turn = model_turn("read", mode="read")
        assert names(requests["read"][0]) == {"recall", "whiteboard_read", "movie_read"}
        assert [event["status"] for event in turn.activities()] == ["running", "done", "denied"]
        readout = tool_results(requests["read"][-1])[0]["content"]
        assert SHOT in readout and TAKE in readout and "renders/clip.webm" not in readout
        assert operation(port, "read", PRODUCTION) == original

        turn = model_turn("brief", "movie_set_brief", mode="full")
        assert names(requests["brief"][0]) == TOOLS | BOARD_TOOLS | MOVIE_TOOLS
        assert {event["content"] for event in turn.events if event["kind"] == "movie-changed"} == {PRODUCTION}
        film = operation(port, "read", PRODUCTION)
        assert film["title"] == "A trusted production" and film["brief"] == "Open on the harbor" and film["lookbook"] == "Blue hour"
        model_turn("beat", "movie_add_beat")
        beat = operation(port, "read", PRODUCTION)["boards"][0]
        assert beat["title"] == "Harbor" and beat["author"] == {"kind": "model", "name": MODEL}

        scenarios["add-shot"] = [[call("add", "movie_add_shot", slug="A new shot", beat=beat["id"], before=SHOT, seconds=1.75)]]
        turn = model_turn("add-shot", thread="full", mode="full")
        assert [event["status"] for event in turn.activities()] == ["running", "done"]
        film = operation(port, "read", PRODUCTION)
        added = film["shots"][0]
        assert added["slug"] == "A new shot" and added["seconds"] == 1.75 and added["boardId"] == beat["id"]
        assert added["takes"] == [] and added["author"] == {"kind": "model", "name": MODEL}
        assert film["cut"] == [{"shotId": added["id"]}, {"shotId": SHOT}]
        scenarios["outside-cut"] = [[call("add", "movie_add_shot", slug="An alternate", in_cut=False)]]
        model_turn("outside-cut", "movie_add_shot")
        film = operation(port, "read", PRODUCTION)
        alternate = film["shots"][-1]
        assert alternate["slug"] == "An alternate" and len(film["cut"]) == 2 and alternate["seconds"] == 4
        assert film["shots"][1] == original["shots"][0]

        model_turn("update", "movie_update_shot")
        modified = operation(port, "read", PRODUCTION)["shots"][1]
        assert modified["size"] == "wide" and modified["seconds"] == 2.5 and modified["prompt"] == "New creative prompt"
        assert modified["takes"] == original["shots"][0]["takes"]
        order = [SHOT, SHOT]
        scenarios["order"] = [[call("order", "movie_order_cut", shots=order)]]
        model_turn("order", "movie_order_cut")
        film = operation(port, "read", PRODUCTION)
        assert film["cut"] == [{"shotId": SHOT}] and len(film["shots"]) == 3
        scenarios["bad-order"] = [[call("order", "movie_order_cut", shots=[added["id"], "missing"])]]
        failed = model_turn("bad-order", "movie_order_cut")
        assert failed.activities()[-1]["status"] == "failed" and operation(port, "read", PRODUCTION) == film
        model_turn("slug", "movie_select_take")
        assert "selectedTakeId" not in operation(port, "read", PRODUCTION)["shots"][1]
        model_turn("restore", "movie_select_take")
        assert operation(port, "read", PRODUCTION)["shots"][1] == modified
        failed = model_turn("wrong-take", "movie_select_take")
        assert failed.activities()[-1]["status"] == "failed"

        turn = Turn(port, source, "decline", owner=OWNER)
        assert turn.invoke("tools:approve", turn.approval("movie_remove_shot")["approvalId"], False)
        turn.finish()
        assert turn.activities()[-1]["status"] == "denied"
        scenarios["remove"] = [[call("remove", "movie_remove_shot", id=alternate["id"])]]
        model_turn("remove", "movie_remove_shot")
        retained = operation(port, "read", PRODUCTION)
        assert retained["cut"] == [{"shotId": SHOT}] and [shot["id"] for shot in retained["shots"]] == [added["id"], SHOT]
        failed = model_turn("spoof")
        assert failed.activities()[-1]["status"] == "failed"
        turn = Turn(port, source, "switch", owner=OWNER)
        approval = turn.approval("movie_set_brief")
        operation(port, "layout", {"documentId": OTHER})
        assert turn.invoke("tools:approve", approval["approvalId"], True)
        turn.finish()
        assert "changed" in turn.activities()[-1]["result"] and "movie_read" not in names(requests["switch"][-1])
        assert operation(port, "read", PRODUCTION) == retained and operation(port, "read", OTHER) == unrelated

        selected = operation(port, "create", "Disposable production")
        operation(port, "layout", {"documentId": selected["id"]})
        turn = Turn(port, source, "deleted", owner=OWNER)
        approval = turn.approval("movie_set_brief")
        operation(port, "remove", selected["id"])
        assert turn.invoke("tools:approve", approval["approvalId"], True)
        turn.finish()
        assert turn.activities()[-1]["status"] == "failed"
        assert not (profile / "universes/movie/productions" / (selected["id"] + ".json")).exists()

    with service() as port:
        assert operation(port, "read", PRODUCTION) == retained and operation(port, "read", OTHER) == unrelated


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--package", type=Path, default=DEFAULT_PACKAGE)
    options = parser.parse_args()
    with tempfile.TemporaryDirectory(prefix="antimatter-movie-tools-") as temporary:
        run(options.package.resolve(), Path(temporary))
    print("Movie model tools verified authority, approval, production scope, author, cut, takes, refresh, and restart.")
