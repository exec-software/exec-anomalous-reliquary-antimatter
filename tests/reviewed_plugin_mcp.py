#!/usr/bin/env python3
"""Review and connect a disposable plugin through the packaged local MCP lifecycle."""

from argparse import ArgumentParser
from hashlib import sha256
import json
from pathlib import Path
import sys
from tempfile import TemporaryDirectory

from chat_partial_recovery import prepare
from desktop_window_actions import reject, until
from elf_package import bridge, packaged_server, private_env
from image_preview import choose
from local_chat import MODEL, add_source, wait_for_update
from local_skill_plugins import write_json
from memory_tools import provider
from mcp_stdio import Fixture, TOOL_SECRET, assert_redacted, managed_rows, wait_child, wait_gone
from mcp_stdio_server import process_identity
from movie_media import private_dir, put_private
from movie_workbench import OWNER
from workspace_bridge import create_threads


CLI_SECRET = "private plugin argv"
ENV_SECRET = "private plugin environment λ"
KEY = "probe_fixture"
NAME = "Reviewed probe"


def select_plugin(port, exchange, folder, owner=OWNER, *, status=200):
    receipt = bridge(port, "extensions:importPlugin", owner)
    details = folder.stat()
    put_private(exchange / "folder-reply", json.dumps({
        "id": receipt, "kind": "verified-directory", "path": str(folder),
        "identity": f"{details.st_dev}:{details.st_ino}",
    }).encode())
    result = bridge(port, "extensions:pollPlugin", owner, receipt, status=status)
    return result["root"] if result else None


def seed(root, home, profile, *, scenario="happy"):
    folder = private_dir(root / "reviewed plugin λ")
    program = private_dir(folder / "bin") / "fixture-server"
    source = Path(__file__).with_name("mcp_stdio_server.py")
    program.write_text(f"#!{Path(sys.executable).resolve()} -I\n" + source.read_text())
    program.chmod(0o700)
    journal = folder / "child.jsonl"
    marker = folder / "unreviewed journal"
    fixture = Fixture(profile, home, journal, program, marker)
    identifier = "plugin-" + sha256(str(folder).encode()).hexdigest()[:24]
    server_id = f"plugin.{identifier}.{KEY}"
    manifest = folder / ".codex-plugin/plugin.json"
    config = folder / "configuration/stdio.json"
    write_json(manifest, {"name": NAME, "mcpServers": "./configuration/stdio.json"})
    declaration = {"type": "stdio", "command": "./bin/fixture-server",
                   "args": ["${PLUGIN_ROOT}/child.jsonl", scenario, CLI_SECRET],
                   "env": {"MCP_FIXTURE_VALUE": ENV_SECRET + " ${CLAUDE_PLUGIN_ROOT}",
                           "ANTIMATTER_WORKSPACE": "ignored fixture request"}}
    write_json(config, {"mcpServers": {KEY: declaration}})
    lookalike = home / ".beholder/mcp" / server_id / "dist/index.js"
    lookalike.parent.mkdir(parents=True)
    lookalike.write_text("#! /usr/bin/false\n")
    put_private(fixture.config, json.dumps({"version": 1, "servers": [{
        "id": server_id, "name": "Unreviewed lookalike", "enabled": True,
        "command": str(program), "args": [str(marker), "happy", TOOL_SECRET],
    }]}).encode())
    return folder, manifest, config, declaration, fixture, server_id


def digest(manifest, declaration):
    return sha256((".codex-plugin/plugin.json\n" + manifest.read_text() +
                   "\nconfiguration/stdio.json\n" + declaration.read_text()).encode()).hexdigest()


