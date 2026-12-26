#!/usr/bin/env python3
"""Verify that ordinary native Chat calls reviewed plugin tools through a separate local child."""

from argparse import ArgumentParser
import json
from pathlib import Path
import re
from tempfile import TemporaryDirectory
from threading import Event

from chat_partial_recovery import prepare
from desktop_window_actions import reject, until
from elf_package import bridge, packaged_server, private_env
from image_preview import choose
from local_chat import MODEL, add_source, start_payload, wait_for_update
from local_skill_plugins import write_json
from mcp_chat import LEAK, final, first_tool
from mcp_stdio import managed_rows, wait_child, wait_gone
from mcp_stdio_server import process_identity
from memory_tools import call, provider
from movie_media import private_dir, put_private
from movie_workbench import OWNER
from reviewed_plugin_mcp import KEY, NAME, digest, seed, select_plugin
from workspace_bridge import create_threads


PAGE = "managed-mcp-chat-fixture"
TOOL = "read_fixture"
PAUSED = "Stale discovery generation"
BEFORE = "Before Connect"
UNATTENDED = "Unattended workspace"
READ = "Read only"
ASK = "Ask for the reviewed plugin"
FULL = "Full access in the confirmed workspace"
DECLINED = "Decline the reviewed plugin"
PATH_CHANGED = "Plugin-relative program replaced before approval"
DISABLED = "Disable while the isolated call is open"
CHANGED = "Change config while result is pending"


def offered(seen, prompt, round_index=0):
    return {entry["function"]["name"]: entry["function"] for entry in seen[prompt][round_index].get("tools", [])}


def model_tool_output(seen, prompt):
    return next(item["content"] for item in seen[prompt][-1]["messages"] if item["role"] == "tool")


