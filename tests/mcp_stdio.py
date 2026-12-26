#!/usr/bin/env python3
"""Qualify the loopback desktop bridge and supervised local MCP stdio lifecycle."""

from argparse import ArgumentParser
from dataclasses import dataclass
import json
from pathlib import Path
import shutil
import sys
from tempfile import TemporaryDirectory
import time

HERE = Path(__file__).resolve().parent
from desktop_window_actions import reject, until
from elf_package import bridge, packaged_server, private_env
from movie_media import private_dir, put_private
from movie_workbench import OWNER
from mcp_stdio_server import CURSOR, PRIVATE_METADATA, PROTOCOL_SECRET, STDERR_SECRET, process_identity


SERVER = "stdio-fixture"
SERVER_NAME = "Saved stdio fixture"
TOOL_SECRET = "private-fixture-argument \"quoted\" $(fixture-no-shell)"
CONFIG_VALUE = "saved-fixture-env"
CHANGED_VALUE = "changed-fixture-env"
PASSIVE = "beholder.passive"
INITIAL_TOOLS = {"read_fixture", "disabled_fixture"}
READ_SCHEMA = {"type": "object", "properties": {"subject": {"type": "string"}}, "additionalProperties": False}


@dataclass(frozen=True)
class Fixture:
    profile: Path
    home: Path
    journal: Path
    program: Path
    passive_marker: Path

    @property
    def config(self):
        return self.profile / "mcp-servers.json"

    @property
    def rows(self):
        if not self.journal.exists():
            return []
        return [json.loads(line) for line in self.journal.read_text().splitlines() if line]

    @property
    def children(self):
        return [row for row in self.rows if row["event"] == "start"]

    @property
    def messages(self):
        return [row for row in self.rows if row["event"] == "receive"]

    def save(self, scenario="happy", *, value=CONFIG_VALUE):
        server = {"id": SERVER, "name": SERVER_NAME, "enabled": True, "command": str(Path(sys.executable).resolve()),
                  "args": ["-I", "-u", str(self.program), str(self.journal), scenario, TOOL_SECRET],
                  "env": {"MCP_FIXTURE_VALUE": value, "ANTIMATTER_WORKSPACE": "untrusted-directory-from-config",
                          "CODING_WORKSPACE_PATH": "untrusted-directory-from-config"},
                  "disabledTools": ["disabled_fixture"]}
        rows = [server, dict(server, id="disabled-fixture", name="Disabled fixture", enabled=False),
                dict(server, id="plugin.fixture", name="Managed fixture"),
                dict(server, id="ambiguous-fixture", name="Ambiguous fixture"),
                dict(server, id="ambiguous-fixture", name="Conflicting duplicate")]
        supplied = json.dumps({"version": 1, "servers": rows}, ensure_ascii=False).encode()
        stage = self.config.with_suffix(".stage")
        put_private(stage, supplied)
        stage.replace(self.config)
        return supplied

    def release_page(self):
        self.journal.with_suffix(".publish").touch()


def seed(room, home, profile):
    fixtures = private_dir(room / "local MCP fixtures")
    program = fixtures / "stdio fixture λ.py"
    shutil.copyfile(HERE / "mcp_stdio_server.py", program)
    program.chmod(0o600)
    marker = fixtures / "unexpected-installed-launch"
    passive = home / ".beholder/mcp" / PASSIVE / "dist/index.js"
    passive.parent.mkdir(mode=0o700, parents=True)
    # This is a marker-only passive catalog entry. It must never be executed.
    passive.write_text(f"#!/usr/bin/python3\nopen({str(marker)!r}, 'w').close()\n")
    passive.chmod(0o700)
    return Fixture(profile, home, fixtures / "private-child-protocol.jsonl", program, marker)


def managed_rows(port, owner=OWNER):
    rows = bridge(port, "mcp:list", owner)
    assert isinstance(rows, list)
    return {row["id"]: row for row in rows}


def managed_row(port, owner=OWNER):
    return managed_rows(port, owner)[SERVER]


def wait_row(port, condition, description, *, owner=OWNER):
    def matches():
        row = managed_row(port, owner)
        return row if condition(row) else None
    return until(matches, description, timeout=18)


def wait_child(fixture, number):
    children = until(lambda: fixture.children if len(fixture.children) >= number else None,
                     f"exact launch count {number}", timeout=15)
    assert len(children) == number
    return children[-1]


