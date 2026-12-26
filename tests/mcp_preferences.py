#!/usr/bin/env python3
"""Qualify native-owned MCP preferences against a disposable saved v55 store."""

from argparse import ArgumentParser
import json
from pathlib import Path
import stat
from tempfile import TemporaryDirectory

from desktop_window_actions import reject
from elf_package import bridge, packaged_server, private_env
from mcp_stdio import (PASSIVE, SERVER, assert_environment, assert_redacted, idle, managed_row, seed,
                       wait_child, wait_gone, wait_row)
from mcp_stdio_server import process_identity
from movie_media import private_dir, put_private
from movie_workbench import OWNER


UNKNOWN = "private-unrecognized-store-field-λ"
TOOL = "read_fixture"
OTHER_TOOL = "disabled_fixture"
OLD_TOOL = "retired_fixture"


def save_baseline(fixture):
    initial = json.loads(fixture.save())
    initial["future"] = {"values": [UNKNOWN, None, {"retained": True}]}
    initial["servers"][0]["future"] = initial["future"]
    initial["servers"][0]["disabledTools"].append(OLD_TOOL)
    for row in initial["servers"][1:]:
        row["extension"] = {"uninterpreted": [1, None, False]}
    stage = fixture.config.with_suffix(".stage")
    put_private(stage, json.dumps(initial, ensure_ascii=False).encode())
    stage.replace(fixture.config)
    return initial


def check_config(fixture, initial, *, enabled, disabled):
    expected = dict(initial)
    expected["servers"] = [dict(initial["servers"][0], enabled=enabled, disabledTools=disabled), *initial["servers"][1:]]
    assert json.loads(fixture.config.read_text()) == expected
    assert stat.S_IMODE(fixture.config.stat().st_mode) == 0o600


def assert_flags(row, flags, fixture):
    assert row["enabled"] and row["connected"] and not row["connecting"]
    assert {tool["name"]: tool["enabled"] for tool in row["tools"]} == flags
    assert UNKNOWN not in json.dumps(row, ensure_ascii=False)
    assert_redacted(row, fixture)


def snapshot(fixture):
    info = fixture.config.stat()
    return info.st_ino, info.st_mtime_ns, fixture.config.read_bytes()


def verify(package, room):
    profile = private_dir(room / "profile")
    exchange = private_dir(room / "window")
    env = private_env(room / "runtime") | {"ANTIMATTER_STATE_DIR": str(profile),
                                           "ANTIMATTER_FOLDER_EXCHANGE": str(exchange)}
    fixture = seed(room, Path(env["HOME"]), profile)
    initial = save_baseline(fixture)
    disabled = [OTHER_TOOL, OLD_TOOL]
    with packaged_server(package, room, env, use_fixture_exchange=True) as port:
        put_private(exchange / "window-authority", OWNER.encode())
        bridge(port, "setup:complete")
        unchanged = snapshot(fixture)
        for channel, args in (("mcp:setEnabled", (SERVER, False)), ("mcp:setToolEnabled", (SERVER, TOOL, False))):
            reject(port, channel, 403, *args)
            reject(port, channel, 403, *args, "a" * 48)
            reject(port, channel, 400, *args[:-1], "false", OWNER)
        for identifier in (PASSIVE, "plugin.fixture", "ambiguous-fixture", "antimatter", "../invalid"):
            reject(port, "mcp:setEnabled", 404, identifier, False, OWNER)
        reject(port, "mcp:setToolEnabled", 409, SERVER, TOOL, False, OWNER)
        assert snapshot(fixture) == unchanged
        idle(port, fixture, 0)
        assert managed_row(port)["canConfigure"]

        assert bridge(port, "mcp:connect", SERVER, OWNER) is True
        child = wait_child(fixture, 1)
        assert_environment(child, fixture)
        row = wait_row(port, lambda record: record["connected"], "first catalog ready for preference updates")
        assert_flags(row, {TOOL: True, OTHER_TOOL: False}, fixture)
        ordinary_methods = fixture.messages
        reject(port, "mcp:setToolEnabled", 409, SERVER, "unadvertised_tool", False, OWNER)
        assert snapshot(fixture) == unchanged

        assert bridge(port, "mcp:setToolEnabled", SERVER, OTHER_TOOL, True, OWNER) is True
        assert_flags(managed_row(port), {TOOL: True, OTHER_TOOL: True}, fixture)
        check_config(fixture, initial, enabled=True, disabled=[OLD_TOOL])
        assert bridge(port, "mcp:setToolEnabled", SERVER, TOOL, False, OWNER) is True
        assert_flags(managed_row(port), {TOOL: False, OTHER_TOOL: True}, fixture)
        disabled = [OLD_TOOL, TOOL]
        check_config(fixture, initial, enabled=True, disabled=disabled)
        unchanged = snapshot(fixture)
        assert bridge(port, "mcp:setToolEnabled", SERVER, TOOL, False, OWNER) is True
        assert bridge(port, "mcp:setEnabled", SERVER, True, OWNER) is True
        assert snapshot(fixture) == unchanged
        idle(port, fixture, 1)
        assert process_identity(child["pid"]) == child["start_ticks"]
        assert fixture.messages == ordinary_methods

        assert bridge(port, "mcp:setEnabled", SERVER, False, OWNER) is True
        wait_gone(child)
        row = managed_row(port)
        assert row["canConfigure"] and not row["canConnect"] and not row["enabled"] and not row["connected"]
        assert row["tools"] == [] and row["serverInfo"] is None
        check_config(fixture, initial, enabled=False, disabled=disabled)
        unchanged = snapshot(fixture)
        assert bridge(port, "mcp:setEnabled", SERVER, False, OWNER) is True
        assert snapshot(fixture) == unchanged
        reject(port, "mcp:connect", 422, SERVER, OWNER)
        idle(port, fixture, 1)
        assert bridge(port, "mcp:setEnabled", SERVER, True, OWNER) is True
        row = managed_row(port)
        assert row["enabled"] and row["canConnect"] and not row["connected"] and row["tools"] == []
        check_config(fixture, initial, enabled=True, disabled=disabled)
        idle(port, fixture, 1)

    with packaged_server(package, room, env, use_fixture_exchange=True) as port:
        put_private(exchange / "window-authority", OWNER.encode())
        row = managed_row(port)
        assert row["enabled"] and not row["connected"] and row["tools"] == []
        idle(port, fixture, 1)
        assert bridge(port, "mcp:connect", SERVER, OWNER) is True
        replacement = wait_child(fixture, 2)
        assert_environment(replacement, fixture)
        assert_flags(wait_row(port, lambda record: record["connected"], "reopened saved tool preferences"),
                     {TOOL: False, OTHER_TOOL: True}, fixture)
    wait_gone(replacement)
    check_config(fixture, initial, enabled=True, disabled=disabled)
    assert {row["method"] for row in fixture.messages} == {"initialize", "notifications/initialized", "tools/list"}


if __name__ == "__main__":
    parser = ArgumentParser(description=__doc__)
    parser.add_argument("--package", type=Path, required=True)
    options = parser.parse_args()
    with TemporaryDirectory(prefix="am-mcp-preferences-", dir="/tmp") as folder:
        verify(options.package.resolve(strict=True), Path(folder))
    print("Packaged MCP preferences passed authority, no-op preservation, live adoption and reopen.")
