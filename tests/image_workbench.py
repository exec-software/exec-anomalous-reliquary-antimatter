#!/usr/bin/env python3
"""Exercise editable Image workbench documents through the standalone bridge."""

import argparse
from pathlib import Path
import tempfile

from elf_package import packaged_server, private_env
from smoke import bridge, serve


def canvas():
    return {
        "version": 1, "id": "image-fixture", "revision": 0, "title": "Fixture canvas",
        "width": 320, "height": 240, "background": None,
        "layers": [{
            "id": "paint", "name": "Paint layer", "kind": "paint",
            "x": 0, "y": 0, "width": 320, "height": 240, "rotation": 0, "blendMode": "normal",
            "locked": False, "visible": True, "opacity": 1,
            "sourceWidth": 320, "sourceHeight": 240,
            "strokes": [{
                "id": "stroke-1", "tool": "brush", "color": "#ff3311", "size": 5.25,
                "opacity": 0.965, "points": [{"x": 1.25, "y": 2, "pressure": 0.888}],
            }],
        }],
        "createdAt": "app-owned", "updatedAt": "app-owned",
    }


def verify(root, package):
    profile = root / "profile"
    env = private_env(root / "runtime") | {"ANTIMATTER_STATE_DIR": str(profile)}
    identity = "image-fixture"

    def server():
        return packaged_server(package, root, env) if package else serve(profile, env, ready_timeout=45)

    def call(port, action, *args, **kwargs):
        return bridge(port, "image-editor:" + action, *args, **kwargs)

    large_id = "large-canvas"
    large_canvas = canvas() | {"id": large_id, "layers": []}
    for idx in range(8):
        layer = canvas()["layers"][0].copy()
        for key in ("sourceWidth", "sourceHeight", "strokes"):
            del layer[key]
        large_canvas["layers"].append(layer | {
            "id": f"label-{idx}", "kind": "text", "name": f"Text {idx}", "text": "fixture text " * 1120,
            "fontFamily": "sans-serif", "fontSize": 12, "fontWeight": "normal", "color": "#123456", "align": "left",
        })

    with server() as port:
        assert call(port, "list") == []
        assert call(port, "layout").get("documentId") is None
        call(port, "create", "../file", canvas(), status=422)
        call(port, "create", identity, canvas() | {"width": 9000}, status=422)
        created = call(port, "create", identity, canvas())
        assert not created["canUndo"] and not created["canRedo"]
        assert created["document"]["createdAt"].endswith("Z")
        call(port, "create", identity, canvas(), status=422)
        state = profile / "image-documents" / f"{identity}.json"
        assert state.stat().st_mode & 0o777 == 0o600
        assert state.parent.stat().st_mode & 0o777 == 0o700
        assert call(port, "layout", {"documentId": identity})["documentId"] == identity
        panels = {"atoma": {"open": True}, "regions": {"image-layers": "right"}, "open": {"image-layers": True}}
        placed = call(port, "layout", panels)
        assert placed == {"documentId": identity, **panels}
        call(port, "layout", {"regions": {"image-layers": "nowhere"}, "documentId": None}, status=422)
        assert call(port, "layout") == placed
        summary = call(port, "list")
        assert len(summary) == 1 and summary[0]["layerCount"] == 1

        document = created["document"]
        next_document = document | {"revision": 1, "title": "Edited canvas", "height": 180, "background": "#abcdef"}
        wrong = next_document | {"layers": [document["layers"][0], document["layers"][0]]}
        call(port, "commit", identity, 0, wrong, status=422)
        committed = call(port, "commit", identity, 0, next_document)
        assert committed["canUndo"] and not committed["canRedo"]
        assert committed["document"]["height"] == 180 and committed["document"]["revision"] == 1
        call(port, "commit", identity, 0, next_document, status=422)
        call(port, "undo", identity, 0, status=422)
        undone = call(port, "undo", identity, 1)
        assert undone["document"]["revision"] == 2 and undone["document"]["height"] == 240
        assert undone["canRedo"] and not undone["canUndo"]
        previous = state.read_bytes()
        call(port, "commit", identity, 2, next_document | {"revision": 3, "id": "wrong"}, status=422)
        assert state.read_bytes() == previous
        call(port, "read", identity, status=403, headers={"Origin": "https://outside.invalid"})

        large = call(port, "create", large_id, large_canvas)["document"]
        for rev in range(11):
            large = call(port, "commit", large_id, rev,
                         large | {"revision": rev + 1, "title": f"Edited revision {rev + 1}"})["document"]
        history = state.parent / ("history-" + large_id)
        assert sum(entry.stat().st_size for entry in history.iterdir()) > 1024 * 1024
        assert all(entry.stat().st_mode & 0o777 == 0o600 for entry in history.iterdir())

    with server() as port:
        assert call(port, "layout") == placed
        assert call(port, "read", identity) == undone
        redone = call(port, "redo", identity, 2)
        assert redone["document"]["title"] == "Edited canvas" and redone["document"]["revision"] == 3
        assert [entry["id"] for entry in call(port, "remove", identity)] == [large_id]
        assert not state.exists()
        assert call(port, "read", large_id)["document"] == large
        assert call(port, "undo", large_id, 11)["document"]["title"] == "Edited revision 10"
        assert call(port, "remove", large_id) == []
        assert not history.exists()

    print("Private layered Image documents, stale edits, durable undo/redo and reset passed.")


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--package", type=Path)
    args = parser.parse_args()
    with tempfile.TemporaryDirectory(prefix="antimatter-image-workbench-") as temporary:
        verify(Path(temporary), args.package)