def wait_gone(child):
    until(lambda: process_identity(child["pid"]) != child["start_ticks"], "verified MCP child reaped", timeout=15)


def idle(port, fixture, expected):
    for _ in range(3):
        managed_rows(port)
        time.sleep(.1)
        assert len(fixture.children) == expected and not fixture.passive_marker.exists()


def assert_redacted(metadata, fixture):
    raw = json.dumps(metadata, ensure_ascii=False)
    for hidden in (TOOL_SECRET, CONFIG_VALUE, CHANGED_VALUE, PRIVATE_METADATA, STDERR_SECRET, PROTOCOL_SECRET,
                   "MCP_AMBIENT_SENTINEL", "untrusted-directory-from-config", str(fixture.program),
                   str(fixture.journal), "outputSchema", "instructions", "malformed advisory value"):
        assert hidden not in raw, hidden


def assert_tools(row, first):
    assert row["connected"] and not row["connecting"] and row["error"] is None
    assert row["serverInfo"] == {"name": "Fixture stdio λ", "version": "1.2.3"}
    tools = {tool["name"]: tool for tool in row["tools"]}
    assert set(tools) == {first, "disabled_fixture"}
    assert tools[first] == {
        "name": first, "description": "Read synthetic metadata λ.", "inputSchema": READ_SCHEMA, "enabled": True,
        "annotations": {"title": "Read fixture", "readOnlyHint": True, "destructiveHint": False},
    }
    assert tools["disabled_fixture"]["enabled"] is False and "annotations" not in tools["disabled_fixture"]


def assert_environment(child, fixture, *, value=CONFIG_VALUE):
    assert child["literal"] == TOOL_SECRET and child["value"] == value
    assert child["cwd"] == child["home"] == child["workspace"] == child["coding_workspace"] == str(fixture.home)
    assert not child["inherited"], "the explicit environment inherited ambient credentials"
    assert child["start_ticks"] is not None