def verify(package, room):
    profile = private_dir(room / "profile")
    exchange = private_dir(room / "exchange")
    workspace = private_dir(room / "confirmed chat workspace")
    put_private(exchange / "window-authority", OWNER.encode())
    env = private_env(room / "native") | {
        "ANTIMATTER_STATE_DIR": str(profile), "ANTIMATTER_FOLDER_EXCHANGE": str(exchange),
        "MCP_AMBIENT_SENTINEL": "synthetic ambient plugin test",
    }
    home = Path(env["HOME"])
    folder, manifest, config, declaration, fixture, server = seed(room, home, profile, scenario="calling")
    route = re.sub(r"[^A-Za-z0-9_-]", "_", f"{server}__{TOOL}")[:64]
    outcomes = {name: [[call("fixture-call", route, subject=subject)]] for name, subject in (
        (ASK, "the approved plugin value"),
        (FULL, "the full-access plugin value"),
        (DECLINED, "the declined value"),
        (PAUSED, "must not reach a reconnected process"),
        (PATH_CHANGED, "must not run through a substituted executable"),
        (DISABLED, LEAK),
        (CHANGED, LEAK),
    )}
    outcomes.update({name: [] for name in (BEFORE, UNATTENDED, READ)})
    paused = Event()
    release = Event()

    def before_response(name, index):
        if name == PAUSED and index == 0:
            paused.set()
            assert release.wait(timeout=12), "Stale discovery fixture never released the synthetic model."

    with provider(outcomes, before_response=before_response) as (url, seen), packaged_server(
        package, room, env, use_fixture_exchange=True,
    ) as port:
        bridge(port, "setup:complete")
        plugin = select_plugin(port, exchange, folder)
        identifier = plugin["id"]

        def enable():
            reviewed = digest(manifest, config)
            assert bridge(port, "extensions:setPluginEnabled", OWNER, identifier, True, reviewed)["enabled"]

        def disable():
            assert not bridge(port, "extensions:setPluginEnabled", OWNER, identifier, False)["enabled"]

        def connect(number):
            assert bridge(port, "mcp:connect", server, OWNER)
            child = wait_child(fixture, number)
            until(lambda: managed_rows(port)[server]["connected"], "discovery child ready")
            assert child["cwd"] == child["workspace"] == str(folder)
            return child

        def start(prompt, mode):
            before = bridge(port, "conversations:load")
            before["threads"][0]["accessMode"] = mode
            bridge(port, "conversations:save", before)
            payload = prepare(port, source, prompt, "plugin-" + str(len(seen)), "project") | {"accessMode": mode}
            return bridge(port, "chat:stream", payload, OWNER, PAGE)

        def waiting(turn):
            state = wait_for_update(port, turn, 0, lambda update: first_tool(update, "pending") is not None)
            pending = first_tool(state, "pending")
            assert pending["serverId"] == server and pending["serverName"] == f"{NAME}: {KEY}"
            assert pending["toolName"] == TOOL and pending["tier"] == "write"
            return pending["approvalId"]

        def approve(turn, approval, choice=True, owner=OWNER, page=PAGE):
            return bridge(port, "tools:approve", turn["id"], turn["receipt"], approval, choice, owner, page)

        def isolated(number, subject):
            child = wait_child(fixture, number)
            assert child["cwd"] == child["workspace"] == child["coding_workspace"] == str(workspace)
            assert child["home"] == str(home) and not child["inherited"]
            until(lambda: any(entry["pid"] == child["pid"] and entry["method"] == "tools/call"
                              and entry["params"] == {"name": TOOL, "arguments": {"subject": subject}}
                              for entry in fixture.messages), "independent child received the approved call")
            return child

        def assert_revoked(turn, prompt):
            failed = first_tool(final(port, turn), "failed")
            assert failed and "changed" in failed["result"], failed
            assert "Fixture returned" not in model_tool_output(seen, prompt)
            assert route not in offered(seen, prompt, -1)

        create_threads(port, "project")
        choose(port, exchange, "project", workspace)
        source = add_source(port, url, MODEL)
        assert bridge(port, "chat:renderer-ready", OWNER, PAGE)
        enable()
        final(port, start(BEFORE, "full"))
        assert route not in offered(seen, BEFORE) and not fixture.children
        discovery = connect(1)
        final(port, start(READ, "read"))
        assert route not in offered(seen, READ)
        unattended = bridge(port, "chat:stream", start_payload(source, "unattended-plugin", UNATTENDED)
                            | {"threadId": "project", "accessMode": "full"})
        final(port, unattended)
        assert route not in offered(seen, UNATTENDED) and len(fixture.children) == 1

        ask = start(ASK, "ask")
        approval = waiting(ask)
        assert offered(seen, ASK)[route]["parameters"]["properties"] == {"subject": {"type": "string"}}
        reject(port, "tools:approve", 403, ask["id"], ask["receipt"], approval, True, "0" * 48, PAGE)
        assert not approve(ask, approval, page="some-background-page") and len(fixture.children) == 1
        assert approve(ask, approval)
        assert not approve(ask, approval)
        first = isolated(2, "the approved plugin value")
        assert first_tool(final(port, ask), "done") is not None
        assert "Fixture returned the approved plugin value" in model_tool_output(seen, ASK)
        wait_gone(first)

        full = start(FULL, "full")
        second = isolated(3, "the full-access plugin value")
        full_state = final(port, full)
        assert first_tool(full_state, "pending") is None and first_tool(full_state, "done") is not None
        wait_gone(second)

        declined = start(DECLINED, "ask")
        assert approve(declined, waiting(declined), False)
        assert first_tool(final(port, declined), "denied") is not None and len(fixture.children) == 3

        stale = start(PAUSED, "full")
        try:
            assert paused.wait(timeout=5) and route in offered(seen, PAUSED)
            assert bridge(port, "mcp:disconnect", server, OWNER)
            wait_gone(discovery)
            rediscovered = connect(4)
        finally:
            release.set()
        assert_revoked(stale, PAUSED)
        assert len(fixture.children) == 4

        pending = start(PATH_CHANGED, "ask")
        prior_approval = waiting(pending)
        program = fixture.program
        relocated = program.with_suffix(".real")
        program.rename(relocated)
        program.symlink_to(relocated)
        assert_revoked(pending, PATH_CHANGED)
        assert not approve(pending, prior_approval) and len(fixture.children) == 4
        wait_gone(rediscovered)
        reject(port, "mcp:connect", 422, server, OWNER)
        program.unlink()
        relocated.rename(program)
        enable()
        rediscovered = connect(5)

        disabled = start(DISABLED, "full")
        held = isolated(6, LEAK)
        disable()
        # The child is still waiting on its private release file. Reap it
        # through background revocation before requesting another Chat event.
        until(lambda: process_identity(held["pid"]) != held["start_ticks"], "isolated call promptly reaped", timeout=4)
        assert_revoked(disabled, DISABLED)
        wait_gone(rediscovered)
        assert not fixture.journal.with_suffix(".complete").exists()
        enable()
        rediscovered = connect(7)

        changed = start(CHANGED, "full")
        buffered = isolated(8, LEAK)
        write_json(config, {"mcpServers": {KEY: declaration | {"env": declaration["env"] | {"CHANGED": "fixture"}}}})
        fixture.journal.with_suffix(".complete").touch()
        assert_revoked(changed, CHANGED)
        wait_gone(buffered)
        wait_gone(rediscovered)
        assert server not in managed_rows(port)
        assert len(fixture.children) == 8 and not fixture.passive_marker.exists()
        assert sum(line["method"] == "tools/call" for line in fixture.messages) == 4
    print("Managed MCP Chat passed Ask, Full, workspace ownership, discovery generation, and live revocation.")


if __name__ == "__main__":
    parser = ArgumentParser(description=__doc__)
    parser.add_argument("--package", type=Path, required=True)
    args = parser.parse_args()
    with TemporaryDirectory(prefix="am-reviewed-mcp-chat-", dir="/tmp") as scratch:
        verify(args.package.resolve(strict=True), Path(scratch))
