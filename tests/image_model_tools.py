#!/usr/bin/env python3
"""Verify the packaged Image model tools with an isolated desktop and provider."""

import argparse
import json
from pathlib import Path
import tempfile

from audio_model_tools import AUDIO_TOOLS
from desktop_audio_workbench import session
from elf_package import DEFAULT_PACKAGE, bridge, packaged_server, private_env
from image_workbench import canvas
from local_chat import MODEL, add_source
from memory_tools import TOOLS, Turn, call, names, provider, tool_results
from movie_media import private_dir, put_private
from movie_tools import MOVIE_TOOLS
from movie_workbench import OWNER
from whiteboard_tools import BOARD_TOOLS
from workspace_bridge import create_threads


IMAGE_TOOLS = {"image_editor_read", "image_editor_edit", "image_editor_history"}


def run(bundle, room):
    profile = room / "profile"
    exchange = private_dir(room / "exchange")
    put_private(exchange / "window-authority", OWNER.encode())
    env = private_env(room / "runtime") | {
        "ANTIMATTER_STATE_DIR": str(profile), "ANTIMATTER_FOLDER_EXCHANGE": str(exchange),
    }
    initial = canvas()
    identity = initial["id"]
    alternate = "another-image"
    source_paint = initial["layers"][0]
    layers_base = {key: value for key, value in source_paint.items() if key not in {"sourceWidth", "sourceHeight", "strokes"}}
    text = layers_base | {"id": "caption", "kind": "text", "name": "Caption", "text": "λ" * 350,
                          "fontFamily": "sans-serif", "fontSize": 12, "fontWeight": "normal", "color": "#123456", "align": "left"}
    shape = layers_base | {"id": "shape", "kind": "shape", "name": "Shape", "shape": "ellipse",
                           "fill": "#ABCDEF", "stroke": "#000000", "strokeWidth": 2, "rotation": 15}
    brush = {"id": "new-stroke", "tool": "brush", "color": "#AB12CD", "size": 7,
             "opacity": .75, "points": [{"x": 10, "y": 22, "pressure": .5}, {"x": 11, "y": 25}]}
    initial |= {"layers": [source_paint, text], "privateField": "/synthetic/profile/never-send"}

    scenarios = {
        "unselected": [],
        "without-authority": [[call("read", "image_editor_read")]],
        "read": [[call("read", "image_editor_read", limit=1), call("forced", "image_editor_edit", expectedDocumentId=identity, revision=0,
                                                                 edits=[{"op": "set-document", "title": "Wrong"}])]],
        "second-page": [[call("page", "image_editor_read", offset=1)]],
        "bad-page": [[call("bad", "image_editor_read", offset=-1)]],
        "unknown-tool": [[call("other", "image_editor_generation_status")]],
        "missing-current": [[call("bad", "image_editor_history", revision=0, direction="undo")]],
        "all-tools": [],
    }

    def service():
        return packaged_server(bundle, room, env, use_fixture_exchange=True)

    def image(port, name, *arguments):
        return bridge(port, "image-editor:" + name, *arguments, timeout=30)

    with provider(scenarios) as (url, requests), service() as port:
        provider_config = add_source(port, url, MODEL)
        create_threads(port, "primary", "full")
        stored = bridge(port, "conversations:load")
        next(item for item in stored["threads"] if item["id"] == "full")["accessMode"] = "full"
        bridge(port, "conversations:save", stored)
        image(port, "create", identity, initial)
        unrelated = image(port, "create", alternate, canvas() | {"id": alternate})
        path = profile / "image-documents" / (identity + ".json")

        def perform(name, operation=None, *, thread="primary", mode="ask", approved=True):
            turn = Turn(port, provider_config, name, owner=OWNER, thread=thread, mode=mode)
            if operation:
                pending = turn.approval(operation)
                assert pending["serverName"] == "Image" and pending["tier"] == "write"
                assert turn.invoke("tools:approve", pending["approvalId"], approved)
            turn.finish()
            return turn

        def mutate(name, revision, edits, doc=identity, **options):
            scenarios[name] = [[call(name, "image_editor_edit", expectedDocumentId=doc, revision=revision, edits=edits)]]
            return perform(name, "image_editor_edit" if options.get("mode") != "full" else None, **options)

        perform("unselected")
        assert names(requests["unselected"][0]) == TOOLS
        image(port, "layout", {"documentId": identity})
        without = Turn(port, provider_config, "without-authority")
        without.finish()
        assert names(requests["without-authority"][0]) == TOOLS and without.activities()[-1]["status"] == "denied"
        readonly = perform("read", mode="read")
        assert names(requests["read"][0]) == {"recall", "image_editor_read"}
        assert [row["status"] for row in readonly.activities()] == ["running", "done", "denied"]
        first = json.loads(tool_results(requests["read"][-1])[0]["content"])
        assert first["totalLayerCount"] == 2 and first["nextOffset"] == 1
        assert first["document"]["layers"][0]["strokeCount"] == 1 and "strokes" not in first["document"]["layers"][0]
        assert "synthetic/profile" not in json.dumps(first)
        perform("second-page")
        page = json.loads(tool_results(requests["second-page"][-1])[0]["content"])
        preview = page["document"]["layers"][0]
        assert preview["text"] == "λ" * 320 and preview["textLength"] == 350 and preview["textTruncated"]
        assert page["offset"] == 1 and page["nextOffset"] is None
        for rejected in ("bad-page", "unknown-tool", "missing-current"):
            assert perform(rejected).activities()[-1]["status"] == "failed"

        before = path.read_bytes()
        fail = mutate("locked-batch", 0, [
            {"op": "set-document", "title": "Never written"},
            {"op": "update-layer", "layerId": "paint", "patch": {"locked": True}},
            {"op": "add-stroke", "layerId": "paint", "stroke": brush},
        ])
        assert "Unlock" in fail.activities()[-1]["result"] and path.read_bytes() == before
        raster = layers_base | {"id": "forged", "kind": "raster", "sourceWidth": 320, "sourceHeight": 240,
                               "assetId": "asset-" + "a" * 64 + ".png"}
        fail = mutate("unowned", 0, [{"op": "add-layer", "layer": raster}])
        assert "file chooser" in fail.activities()[-1]["result"] and path.read_bytes() == before

        turn = mutate("compose", 0, [
            {"op": "set-document", "title": "A model composition", "background": "#DDBBCC"},
            {"op": "add-layer", "layer": shape, "beforeId": "caption"},
            {"op": "add-stroke", "layerId": "paint", "stroke": brush},
            {"op": "update-layer", "layerId": "caption", "patch": {"name": "Revised Caption"}},
            {"op": "reorder-layer", "layerId": "shape", "beforeId": None},
            {"op": "crop", "x": 20, "y": 12, "width": 200, "height": 160},
            {"op": "resize", "width": 400, "height": 320},
            {"op": "canvas-size", "width": 410, "height": 330},
        ])
        assert names(requests["compose"][0]) == TOOLS | IMAGE_TOOLS
        assert {event["content"] for event in turn.events if event["kind"] == "image-changed"} == {identity}
        edited = image(port, "read", identity)
        doc = edited["document"]
        assert (doc["title"], doc["background"], doc["width"], doc["height"], doc["revision"]) == (
            "A model composition", "#ddbbcc", 410, 330, 1)
        assert [item["id"] for item in doc["layers"]] == ["paint", "caption", "shape"]
        paint, caption, drawn = doc["layers"]
        assert (paint["x"], paint["y"], paint["width"], paint["height"], paint["sourceWidth"], paint["sourceHeight"]) == (-40, -24, 640, 480, 320, 240)
        assert paint["strokes"][-1] == brush | {"color": "#ab12cd"}
        assert caption["fontSize"] == 24 and caption["text"] == text["text"]
        assert drawn["strokeWidth"] == 4 and drawn["fill"] == "#abcdef" and drawn["rotation"] == 15
        fail = mutate("ratio", 1, [{"op": "resize", "width": 420, "height": 330}])
        assert "aspect ratio" in fail.activities()[-1]["result"]
        assert mutate("stale", 0, [{"op": "clear-layer", "layerId": "paint"}]).activities()[-1]["status"] == "failed"
        assert mutate("decline", 1, [{"op": "remove-layer", "layerId": "shape"}], approved=False).activities()[-1]["status"] == "denied"
        assert image(port, "read", identity) == edited

        locked = image(port, "commit", identity, 1, doc | {
            "revision": 2, "layers": [paint | {"locked": True}, caption, drawn],
        })
        fail = mutate("locked-paint", 2, [{"op": "clear-layer", "layerId": "paint"}])
        assert "Unlock" in fail.activities()[-1]["result"] and image(port, "read", identity) == locked
        fail = mutate("locked-transform", 2, [{"op": "update-layer", "layerId": "paint",
                                               "patch": {"locked": False, "x": 123}}])
        assert "Unlock" in fail.activities()[-1]["result"] and image(port, "read", identity) == locked
        turn = mutate("clean", 2, [{"op": "update-layer", "layerId": "paint", "patch": {"locked": False, "visible": False}},
                                   {"op": "clear-layer", "layerId": "paint"},
                                   {"op": "remove-layer", "layerId": "shape"}], thread="full", mode="full")
        assert [row["status"] for row in turn.activities()] == ["running", "done"]
        clean = image(port, "read", identity)
        assert clean["document"]["layers"] == [paint | {"visible": False, "strokes": []}, caption]
        scenarios["undo"] = [[call("undo", "image_editor_history", expectedDocumentId=identity, revision=3, direction="undo")]]
        perform("undo", "image_editor_history")
        undo = image(port, "read", identity)
        assert undo["canRedo"] and undo["document"]["revision"] == 4 and undo["document"]["layers"] == locked["document"]["layers"]
        scenarios["redo"] = [[call("redo", "image_editor_history", expectedDocumentId=identity, revision=4, direction="redo")]]
        perform("redo", "image_editor_history")
        retained = image(port, "read", identity)
        assert retained["document"]["layers"] == clean["document"]["layers"] and retained["document"]["revision"] == 5

        scenarios["switch"] = [[call("switch", "image_editor_edit", expectedDocumentId=identity, revision=5,
                                     edits=[{"op": "set-document", "title": "Never written"}])]]
        turn = Turn(port, provider_config, "switch", owner=OWNER)
        approval = turn.approval("image_editor_edit")
        image(port, "layout", {"documentId": alternate})
        assert turn.invoke("tools:approve", approval["approvalId"], True)
        turn.finish()
        assert "changed" in turn.activities()[-1]["result"]
        assert image(port, "read", identity) == retained and image(port, "read", alternate) == unrelated

        disposable = "delete-during-approval"
        image(port, "create", disposable, canvas() | {"id": disposable})
        image(port, "layout", {"documentId": disposable})
        scenarios["delete"] = [[call("delete", "image_editor_edit", expectedDocumentId=disposable, revision=0,
                                     edits=[{"op": "set-document", "title": "Must never recreate the image"}])]]
        turn = Turn(port, provider_config, "delete", owner=OWNER)
        pending = turn.approval("image_editor_edit")
        image(port, "remove", disposable)
        assert turn.invoke("tools:approve", pending["approvalId"], True)
        turn.finish()
        assert turn.activities()[-1]["status"] == "failed" and not (path.parent / (disposable + ".json")).exists()
        image(port, "layout", {"documentId": alternate})

        film = bridge(port, "movie:create", OWNER, "Unused Movie fixture")
        bridge(port, "movie:layout", OWNER, {"documentId": film["id"]})
        bridge(port, "audio-editor:create", OWNER, "audio-fixture", session("audio-fixture"))
        bridge(port, "audio-editor:layout", OWNER, {"documentId": "audio-fixture"})
        bridge(port, "whiteboard:set-enabled", True)
        perform("all-tools")
        assert names(requests["all-tools"][0]) == TOOLS | IMAGE_TOOLS | AUDIO_TOOLS | MOVIE_TOOLS | BOARD_TOOLS

    with service() as port:
        assert image(port, "read", identity) == retained and image(port, "read", alternate) == unrelated
        assert path.stat().st_mode & 0o777 == 0o600


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--package", type=Path, default=DEFAULT_PACKAGE)
    options = parser.parse_args()
    with tempfile.TemporaryDirectory(prefix="antimatter-image-model-tools-") as temporary:
        run(options.package.resolve(), Path(temporary))
    print("Image model tools verified all edit operations, locked layers, scoped permission, bounded reads, shared history, and restart.")