def verify(package, room, *, basic=False):
    profile = private_dir(room / "profile")
    exchange = private_dir(room / "window")
    env = private_env(room / "runtime") | {"ANTIMATTER_STATE_DIR": str(profile), "ANTIMATTER_FOLDER_EXCHANGE": str(exchange),
                                          "MCP_AMBIENT_SENTINEL": "ambient fixture secret",
                                          "OPENAI_API_KEY": "ambient synthetic API key", "SSH_AUTH_SOCK": str(room / "unused-socket")}
    fixture = seed(room, Path(env["HOME"]), profile)
    baseline = fixture.save("gated")
    with packaged_server(package, room, env, use_fixture_exchange=True) as port:
        put_private(exchange / "window-authority", OWNER.encode())
        bridge(port, "setup:complete")
        reject(port, "mcp:list", 403, "a" * 48)
        reject(port, "mcp:connectEnabled", 403, "a" * 48)
        reject(port, "mcp:connectEnabled", 403)
        for channel in ("mcp:connect", "mcp:refresh", "mcp:disconnect"):
            reject(port, channel, 403, SERVER, "a" * 48)
            reject(port, channel, 403, SERVER)
        for identifier in (PASSIVE, "disabled-fixture", "plugin.fixture", "ambiguous-fixture", "antimatter", "../arbitrary"):
            reject(port, "mcp:connect", 422, identifier, OWNER)
        rows = managed_rows(port)
        assert set(rows) == {"antimatter", SERVER, "disabled-fixture", "ambiguous-fixture", PASSIVE}
        assert rows["antimatter"]["catalogKind"] == "native"
        assert rows[PASSIVE]["catalogKind"] == "installed"
        assert rows[SERVER]["canConnect"] and not rows[SERVER]["connected"] and rows[SERVER]["tools"] == []
        assert all(not rows[key]["canConnect"] for key in rows if key != SERVER)
        assert_redacted(rows, fixture)
        idle(port, fixture, 0)

        started = {row["id"]: row for row in bridge(port, "mcp:connectEnabled", OWNER)}
        assert set(started) == set(rows)
        assert started[SERVER]["connecting"]
        assert all(not row["connecting"] for key, row in started.items() if key != SERVER)
        child = wait_child(fixture, 1)
        assert_environment(child, fixture)
        until(lambda: len(fixture.messages) == 4, "second MCP catalog page requested")
        gated = managed_row(port)
        assert not gated["connected"] and gated["connecting"] and not gated["tools"] and gated["serverInfo"] is None
        assert [(row["method"], row["params"]) for row in fixture.messages[1:]] == [
            ("notifications/initialized", {}), ("tools/list", {}), ("tools/list", {"cursor": CURSOR})]
        fixture.release_page()
        ready = wait_row(port, lambda row: row["connected"], "published two-page MCP catalog")
        assert_tools(ready, "read_fixture")
        assert_redacted(ready, fixture)
        assert fixture.config.read_bytes() == baseline
        assert next(row for row in bridge(port, "mcp:connectEnabled", OWNER) if row["id"] == SERVER)["connected"]
        reject(port, "mcp:call", 501, SERVER, "read_fixture", {"subject": "do not execute"}, OWNER)
        assert bridge(port, "mcp:refresh", SERVER, OWNER) is True
        changed = wait_row(port, lambda row: "refreshed_fixture" in {tool["name"] for tool in row["tools"]},
                           "one explicit re-enumeration on the same session")
        assert_tools(changed, "refreshed_fixture")
        assert len(fixture.children) == 1 and len(fixture.messages) == 6
        assert {row["method"] for row in fixture.messages} == {"initialize", "notifications/initialized", "tools/list"}
        assert fixture.config.read_bytes() == baseline
        assert bridge(port, "mcp:disconnect", SERVER, OWNER) is True
        wait_gone(child)
        assert any(row["event"] == "eof" and row["pid"] == child["pid"] for row in fixture.rows)
        idle(port, fixture, 1)
        disconnected = managed_row(port)
        assert not disconnected["connected"] and not disconnected["tools"] and disconnected["serverInfo"] is None

        if basic:
            return

        for count, (scenario, messages) in enumerate((
            ("wrong-id", ("unexpected response",)), ("cursor-loop", ("pagination",)), ("oversize", ("limit", "oversized")),
            ("error", ("rejected a request",)),
        ), start=2):
            fixture.save(scenario)
            assert bridge(port, "mcp:connect", SERVER, OWNER) is True
            rejected = wait_child(fixture, count)
            invalid = wait_row(port, lambda row: bool(row["error"]), f"sanitized refusal for {scenario}")
            assert any(message in invalid["error"] for message in messages), invalid
            assert not invalid["connected"] and not invalid["connecting"] and invalid["tools"] == [] and invalid["serverInfo"] is None
            assert_redacted(invalid, fixture)
            wait_gone(rejected)
            # A failed discovery cannot start over on the next read.
            idle(port, fixture, count)

        fixture.save("stubborn")
        assert bridge(port, "mcp:connect", SERVER, OWNER) is True
        stubborn = wait_child(fixture, 6)
        wait_row(port, lambda row: row["connected"], "stubborn fixture ready")
        assert bridge(port, "mcp:disconnect", SERVER, OWNER) is True
        wait_gone(stubborn)

        fixture.save()
        assert bridge(port, "mcp:connect", SERVER, OWNER) is True
        original = wait_child(fixture, 7)
        wait_row(port, lambda row: row["connected"], "original config session ready")
        fixture.save(value=CHANGED_VALUE)
        # Do not poll the MCP bridge until the actor has actually closed the old
        # child. A stale process or tool list must not depend on the Tools page.
        wait_gone(original)
        invalid = managed_row(port)
        assert not invalid["connected"] and invalid["tools"] == [] and "changed" in (invalid["error"] or "").lower()
        idle(port, fixture, 7)
        assert bridge(port, "mcp:connect", SERVER, OWNER) is True
        replacement = wait_child(fixture, 8)
        assert_environment(replacement, fixture, value=CHANGED_VALUE)
        assert_tools(wait_row(port, lambda row: row["connected"], "explicitly reconnected"), "read_fixture")

    wait_gone(replacement)
    assert not fixture.passive_marker.exists()
    assert not any(row["method"] == "tools/call" for row in fixture.messages)


if __name__ == "__main__":
    parser = ArgumentParser(description=__doc__)
    parser.add_argument("--package", type=Path, required=True)
    parser.add_argument("--basic", action="store_true", help="Only exercise the normal connect/refresh/disconnect path.")
    options = parser.parse_args()
    with TemporaryDirectory(prefix="am-mcp-stdio-", dir="/tmp") as folder:
        verify(options.package.resolve(strict=True), Path(folder), basic=options.basic)
    print("Packaged authenticated MCP stdio discovery, isolation, bounds and child lifecycle passed.")