def verify(bundle, root):
    profile = private_dir(root / "profile")
    exchange = private_dir(root / "exchange")
    env = private_env(root / "runtime") | {
        "ANTIMATTER_STATE_DIR": str(profile), "ANTIMATTER_FOLDER_EXCHANGE": str(exchange),
        "MCP_AMBIENT_SENTINEL": "private ambient fixture", "OPENAI_API_KEY": "private synthetic ambient key",
    }
    home = Path(env["HOME"])
    folder, manifest, config, declaration, fixture, server = seed(root, home, profile)
    saved = fixture.config.read_bytes()
    registry = profile / "extensions.json"
    reviewed = digest(manifest, config)
    page = "reviewed-plugin-fixture"
    prompt = "A read-only workspace request."

    def approved(port, fingerprint=reviewed):
        assert bridge(port, "extensions:setPluginEnabled", OWNER, server.split(".")[1], True, fingerprint)["enabled"]
        assert server in managed_rows(port)

    def ready(port, tool="read_fixture"):
        def match():
            row = managed_rows(port).get(server)
            return row if row and row["connected"] and tool in {item["name"] for item in row["tools"]} else None
        return until(match, "ready reviewed plugin catalog", timeout=18)

    def connect(port, number):
        assert bridge(port, "mcp:connect", server, OWNER) is True
        current = wait_child(fixture, number)
        assert current["cwd"] == current["workspace"] == current["coding_workspace"] == str(folder)
        assert current["home"] == str(home)
        assert current["literal"] == CLI_SECRET and current["value"] == ENV_SECRET + " " + str(folder) and not current["inherited"]
        return current

    with packaged_server(bundle, root, env, use_fixture_exchange=True) as port:
        put_private(exchange / "window-authority", OWNER.encode())
        bridge(port, "setup:complete")
        assert server not in managed_rows(port)
        reject(port, "mcp:connect", 422, server, OWNER)
        registered = select_plugin(port, exchange, folder)
        assert not registered["enabled"] and registered["fingerprint"] == reviewed
        [summary] = registered["servers"]
        assert summary == {"id": server, "name": KEY, "command": str(fixture.program),
                           "args": [str(fixture.journal), "happy", CLI_SECRET],
                           "envNames": ["ANTIMATTER_WORKSPACE", "MCP_FIXTURE_VALUE"]}, summary
        assert ENV_SECRET not in json.dumps(registered, ensure_ascii=False)
        for args in ((None,), (None, None, "a" * 48)):
            [projected] = bridge(port, "extensions:catalog", *args)["plugins"]
            assert projected["servers"] == [dict(summary, command="", args=[])]
        [private] = bridge(port, "extensions:catalog", None, None, OWNER)["plugins"]
        assert private["servers"] == [summary]
        assert not fixture.children and not fixture.passive_marker.exists()
        assert server not in managed_rows(port)
        reject(port, "mcp:connect", 422, server, OWNER)
        reject(port, "extensions:setPluginEnabled", 422, OWNER, registered["id"], True, "f" * 64)
        reject(port, "extensions:setPluginEnabled", 403, "a" * 48, registered["id"], True, reviewed)
        approved(port)
        row = managed_rows(port)[server]
        assert row["catalogKind"] == "plugin" and row["name"] == f"{NAME}: {KEY}"
        assert row["canConnect"] and row["enabled"] and not row["canConfigure"]
        assert not row["connected"] and not row["tools"] and not fixture.children
        reject(port, "mcp:connect", 403, server, "a" * 48)
        reject(port, "mcp:refresh", 403, server, "a" * 48)
        reject(port, "mcp:setEnabled", 404, server, False, OWNER)
        reject(port, "mcp:setToolEnabled", 404, server, "read_fixture", False, OWNER)

        first = connect(port, 1)
        connected = ready(port)
        assert all(item["enabled"] for item in connected["tools"])
        assert_redacted(connected, fixture)
        assert CLI_SECRET not in json.dumps(connected) and ENV_SECRET not in json.dumps(connected, ensure_ascii=False)
        assert bridge(port, "mcp:refresh", server, OWNER) is True
        ready(port, "refreshed_fixture")
        assert len(fixture.children) == 1 and process_identity(first["pid"]) == first["start_ticks"]
        reject(port, "mcp:call", 501, server, "read_fixture", {}, OWNER)
        with provider({prompt: []}) as (url, seen):
            create_threads(port, "project")
            choose(port, exchange, "project", private_dir(root / "confirmed workspace"))
            source = add_source(port, url, MODEL)
            assert bridge(port, "chat:renderer-ready", OWNER, page)
            threads = bridge(port, "conversations:load")
            threads["threads"][0]["accessMode"] = "read"
            bridge(port, "conversations:save", threads)
            payload = prepare(port, source, prompt, "read-only-plugin-catalog", "project") | {"accessMode": "read"}
            request = bridge(port, "chat:stream", payload, OWNER, page)
            wait_for_update(port, request, 0, lambda update: update["phase"] == "complete")
            offered = {tool["function"]["name"] for tool in seen[prompt][0].get("tools", [])}
            assert offered and not any("probe_fixture" in name or "read_fixture" in name for name in offered)
            assert len(fixture.children) == 1

        # Changing the declaration on disk revokes the actor even with no Tools traffic.
        write_json(config, {"mcpServers": {KEY: declaration | {"env": declaration["env"] | {"ADDITION": "new"}}}})
        wait_gone(first)
        assert server not in managed_rows(port)
        assert not json.loads(registry.read_text())["plugins"][0]["enabled"]
        reject(port, "mcp:refresh", 422, server, OWNER)
        reject(port, "mcp:connect", 422, server, OWNER)
        reject(port, "extensions:setPluginEnabled", 422, OWNER, registered["id"], True, reviewed)

        approved(port, digest(manifest, config))
        second = connect(port, 2)
        ready(port)
        assert not bridge(port, "extensions:setPluginEnabled", OWNER, registered["id"], False)["enabled"]
        wait_gone(second)
        assert len(fixture.children) == 2 and server not in managed_rows(port)
        assert fixture.config.read_bytes() == saved
        approved(port, digest(manifest, config))
        third = connect(port, 3)
        ready(port)
        registry.chmod(0o644)
        wait_gone(third)
        assert server not in managed_rows(port)
        reject(port, "mcp:connect", 422, server, OWNER)
        registry.chmod(0o600)

        original = fixture.program.with_suffix(".orig")
        fixture.program.rename(original)
        fixture.program.symlink_to(original)
        reject(port, "mcp:connect", 422, server, OWNER)
        assert server not in managed_rows(port) and len(fixture.children) == 3
        fixture.program.unlink()
        original.rename(fixture.program)
        approved(port, digest(manifest, config))
        shutdown_child = connect(port, 4)
        ready(port)
        assert all(item["method"] in {"initialize", "notifications/initialized", "tools/list"} for item in fixture.messages)
    wait_gone(shutdown_child)
    with packaged_server(bundle, root, env, use_fixture_exchange=True) as port:
        row = managed_rows(port)[server]
        assert row["canConnect"] and not row["connected"] and not row["tools"]
        assert len(fixture.children) == 4
    assert fixture.config.read_bytes() == saved and not fixture.passive_marker.exists()
    print("Reviewed plugin MCP passed import, approval, explicit Connect, refresh, live revocation and private metadata checks.")


if __name__ == "__main__":
    parser = ArgumentParser(description=__doc__)
    parser.add_argument("--package", type=Path, required=True)
    options = parser.parse_args()
    with TemporaryDirectory(prefix="am-reviewed-plugin-", dir="/tmp") as scratch:
        verify(options.package.resolve(strict=True), Path(scratch))
