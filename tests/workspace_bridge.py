#!/usr/bin/env python3
"""Exercise the workspace editor over the production Matrix bridge."""

import hashlib
import json
import os
from pathlib import Path
import stat
import tempfile

from smoke import bridge, serve


def create_threads(port, *ids):
    return bridge(port, "conversations:save", {
        "version": 1,
        "threads": [{"id": name, "title": name, "createdAt": 1, "messages": []} for name in ids],
        "activeThreadId": ids[0],
    })


def pick(port, path, thread=None):
    receipt = bridge(port, "workspace:begin-pick", thread)
    assert receipt["mode"] == "path"
    return bridge(port, "workspace:finish-pick", receipt["id"], path)


def check_browser(root, state):
    workspace = root / "source"
    workspace.mkdir()
    (workspace / "nested").mkdir()
    (workspace / "nested" / "inside.txt").write_text("nested", encoding="utf-8")
    editable = workspace / "file.txt"
    editable.write_text("initial 🧪\n", encoding="utf-8")
    editable.chmod(0o640)
    (workspace / "binary").write_bytes(b"binary\x00data")
    outside = root / "outside.txt"
    outside.write_text("outside", encoding="utf-8")
    unregistered = root / "unregistered"
    unregistered.mkdir()
    (workspace / "outside-link").symlink_to(outside)
    folder_link = workspace / "link-dir"
    folder_link.symlink_to(root, target_is_directory=True)

    expected_root = str(workspace)
    with serve(state) as port:
        create_threads(port, "one", "two", "inherited", "unregistered")
        bridge(port, "workspace:set-directory", "one", expected_root, status=422)
        bridge(port, "env:open", expected_root, "one", status=422)
        assert pick(port, expected_root) == expected_root
        bridge(port, "env:open", expected_root, status=422)
        assert pick(port, None, "one") is None
        assert not bridge(port, "mcp:workspaceState", "one")["available"]
        assert pick(port, expected_root, "one") == expected_root
        opened = bridge(port, "env:open", None, "one")
        assert opened["root"] == expected_root
        identity = opened["identity"]
        assert [entry["path"] for entry in opened["entries"]] == ["nested", "binary", "file.txt"]
        listed = bridge(port, "env:list", "nested", expected_root, "one", identity)
        assert listed[0]["path"] == "nested/inside.txt"
        assert bridge(port, "env:read", str(editable), expected_root, "one", identity)["text"] == "initial 🧪\n"
        assert bridge(port, "env:read", "binary", expected_root, "one", identity)["binary"]
        for bad in ("../outside.txt", str(outside), "outside-link", "link-dir/outside.txt"):
            bridge(port, "env:read", bad, expected_root, "one", identity, status=422)
        bridge(port, "env:read", "file.txt", expected_root, "two", identity, status=422)
        saved = bridge(port, "conversations:load")
        forged = next(thread for thread in saved["threads"] if thread["id"] == "two")
        forged.update(directory=expected_root, workspaceBinding={"path": expected_root, "confirmed": True})
        next(thread for thread in saved["threads"] if thread["id"] == "inherited")["directory"] = expected_root
        next(thread for thread in saved["threads"] if thread["id"] == "unregistered")["directory"] = str(unregistered)
        bridge(port, "conversations:save", saved)
        assert not bridge(port, "mcp:workspaceState", "two")["available"]
        bridge(port, "env:open", None, "two", status=422)
        assert not bridge(port, "mcp:workspaceState", "inherited")["confirmed"]
        bridge(port, "mcp:confirmWorkspace", "inherited", str(unregistered), status=422)
        bridge(port, "mcp:confirmWorkspace", "unregistered", str(unregistered), status=422)
        assert not bridge(port, "mcp:workspaceState", "unregistered")["confirmed"]
        confirmed = bridge(port, "mcp:confirmWorkspace", "inherited", expected_root)
        assert confirmed == {"path": expected_root, "identity": identity, "confirmed": True, "available": True}
        assert bridge(port, "env:open", None, "inherited")["root"] == expected_root

        original = bridge(port, "env:read", "file.txt", expected_root, "one", identity)
        original_revision = {"root": expected_root, "revision": original["revision"]}
        bridge(port, "env:write", "file.txt", expected_root, "one", identity, "missing revision", None, status=422)
        bridge(port, "env:write", "file.txt", expected_root, "one", identity, "nul\x00byte", original_revision, status=422)
        assert editable.read_text(encoding="utf-8") == original["text"]
        updated = "saved é 🧪\r\n"
        written = bridge(port, "env:write", "file.txt", expected_root, "one", identity, updated, original_revision)
        assert editable.read_bytes() == updated.encode()
        assert stat.S_IMODE(editable.stat().st_mode) == 0o640
        assert written["revision"] == hashlib.sha256(updated.encode()).hexdigest()

        observed = editable.stat()
        editable.write_text("changed elsewhere\n", encoding="utf-8")
        os.utime(editable, ns=(observed.st_atime_ns, observed.st_mtime_ns))
        assert bridge(port, "env:unchanged", "file.txt", expected_root, "one", identity, written["modified"])
        stale = {"root": expected_root, "revision": written["revision"]}
        bridge(port, "env:write", "file.txt", expected_root, "one", identity, "stomp", stale, status=422)
        assert editable.read_text(encoding="utf-8") == "changed elsewhere\n"

        current = bridge(port, "env:read", "file.txt", expected_root, "one", identity)
        expected = {"root": expected_root, "revision": current["revision"]}
        aborted = bridge(port, "env:write-start", "file.txt", expected_root, "one", identity, expected, 4 * 1024 * 1024)
        bridge(port, "env:write-chunk", "bad receipt", 0, "bad", status=422)
        bridge(port, "env:write-chunk", aborted, 0, "aborted")
        bridge(port, "env:write-cancel", aborted)
        assert editable.read_text(encoding="utf-8") == current["text"]

        incomplete = bridge(port, "env:write-start", "file.txt", expected_root, "one", identity, expected, 4)
        bridge(port, "env:write-chunk", incomplete, 1, "lost offset", status=422)
        bridge(port, "env:write-chunk", incomplete, 0, "ok")
        bridge(port, "env:write-chunk", incomplete, 0, "ok", status=422)
        bridge(port, "env:write-commit", incomplete, status=422)
        assert editable.read_text(encoding="utf-8") == current["text"]

        receipt = bridge(port, "env:write-start", "file.txt", expected_root, "one", identity, expected, 4 * 1024 * 1024)
        chunk = "😀" * 16384
        for index in range(64):
            bridge(port, "env:write-chunk", receipt, index * 65536, chunk)
        result = bridge(port, "env:write-commit", receipt)
        contents = (chunk * 64).encode()
        assert editable.read_bytes() == contents
        assert result["size"] == len(contents) == 4 * 1024 * 1024
        reread = bridge(port, "env:read", "file.txt", expected_root, "one", identity)
        assert reread["text"] == chunk * 64
        assert reread["revision"] == hashlib.sha256(contents).hexdigest()

    with serve(state) as port:
        remembered = bridge(port, "mcp:workspaceState", "one")
        assert remembered == {"path": expected_root, "identity": identity, "confirmed": True, "available": True}
        assert bridge(port, "mcp:workspaceState", "inherited") == remembered
        assert not bridge(port, "mcp:workspaceState", "two")["available"]
        pending = bridge(port, "env:write-start", "file.txt", expected_root, "one", identity,
                         {"root": expected_root, "revision": reread["revision"]}, 3)
        bridge(port, "env:write-chunk", pending, 0, "new")
        workspace.rename(root / "original-source")
        workspace.mkdir()
        (workspace / "file.txt").write_bytes(contents)
        assert not bridge(port, "mcp:workspaceState", "one")["available"]
        bridge(port, "env:read", "file.txt", expected_root, "one", identity, status=422)
        assert pick(port, expected_root, "two") == expected_root
        assert not bridge(port, "mcp:workspaceState", "one")["available"]
        bridge(port, "env:write-commit", pending, status=422)
        assert (workspace / "file.txt").read_bytes() == contents
        assert pick(port, expected_root, "one") == expected_root
        bridge(port, "env:read", "file.txt", expected_root, "one", identity, status=422)
        new_identity = bridge(port, "env:open", expected_root, "one")["identity"]
        assert new_identity != identity
        assert bridge(port, "env:read", "file.txt", expected_root, "one", new_identity)["text"] == chunk * 64


