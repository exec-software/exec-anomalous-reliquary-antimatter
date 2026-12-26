#!/usr/bin/env python3
"""Exercise the packaged local Pensieve library with native-window and folder receipts."""

import argparse
import json
from pathlib import Path
import stat
import tempfile
from uuid import UUID

from elf_package import DEFAULT_PACKAGE, bridge, packaged_server, private_env
from movie_media import private_dir, put_private
from movie_workbench import OWNER
from workspace_bridge import create_threads


FIRST_SHIPPED = "shipped:workspace-note"
SECOND_SHIPPED = "shipped:verification-record"


def verify(bundle, root):
    profile = private_dir(root / "profile")
    exchange = private_dir(root / "exchange")
    first = private_dir(root / "NIL project")
    second = private_dir(root / "Other project")
    put_private(exchange / "window-authority", OWNER.encode())
    env = private_env(root / "runtime") | {
        "ANTIMATTER_STATE_DIR": str(profile), "ANTIMATTER_FOLDER_EXCHANGE": str(exchange),
    }
    path = profile / "pensieve-library.json"

    def confirm(port, thread, folder):
        ticket = bridge(port, "workspace:begin-pick", thread)
        assert ticket["mode"] == "native"
        put_private(exchange / "folder-reply", json.dumps(
            {"id": ticket["id"], "path": str(folder), "error": ""}
        ).encode())
        assert bridge(port, "workspace:poll-pick", ticket["id"]) == {"done": True, "path": str(folder)}

    def state(port, thread=None, folder=None, *, status=200, owner=OWNER):
        return bridge(port, "pensieve-library:get", str(folder) if folder is not None else None, thread, owner, status=status)

    def update(port, revision, mutation, thread=None, folder=None, *, status=200, owner=OWNER):
        return bridge(port, "pensieve-library:update",
                      {"workspace": str(folder) if folder is not None else None,
                       "revision": revision, "mutation": mutation}, thread, owner, status=status)

    def items(view):
        return {entry["id"]: entry for entry in view["entries"]}

    def save(title, *, scope="global", kind="note", content="Synthetic reference λ"):
        return {"kind": "save", "entryKind": kind, "title": title, "language": "matrix", "scope": scope, "content": content}

    with packaged_server(bundle, root, env, use_fixture_exchange=True) as port:
        create_threads(port, "first", "second", "unconfirmed")
        confirm(port, "first", first)
        confirm(port, "second", second)
        state(port, owner="", status=403)
        update(port, 0, save("Unauthorized"), owner="b" * 48, status=403)
        initial = state(port)
        assert initial["revision"] == 0 and initial["project"] is None
        assert initial["enabled"] is False
        assert not bridge(port, "pensieve:getState", OWNER)["available"]
        assert set(items(initial)) == {FIRST_SHIPPED, SECOND_SHIPPED}
        assert json.loads(items(initial)[FIRST_SHIPPED]["content"])["required"] == ["title", "context", "guidance"]
        assert json.loads(items(initial)[SECOND_SHIPPED]["content"])["required"] == ["command", "outcome", "revision"]
        assert not path.exists()
        update(port, 0, {"kind": "enable", "enabled": "true"}, status=422)
        update(port, 0, save("Unsupported schema", kind="schema", content="[]"), status=422)
        update(port, 0, save("Malformed identifier") | {"id": 12}, status=422)
        update(port, 0, save("Too large", content="λ" * 65537), status=422)
        update(port, 0, save("Contains null", content="Some\0text"), status=422)
        update(port, 0, save("Project without approval", scope="project"), "unconfirmed", first, status=422)
        update(port, 0, save("Mismatched thread and path", scope="project"), "first", second, status=422)
        assert not path.exists()
        assert state(port, "first", second)["project"] is None

        first_view = update(port, 0, save("Project schema", scope="project", kind="schema", content='{"type":"object"}'), "first", first)
        project_id, = set(items(first_view)) - {FIRST_SHIPPED, SECOND_SHIPPED}
        assert UUID(project_id.removeprefix("custom:")).version == 4
        assert first_view["project"] == first.name
        assert "projectId" not in items(first_view)[project_id]
        assert project_id not in items(state(port)) and project_id not in items(state(port, "second", second))
        update(port, 1, {"kind": "delete", "id": project_id}, "second", second, status=422)
        update(port, 1, {"kind": "toggle", "id": project_id, "enabled": False}, None, first, status=422)

        both = update(port, 1, save("Global reference", kind="reference"), "first", first)
        global_id, = set(items(both)) - set(items(first_view))
        assert global_id in items(state(port, "second", second))
        assert state(port)["revision"] == 2
        update(port, 1, save("Stale draft"), "second", second, status=422)
        update(port, 2, save("Changed shipped") | {"id": FIRST_SHIPPED}, status=422)
        update(port, 2, {"kind": "delete", "id": FIRST_SHIPPED}, status=422)
        one_hidden = update(port, 2, {"kind": "toggle", "id": FIRST_SHIPPED, "enabled": False})
        assert items(one_hidden)[FIRST_SHIPPED]["enabled"] is False
        toggled = update(port, 3, {"kind": "toggle", "id": global_id, "enabled": False})
        assert items(toggled)[global_id]["enabled"] is False

        edited = update(port, 4, save("Edited global") | {"id": global_id}, "first", first)
        assert items(edited)[global_id]["title"] == "Edited global" and items(edited)[global_id]["enabled"] is False
        assert items(edited)[global_id]["content"] == "Synthetic reference λ"
        assert stat.S_IMODE(path.stat().st_mode) == 0o600
        stored = json.loads(path.read_bytes())
        assert stored["disabled"] == [FIRST_SHIPPED]
        assert stored["revision"] == 5 and all("projectId" in entry for entry in stored["entries"])

    with packaged_server(bundle, root, env, use_fixture_exchange=True) as port:
        restored = state(port, "first", first)
        assert restored == edited
        removed = update(port, 5, {"kind": "delete", "id": global_id})
        assert global_id not in items(removed)
        first.rename(root / "original project")
        first.mkdir(mode=0o700)
        assert state(port, "first", first)["project"] is None
        assert project_id not in items(state(port, "first", first))
        confirm(port, "first", first)
        assert state(port, "first", first)["project"] == first.name
        assert project_id not in items(state(port, "first", first))
        update(port, 6, {"kind": "delete", "id": project_id}, "first", first, status=422)

        assert update(port, 6, {"kind": "enable", "enabled": True})["enabled"]
        assert state(port)["enabled"]
        assert not update(port, 7, {"kind": "enable", "enabled": False})["enabled"]

        path.chmod(0o644)
        state(port, status=422)
        path.chmod(0o600)
        moved = path.with_suffix(".original")
        path.rename(moved)
        path.symlink_to(moved.name)
        state(port, status=422)
        update(port, 8, save("Unsafe replacement"), status=422)
        assert path.is_symlink() and json.loads(moved.read_bytes())["revision"] == 8

    print("Packaged Pensieve shipped schema, local CRUD, stale revision, restart and confirmed project isolation passed.")


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--package", type=Path, default=DEFAULT_PACKAGE)
    arguments = parser.parse_args()
    with tempfile.TemporaryDirectory(prefix="antimatter-pensieve-library-") as folder:
        verify(arguments.package.resolve(strict=True), Path(folder))
