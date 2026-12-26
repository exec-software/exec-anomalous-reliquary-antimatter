#!/usr/bin/env python3
"""Check conversation Whiteboards, durable edits, and conversation deletion."""

import argparse
from concurrent.futures import ThreadPoolExecutor
from datetime import datetime, timezone
from pathlib import Path
import stat
import tempfile

from elf_package import packaged_server, private_env
from smoke import bridge, serve
from workspace_bridge import create_threads


def check(root, package):
    profile = root / "profile"
    path = profile / "whiteboard-alpha.json"

    def server():
        if package:
            return packaged_server(package, root, private_env(root / "runtime") | {
                "ANTIMATTER_STATE_DIR": str(profile),
            })
        return serve(profile)

    def add(identity, **extra):
        return {"op": "add", "object": {"id": identity, "kind": "note", "x": 10, "y": -20, **extra}}

    with server() as port:
        create_threads(port, "alpha", "beta")
        assert bridge(port, "whiteboard:settings") == {"enabled": False}
        bridge(port, "whiteboard:get", "alpha", status=422)
        bridge(port, "whiteboard:edit", "alpha", [add("disabled")], status=422)
        assert not path.exists()
        bridge(port, "whiteboard:set-enabled", "true", status=422)
        bridge(port, "whiteboard:set-enabled", True, status=403, headers={"Origin": "https://example.invalid"})
        assert bridge(port, "whiteboard:set-enabled", True) == {"enabled": True}
        for identity in ("../alpha", "a/b", "-bad", "a" * 129, "λ"):
            bridge(port, "whiteboard:get", identity, status=422)
        bridge(port, "whiteboard:edit", "unknown", [add("orphan")], status=422)
        board = bridge(port, "whiteboard:get", " alpha ")
        assert board == {"version": 1, "threadId": "alpha", "objects": [], "updatedAt": board["updatedAt"]}
        assert abs((datetime.now(timezone.utc) - datetime.fromisoformat(board["updatedAt"])).total_seconds()) < 5
        assert not path.exists()

        draft = bridge(port, "whiteboard:edit", "alpha", [
            add("anchor", text="Plan λ", x=10.5, y=-2e8, width=-1, author={"kind": "person"},
                at="2026-12-02T12:00:00.000Z"),
            add("comment", kind="comment", anchor="anchor", parent="missing", points=[-9, 2e15, "bad", 4]),
            add("anchor", text="duplicate"),
            add("invalid", x="three"),
        ])
        first, second = draft["objects"]
        assert first == {"id": "anchor", "kind": "note", "x": 10.5, "y": -1000000, "text": "Plan λ",
                         "author": {"kind": "person"}, "at": "2026-12-02T12:00:00.000Z"}, draft
        assert second["points"] == [-9, 1000000] and second["anchor"] == "anchor" and "parent" not in second
        assert stat.S_IMODE(path.stat().st_mode) == 0o600
        assert bridge(port, "whiteboard:get", "beta")["objects"] == []

        with ThreadPoolExecutor(2) as pool:
            add_note = lambda i: bridge(port, "whiteboard:edit", "alpha", [add(f"parallel-{i}")])
            list(pool.map(add_note, range(2)))
        changed = bridge(port, "whiteboard:edit", "alpha", [{"op": "update", "id": "anchor", "patch": {
            "id": "override", "kind": "group", "author": {"kind": "agent"}, "at": "replaced", "x": -12.75,
            "text": "changed", "turn": "turn-1", "unrecognized": "ignored",
        }}])
        assert changed["objects"][0] == {**first, "x": -12.75, "text": "changed", "turn": "turn-1"}
        assert {entry["id"] for entry in changed["objects"][2:]} == {"parallel-0", "parallel-1"}
        bridge(port, "whiteboard:edit", "beta", [add("long", text="中" * 9999 + "🧪tail")])
        assert bridge(port, "whiteboard:get", "beta")["objects"][0]["text"] == "中" * 9999
        retained = bridge(port, "whiteboard:edit", "alpha", [{"op": "remove", "id": "anchor"}])
        assert "anchor" not in retained["objects"][0]
        assert bridge(port, "whiteboard:set-enabled", False) == {"enabled": False}
        bridge(port, "whiteboard:get", "alpha", status=422)

    with server() as port:
        assert bridge(port, "whiteboard:settings") == {"enabled": False}
        bridge(port, "whiteboard:set-enabled", True)
        assert bridge(port, "whiteboard:get", "alpha") == retained
        previous = bridge(port, "conversations:load")
        bridge(port, "conversations:save", {**previous, "threads": [thread for thread in previous["threads"]
                                                                    if thread["id"] != "alpha"]})
        assert not path.exists()
        bridge(port, "whiteboard:edit", "alpha", [add("deleted")], status=422)
        corrupt = profile / "whiteboard-beta.json"
        corrupt.write_text("{", encoding="utf-8")
        corrupt.chmod(0o600)
        assert bridge(port, "whiteboard:get", "beta")["objects"] == []
        bridge(port, "whiteboard:edit", "beta", [add("unsafe-overwrite")], status=422)
        assert corrupt.read_text() == "{"


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--package", type=Path, help="Test a relocated standalone ELF bundle")
    options = parser.parse_args()
    with tempfile.TemporaryDirectory(prefix="antimatter-whiteboard-") as temporary:
        check(Path(temporary), options.package and options.package.resolve())
    print("Whiteboard verified opt-in, overlapping edits, metadata, persistence, and conversation cleanup.")