def check_desktop_handoff(root, state):
    exchange = root / "exchange"
    exchange.mkdir(mode=0o700)
    selected = root / "desktop project"
    selected.mkdir()
    with serve(state, {"ANTIMATTER_FOLDER_EXCHANGE": str(exchange)}) as port:
        create_threads(port, "desktop")
        ticket = bridge(port, "workspace:begin-pick", "desktop")
        receipt = ticket["id"]
        assert ticket["mode"] == "native"
        assert json.loads((exchange / "folder-request").read_text(encoding="utf-8")) == {
            "id": receipt, "title": "Choose working directory",
        }
        bridge(port, "workspace:finish-pick", receipt, str(selected), status=422)
        bridge(port, "workspace:poll-pick", "another receipt", status=422)
        assert bridge(port, "workspace:poll-pick", receipt) == {"done": False, "path": None}
        result = exchange / "folder-reply"
        result.write_text(json.dumps({"id": receipt, "path": str(selected), "error": ""}), encoding="utf-8")
        result.chmod(0o600)
        assert bridge(port, "workspace:poll-pick", receipt) == {"done": True, "path": str(selected)}
        assert bridge(port, "mcp:workspaceState", "desktop")["available"]
        bridge(port, "workspace:poll-pick", receipt, status=422)


def check_file_management(root, state):
    workspace = root / "management"
    workspace.mkdir()
    outside = root / "untouched"
    outside.mkdir()
    (outside / "file.txt").write_text("keep me", encoding="utf-8")
    (workspace / "link").symlink_to(outside, target_is_directory=True)
    folder = str(workspace)
    with serve(state) as port:
        create_threads(port, "editor", "unbound")
        pick(port, folder, "editor")
        identity = bridge(port, "env:open", None, "editor")["identity"]

        def edit(channel, path, *args, status=200):
            return bridge(port, f"env:{channel}", path, folder, "editor", identity, *args, status=status)

        bridge(port, "env:create", "unauthorized", folder, "unbound", identity, "file", status=422)
        bridge(port, "env:delete", "link", folder, "editor", "stale identity", status=422)
        edit("create", "", "directory", status=422)
        edit("create", "invalid", "fifo", status=422)
        edit("create", "link/file.txt", "file", status=422)
        edit("create", "../not-inside.txt", "file", status=422)
        edit("rename", "link", "another-link", status=422)
        edit("delete", "link", status=422)
        edit("delete", folder, status=422)

        directory = edit("create", "projects/demo", "directory")
        assert (directory["name"], directory["path"], directory["kind"]) == ("demo", "projects/demo", "directory")
        created = edit("create", "projects/demo/notes.txt", "file")
        assert (created["name"], created["path"], created["size"]) == ("notes.txt", "projects/demo/notes.txt", 0)
        text = workspace / created["path"]
        text.write_text("preserve me ☀", encoding="utf-8")
        text.chmod(0o640)
        edit("create", created["path"], "file", status=422)
        edit("create", "existing.txt", "file")
        edit("rename", created["path"], "existing.txt", status=422)
        assert (workspace / "existing.txt").read_bytes() == b""
        edit("rename", "projects", "projects/demo/inside", status=422)
        renamed = edit("rename", str(text), str(workspace / "archive" / "docs" / "renamed.txt"))
        assert renamed["path"] == "archive/docs/renamed.txt"
        assert not text.exists()
        relocated = workspace / renamed["path"]
        assert relocated.read_text(encoding="utf-8") == "preserve me ☀"
        assert stat.S_IMODE(relocated.stat().st_mode) == 0o640
        (relocated.parent / "linked-target").symlink_to(outside, target_is_directory=True)
        edit("delete", "archive")
        edit("delete", "archive")
        assert not (workspace / "archive").exists()
        assert (outside / "file.txt").read_text(encoding="utf-8") == "keep me"
        assert (workspace / "link").is_symlink()


def main():
    with tempfile.TemporaryDirectory(prefix="antimatter-workspace-") as temp:
        root = Path(temp)
        check_browser(root, root / "profile")
        check_file_management(root, root / "management-profile")
        check_desktop_handoff(root, root / "desktop-profile")
    print("Workspace bridge passed")


if __name__ == "__main__":
    main()
