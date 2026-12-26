#!/usr/bin/env python3
"""Verify the native MCP catalog keeps inspection separate from execution."""

from argparse import ArgumentParser
import json
from pathlib import Path
from tempfile import TemporaryDirectory

from desktop_window_actions import reject
from elf_package import bridge, packaged_server, private_env
from image_preview import choose
from movie_media import private_dir, put_private
from movie_workbench import OWNER
from workspace_bridge import create_threads


CONFIGURED = "configured-example"
INSTALLED = "beholder.fixture"
SECRET = "fixture-never-projected"


def seed(environment, room, profile):
    home = Path(environment["HOME"])
    entry = home / ".beholder/mcp" / INSTALLED / "dist/index.js"
    entry.parent.mkdir(parents=True)
    marker = room / "server-process-ran"
    entry.write_text(f'#!/bin/sh\nprintf started > "{marker}"\n')
    entry.chmod(0o700)
    alias = entry.parent.parent.with_name("symlink-fixture")
    alias.symlink_to(entry.parent.parent.name, target_is_directory=True)
    linked = entry.parent.parent.with_name("linked-entry") / "dist/index.js"
    linked.parent.mkdir(parents=True)
    linked.symlink_to(entry)
    malformed = entry.parent.parent.with_name("not-an-mcp-entry")
    malformed.mkdir()
    active = profile / "mcp-servers.json"
    configured = {
        "version": 1,
        "servers": [
            {"id": "antimatter", "name": "Legacy built-in", "enabled": False, "command": SECRET},
            {"id": CONFIGURED, "name": "Saved fixture server", "enabled": True,
             "command": str(entry), "args": [SECRET], "env": {"SAMPLE_TOKEN": SECRET}},
            {"id": CONFIGURED, "name": "Duplicate fixture", "enabled": False},
            {"id": "../not-a-server", "name": SECRET, "enabled": True},
        ],
    }
    return active, configured, marker


def verify(bundle, room):
    profile = private_dir(room / "profile")
    exchange = private_dir(room / "window")
    put_private(exchange / "window-authority", OWNER.encode())
    workspace = private_dir(room / "confirmed")
    env = private_env(room / "native") | {"ANTIMATTER_STATE_DIR": str(profile), "ANTIMATTER_FOLDER_EXCHANGE": str(exchange)}
    active, configured, marker = seed(env, room, profile)
    with packaged_server(bundle, room, env, use_fixture_exchange=True) as port:
        reject(port, "mcp:list", 403)
        reject(port, "mcp:list", 403, "f" * 48)
        reject(port, "mcp:storeInfo", 403, "f" * 48)
        info = bridge(port, "mcp:storeInfo", OWNER)
        assert info == {"path": str(active), "inspectionOnly": True}
        create_threads(port, "primary")
        initial = bridge(port, "mcp:list", OWNER)
        assert {item["id"] for item in initial} == {"antimatter", INSTALLED}
        assert initial[0]["catalogKind"] == "native" and not initial[0]["connected"]
        assert {entry["name"] for entry in initial[0]["tools"]} >= {"recall", "remember"}
        assert not active.exists(), "Inspecting installed tools adopted a configuration"

        put_private(active, json.dumps(configured).encode())
        baseline = active.read_bytes()
        rows = bridge(port, "mcp:list", OWNER)
        project = {entry["id"]: entry for entry in rows}
        assert set(project) == {"antimatter", CONFIGURED, INSTALLED} and len(rows) == len(project)
        assert project[CONFIGURED] == {"id": CONFIGURED, "name": "Saved fixture server", "catalogKind": "configured",
                                       "enabled": True, "canConnect": False, "canConfigure": False, "connected": False, "connecting": False,
                                       "error": None, "serverInfo": None, "tools": []}
        assert project[INSTALLED]["tools"] == [] and project[INSTALLED]["catalogKind"] == "installed"
        assert SECRET not in json.dumps(rows) and "Legacy built-in" not in json.dumps(rows)
        assert active.read_bytes() == baseline and not marker.exists()

        choose(port, exchange, "primary", workspace)
        document = bridge(port, "conversations:load")
        document["threads"][0]["accessMode"] = "read"
        bridge(port, "conversations:save", document)
        tools = {item["name"]: item for item in bridge(port, "mcp:list", OWNER)[0]["tools"]}
        assert {"read_file", "git_log", "recall"} <= set(tools) and "remember" not in tools
        assert tools["read_file"]["description"] and tools["read_file"]["inputSchema"]["type"] == "object"
        assert tools["read_file"]["annotations"] == {
            "readOnlyHint": True, "destructiveHint": False, "idempotentHint": True, "openWorldHint": False,
        }
        for name, tool in tools.items():
            hints = tool["annotations"]
            assert set(hints) == {"readOnlyHint", "destructiveHint", "idempotentHint", "openWorldHint"}, name
            assert all(isinstance(flag, bool) for flag in hints.values()), name
            if hints["readOnlyHint"]:
                assert not hints["destructiveHint"], name
        bridge(port, "memory:settings", {"enabled": False})
        assert "recall" not in {item["name"] for item in bridge(port, "mcp:list", OWNER)[0]["tools"]}

        document["threads"][0]["accessMode"] = "full"
        bridge(port, "conversations:save", document)
        tools = {item["name"]: item for item in bridge(port, "mcp:list", OWNER)[0]["tools"]}
        for name, destructive in (("add_review_finding", True), ("reply_to_review", False),
                                  ("update_review_finding", True)):
            assert tools[name]["annotations"] == {
                "readOnlyHint": False, "destructiveHint": destructive,
                "idempotentHint": True, "openWorldHint": False,
            }

        reject(port, "mcp:connect", 403, CONFIGURED)
        reject(port, "mcp:connect", 422, CONFIGURED, OWNER)
        reject(port, "mcp:call", 501, CONFIGURED, "ignored", {})
        reject(port, "mcp:setEnabled", 403, CONFIGURED, False)
        reject(port, "mcp:setEnabled", 404, CONFIGURED, False, OWNER)
        assert active.read_bytes() == baseline and not marker.exists()
        active.chmod(0o644)
        reject(port, "mcp:list", 422, OWNER)
        active.chmod(0o600)
        moved = active.with_name("unrelated-config.json")
        active.rename(moved)
        active.symlink_to(moved.name)
        reject(port, "mcp:list", 422, OWNER)
        active.unlink()
        moved.rename(active)
        active.write_bytes(b'{"version":1,"servers":' + b" " * 262144 + b"[]}")
        reject(port, "mcp:list", 422, OWNER)
        active.write_bytes(b'{"version":2,"servers":[]}')
        reject(port, "mcp:list", 422, OWNER)
        assert not marker.exists()


def main():
    parser = ArgumentParser(description=__doc__)
    parser.add_argument("--package", type=lambda value: Path(value).resolve(strict=True), required=True)
    args = parser.parse_args()
    with TemporaryDirectory(prefix="antimatter-mcp-catalog-") as folder:
        verify(args.package, Path(folder))
    print("Packaged Tools catalog verified native schemas, private legacy metadata, duplicate refusal and no launch on inspection.")


if __name__ == "__main__":
    main()
