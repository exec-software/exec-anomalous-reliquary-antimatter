#!/usr/bin/env python3
"""Exercise packaged manual Movie productions with an owner-scoped disposable profile."""

import argparse
import json
from pathlib import Path
import stat
import tempfile

from desktop_window_actions import reject
from elf_package import DEFAULT_PACKAGE, bridge, packaged_server, private_env

OWNER = "a237bd" * 8


def verify(bundle, root):
    profile = root / "profile"
    exchange = root / "exchange"
    exchange.mkdir(mode=0o700)
    authority = exchange / "window-authority"
    authority.write_text(OWNER)
    authority.chmod(0o600)
    env = private_env(root / "native") | {
        "ANTIMATTER_STATE_DIR": str(profile),
        "ANTIMATTER_FOLDER_EXCHANGE": str(exchange),
    }
    directory = profile / "universes/movie/productions"
    title = "A synthetic film"

    def movie(port, operation, *arguments):
        return bridge(port, f"movie:{operation}", OWNER, *arguments)

    with packaged_server(bundle, root, env, use_fixture_exchange=True) as port:
        reject(port, "movie:list", 403)
        reject(port, "movie:create", 403, "b" * 48, title)
        assert movie(port, "list") == []
        assert not directory.exists()
        initial = movie(port, "create", f"  {title}  ")
        production = initial["id"]
        assert initial == {
            "version": 1, "id": production, "title": title, "brief": "", "lookbook": "", "aspect": "16:9",
            "fps": 24, "notes": "", "createdAt": initial["createdAt"], "updatedAt": initial["createdAt"],
            "boards": [], "shots": [], "cut": [],
        }
        path = directory / f"{production}.json"
        assert stat.S_IMODE(directory.stat().st_mode) == 0o700
        assert stat.S_IMODE(path.stat().st_mode) == 0o600

        board_one = {"id": "dock", "title": "The dock", "summary": "A light across the water",
                     "author": {"kind": "generator", "name": "synthetic spoof"}, "at": "not a time"}
        film = movie(port, "edit", production, [
            {"op": "set", "patch": {"brief": "Before sunrise", "lookbook": "Blue hour", "fps": 30,
                                     "aspect": "4:3", "notes": "Keep the water quiet."}},
            {"op": "add-board", "board": board_one},
            {"op": "add-board", "board": {"id": "cabin", "title": "Cabin"}},
            {"op": "move-board", "id": "cabin", "before": "dock"},
            {"op": "update-board", "id": "dock", "patch": {"title": "Harbor", "at": "another time"}},
            {"op": "add-shot", "shot": {"id": "wide", "slug": "Wide shot", "boardId": "dock",
                                       "seconds": 4.25, "size": "wide"}},
            {"op": "add-shot", "shot": {"id": "insert", "slug": "Insert", "seconds": 3}},
            {"op": "cut-insert", "shotId": "wide", "before": None},
            {"op": "cut-insert", "shotId": "insert", "before": "wide"},
            {"op": "cut-insert", "shotId": "unknown", "before": None},
            {"op": "cut-insert", "shotId": "wide", "before": None},
            {"op": "cut-trim", "shotId": "wide", "from": 0.5, "to": 2.75},
        ])
        assert film["brief"] == "Before sunrise" and film["fps"] == 30
        assert [board["id"] for board in film["boards"]] == ["cabin", "dock"]
        assert film["boards"][1]["title"] == "Harbor" and film["boards"][1]["author"] == {"kind": "person"}
        assert film["boards"][1]["at"] != "another time"
        assert film["shots"][0]["boardId"] == "dock" and film["shots"][0]["takes"] == []
        assert film["cut"] == [{"shotId": "insert"}, {"shotId": "wide", "from": 0.5, "to": 2.75}], film
        assert movie(port, "list") == [{"id": production, "title": title, "shots": 2, "unrendered": 2,
                                          "seconds": 5.25, "updatedAt": film["updatedAt"]}]

        saved = path.read_bytes()
        reject(port, "movie:edit", 422, OWNER, production, [
            {"op": "set", "patch": {"title": "Should not be saved"}},
            {"op": "add-take", "shotId": "wide", "take": {"path": "outside.mov"}},
        ])
        reject(port, "movie:read", 422, OWNER, "..")
        assert path.read_bytes() == saved
        scratch = root / "outside.json"
        scratch.write_text("Outside private fixture")
        scratch.chmod(0o600)
        link = directory / "unowned.json"
        link.symlink_to(scratch)
        reject(port, "movie:read", 422, OWNER, "unowned")
        reject(port, "movie:remove", 422, OWNER, "unowned")
        assert scratch.read_text() == "Outside private fixture"

        first_layout = movie(port, "layout", {"documentId": production, "stageId": "cut",
                                               "regions": {"timeline": "bottom"}, "open": {"timeline": True}})
        assert first_layout["documentId"] == production
        settled = movie(port, "layout", {"regions": {"shots": "left"}, "sizes": {"bottom": 275}})
        assert settled["regions"] == {"timeline": "bottom", "shots": "left"}
        assert settled["stageId"] == "cut"

    with packaged_server(bundle, root, env, use_fixture_exchange=True) as port:
        assert movie(port, "read", production) == film
        assert movie(port, "layout") == settled
        edited = movie(port, "edit", production, [
            {"op": "remove-board", "id": "dock"},
            {"op": "update-shot", "id": "wide", "patch": {"intent": "Evening", "seconds": 9.5}},
            {"op": "remove-shot", "id": "insert"},
        ])
        assert "boardId" not in edited["shots"][0]
        assert edited["shots"][0]["intent"] == "Evening" and edited["shots"][0]["seconds"] == 9.5
        assert edited["cut"] == [{"shotId": "wide", "from": 0.5, "to": 2.75}]
        assert json.loads(path.read_bytes()) == edited
        assert movie(port, "remove", production) == []
        assert not path.exists()
        reject(port, "movie:edit", 422, OWNER, production, [{"op": "set", "patch": {"title": "No resurrection"}}])
        assert not path.exists()

        legacy = movie(port, "create", "Previous production")
        legacy_id = legacy["id"]
        at = legacy["createdAt"]
        takes = [{"id": f"take-{i}", "path": f"clip-{i}.mp4", "seconds": 4 + i, "width": 320, "height": 240,
                  "audio": False, "author": {"kind": "generator", "name": "Fixture"}, "at": at, "seed": i}
                 for i in range(2)]
        legacy["shots"] = [{"id": "legacy-shot", "slug": "Existing take", "intent": "", "prompt": "",
                            "seconds": 3, "author": {"kind": "person"}, "at": at, "takes": takes, "selectedTakeId": "take-0"}]
        legacy["cut"] = [{"shotId": "legacy-shot"}]
        (directory / f"{legacy_id}.json").write_text(json.dumps(legacy))
        selected = movie(port, "edit", legacy_id, [
            {"op": "select-take", "shotId": "legacy-shot", "takeId": "take-1"},
            {"op": "update-shot", "id": "legacy-shot", "patch": {"intent": "Local edit"}},
        ])
        assert selected["shots"][0]["takes"] == takes
        assert selected["shots"][0]["selectedTakeId"] == "take-1"
        assert movie(port, "list")[0]["seconds"] == 5
        removed = movie(port, "edit", legacy_id, [{"op": "remove-take", "shotId": "legacy-shot", "takeId": "take-1"}])
        assert removed["shots"][0]["takes"] == takes[:1]
        assert removed["shots"][0]["selectedTakeId"] == "take-0"
        assets = directory.parent / "assets"
        assets.mkdir(mode=0o700)
        owned = assets / legacy_id
        owned.mkdir(mode=0o700)
        (owned / "clip-0.mp4").write_bytes(b"private media fixture")
        assert movie(port, "remove", legacy_id) == []
        assert not owned.exists() and not (directory / f"{legacy_id}.json").exists()


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--package", type=Path, default=DEFAULT_PACKAGE)
    args = parser.parse_args()
    with tempfile.TemporaryDirectory(prefix="antimatter-movie-") as temporary:
        verify(args.package.resolve(), Path(temporary))
    print("Packaged Movie owner scope, manual editing, atomic batches, timeline, private layout, restart and removal passed.")


if __name__ == "__main__":
    main()
