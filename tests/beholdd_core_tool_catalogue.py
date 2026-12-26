#!/usr/bin/env python3
"""Check the configured Beholdd wire catalogue and omitted-tool handling in packaged Chat."""

from argparse import ArgumentParser
import json
from pathlib import Path
from tempfile import TemporaryDirectory

from chat_partial_recovery import prepare
from elf_package import bridge, packaged_server, private_env
from image_preview import choose
from local_chat import MODEL, wait_for_update
from mcp_stdio import SERVER, seed, wait_row
from memory_tools import call, provider
from movie_media import private_dir, put_private
from movie_workbench import OWNER
from workspace_bridge import create_threads


NATIVE = "beholdd-fixture"
PLAIN = "generic-fixture"
VALID = "stdio-fixture__read_fixture"
OMITTED = "stdio-fixture__compound_fixture"
PAGE = "native-beholdd-tools"


def seed_tool_catalogue(root, home, profile):
    fixture = seed(root, home, profile)
    source = fixture.program.read_text()
    simple = '{"subject": {"type": "string"}}'
    constrained = '{"subject": {"type": "string", "minLength": 1, "maxLength": 24}, ' \
                  '"tags": {"type": "array", "items": {"type": "string", "enum": ["lookup", "metadata"], "examples": ["lookup"]}, "maxItems": 2}}'
    assert source.count(simple) == 1
    source = source.replace(simple, constrained)
    page_two = 'tool("disabled_fixture", "Inspect the second synthetic tool.")'
    compound = 'dict(tool("compound_fixture", "Unsupported compound fixture."), ' \
               'inputSchema={"type": "object", "properties": {"subject": {"oneOf": [{"type": "string"}, {"type": "integer"}]}}})'
    assert source.count(page_two) == 1
    put_private(fixture.program, source.replace(page_two, page_two + ", " + compound).encode())
    fixture.save("calling")
    return fixture


def verify(package, root):
    profile = private_dir(root / "profile")
    exchange = private_dir(root / "exchange")
    workspace = private_dir(root / "confirmed workspace")
    put_private(exchange / "window-authority", OWNER.encode())
    env = private_env(root / "runtime") | {
        "ANTIMATTER_STATE_DIR": str(profile), "ANTIMATTER_FOLDER_EXCHANGE": str(exchange),
    }
    fixture = seed_tool_catalogue(root, Path(env["HOME"]), profile)

    scenarios = {
        "Configured Beholdd": [[call("permitted", VALID, subject="safe fixture"), call("withheld", OMITTED, subject="must not execute")]],
        "Generic endpoint": [],
    }
    with provider(scenarios) as (url, requests), packaged_server(package, root, env, use_fixture_exchange=True) as port:
        for identifier, kind in ((NATIVE, "beholdd"), (PLAIN, "openai-compatible")):
            bridge(port, "providers:add", {"id": identifier, "name": identifier, "kind": kind, "baseUrl": url,
                   "protocol": "openai-chat", "apiKey": "", "models": [{"id": MODEL, "name": "Disposable mock model"}]})
        create_threads(port, "project")
        choose(port, exchange, "project", workspace)
        bridge(port, "mcp:connect", SERVER, OWNER)
        wait_row(port, lambda row: row["connected"], "native MCP catalogue")
        assert bridge(port, "chat:renderer-ready", OWNER, PAGE)

        def start(identifier, prompt, run_id):
            payload = prepare(port, {"id": identifier, "models": [{"id": MODEL}]}, prompt, run_id, "project")
            payload["accessMode"] = "full"
            document = bridge(port, "conversations:load")
            document["threads"][0]["accessMode"] = "full"
            bridge(port, "conversations:save", document)
            admitted = bridge(port, "chat:stream", payload, OWNER, PAGE)
            return wait_for_update(port, admitted, 0, lambda update: update["phase"] in ("complete", "failed"))

        def catalogue(prompt):
            return {item["function"]["name"]: item["function"]["parameters"] for item in requests[prompt][0]["tools"]}

        result = start(NATIVE, "Configured Beholdd", "beholdd-round")
        assert result["phase"] == "complete", result
        core = catalogue("Configured Beholdd")
        assert OMITTED not in core and VALID in core, core
        assert core[VALID]["properties"] == {
            "subject": {"type": "string"}, "tags": {"type": "array", "items": {"type": "string", "enum": ["lookup", "metadata"]}},
        }
        executed = [row["params"]["name"] for row in fixture.messages if row["method"] == "tools/call"]
        assert executed == ["read_fixture"], executed
        assert len(requests["Configured Beholdd"]) == 2
        assert "withheld" not in json.dumps(requests["Configured Beholdd"][1]["messages"])

        result = start(PLAIN, "Generic endpoint", "generic-round")
        assert result["phase"] == "complete", result
        generic = catalogue("Generic endpoint")
        assert generic[VALID]["properties"]["subject"]["maxLength"] == 24
        assert generic[VALID]["properties"]["tags"]["items"]["examples"] == ["lookup"]
        assert generic[OMITTED]["properties"]["subject"]["oneOf"] == [{"type": "string"}, {"type": "integer"}]


if __name__ == "__main__":
    parser = ArgumentParser(description=__doc__)
    parser.add_argument("--package", required=True, type=Path)
    options = parser.parse_args()
    with TemporaryDirectory(prefix="am-beholdd-tools-") as folder:
        verify(options.package.resolve(strict=True), Path(folder))
    print("Packaged Beholdd accepted the projected catalogue, and Chat executed only its admitted tool.")
