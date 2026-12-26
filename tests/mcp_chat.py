#!/usr/bin/env python3
"""Exercise an approved Chat tool on a distinct workspace-scoped local MCP connection."""

from argparse import ArgumentParser
from http.server import BaseHTTPRequestHandler
import json
from pathlib import Path
from tempfile import TemporaryDirectory

from chat_partial_recovery import prepare
from desktop_window_actions import reject, until
from elf_package import bridge, packaged_server, private_env
from hosted_chat import KEY as FIXTURE_KEY, MODEL as HOSTED, probe_input, tls_server
from image_preview import choose
from local_chat import MODEL, add_source, start_payload, wait_for_update
from mcp_stdio import SERVER, SERVER_NAME, seed, wait_child, wait_gone, wait_row
from mcp_stdio_server import PRIVATE_METADATA
from memory_tools import call, provider
from movie_media import private_dir, put_private
from movie_workbench import OWNER
from responses_memory_tools import answer as responses_text, call as responses_call, response as responses_result
from workspace_bridge import create_threads

PAGE = "mcp-desktop-chat"
TOOL = "stdio-fixture__read_fixture"
LEAK = "Wait for cancelled result"


def first_tool(state, status):
    return next((value for event in state["events"] if event["kind"] == "tool"
                 and (value := json.loads(event["content"]))["status"] == status), None)


def final(port, receipt):
    return wait_for_update(port, receipt, 0, lambda update: update["phase"] == "complete")


def verify(package, root):
    profile = private_dir(root / "profile")
    exchange = private_dir(root / "window")
    folder = private_dir(root / "confirmed folder")
    put_private(exchange / "window-authority", OWNER.encode())
    env = private_env(root / "env") | {
        "ANTIMATTER_STATE_DIR": str(profile), "ANTIMATTER_FOLDER_EXCHANGE": str(exchange),
        "MCP_AMBIENT_SENTINEL": "fixture-ambient", "ANTIMATTER_KEYRING": "off",
    }
    fixture = seed(root, Path(env["HOME"]), profile)
    fixture.save("calling")
    scenarios = {name: [[call("call-fixture", TOOL, subject=value)]] for name, value in (
        ("Approved", "the approved value"),
        ("Declined", "the declined value"),
        ("Read only", "the read-only value"),
        ("Unattended", "the unattended value"),
        ("Disabled", "the disabled value"),
        ("Cancel", LEAK),
    )}
    with provider(scenarios) as (url, seen), packaged_server(package, root, env, use_fixture_exchange=True) as port:
        assert bridge(port, "mcp:connect", SERVER, OWNER)
        wait_row(port, lambda row: row["connected"], "native MCP discovery")
        first_child = wait_child(fixture, 1)
        assert first_child["cwd"] == str(fixture.home)
        create_threads(port, "project")
        choose(port, exchange, "project", folder)
        source = add_source(port, url, MODEL)
        assert bridge(port, "chat:renderer-ready", OWNER, PAGE)

        def model_result(name):
            return next(item["content"] for item in seen[name][-1]["messages"] if item["role"] == "tool")

        def offered(name):
            return {tool["function"]["name"]: tool["function"] for tool in seen[name][0].get("tools", [])}

        def start(case, mode):
            payload = prepare(port, source, case, case.lower().replace(" ", "-"), "project")
            payload["accessMode"] = mode
            document = bridge(port, "conversations:load")
            document["threads"][0]["accessMode"] = mode
            bridge(port, "conversations:save", document)
            return bridge(port, "chat:stream", payload, OWNER, PAGE)

        def waiting(receipt):
            state = wait_for_update(port, receipt, 0, lambda update: first_tool(update, "pending") is not None)
            result = first_tool(state, "pending")
            assert result["serverId"] == SERVER and result["serverName"] == SERVER_NAME
            assert result["toolName"] == "read_fixture" and result["tier"] == "write"
            return result["approvalId"]

        def approve(receipt, approval, granted=True, page=PAGE):
            return bridge(port, "tools:approve", receipt["id"], receipt["receipt"], approval, granted, OWNER, page)

        approved = start("Approved", "ask")
        approval = waiting(approved)
        assert offered("Approved")[TOOL]["parameters"]["type"] == "object"
        assert "stdio-fixture__disabled_fixture" not in offered("Approved")
        assert len(fixture.children) == 1 and not any(row["method"] == "tools/call" for row in fixture.messages)
        assert not bridge(port, "tools:approve", approved["id"], approved["receipt"], approval, True)
        reject(port, "tools:approve", 403, approved["id"], approved["receipt"], approval, True, "0" * 48, PAGE)
        assert not approve(approved, approval, page="unrelated-page")
        stored = bridge(port, "conversations:load")
        stored["threads"][0]["accessMode"] = "full"
        bridge(port, "conversations:save", stored)
        assert bridge(port, "chat:access", approved["id"], approved["receipt"], "full")
        assert waiting(approved) == approval and len(fixture.children) == 1
        assert approve(approved, approval) and not approve(approved, approval)
        response = final(port, approved)
        assert "Fixture returned the approved value" in model_result("Approved")
        assert "[image content]" in model_result("Approved") and PRIVATE_METADATA not in model_result("Approved")
        assert first_tool(response, "done") is not None
        called_by = wait_child(fixture, 2)
        assert called_by["cwd"] == called_by["workspace"] == called_by["coding_workspace"] == str(folder)
        assert called_by["home"] == str(fixture.home) and not called_by["inherited"]
        assert len([entry for entry in fixture.messages if entry["method"] == "tools/call"]) == 1
        wait_gone(called_by)

        declined = start("Declined", "ask")
        assert not approve(declined, approval)
        assert approve(declined, waiting(declined), False)
        assert first_tool(final(port, declined), "denied") is not None
        read = start("Read only", "read")
        result = final(port, read)
        assert TOOL not in offered("Read only") and first_tool(result, "running") is None
        assert len(fixture.children) == 2

        unattended = bridge(port, "chat:stream", start_payload(source, "unattended-mcp", "Unattended")
                            | {"threadId": "project", "accessMode": "full"})
        final(port, unattended)
        assert TOOL not in offered("Unattended") and len(fixture.children) == 2

        assert bridge(port, "mcp:setToolEnabled", SERVER, "read_fixture", False, OWNER)
        disabled = start("Disabled", "full")
        final(port, disabled)
        assert TOOL not in offered("Disabled") and len(fixture.children) == 2
        assert bridge(port, "mcp:setToolEnabled", SERVER, "read_fixture", True, OWNER)

        cancelled = start("Cancel", "full")
        latest = wait_child(fixture, 3)
        until(lambda: sum(packet["method"] == "tools/call" for packet in fixture.messages) == 2, "external call pending")
        assert "Fixture returned" not in json.dumps(seen["Cancel"])
        assert bridge(port, "chat:cancel", cancelled["id"], cancelled["receipt"])
        wait_gone(latest)
        assert len(seen["Cancel"]) == 1 and bridge(port, "mcp:disconnect", SERVER, OWNER)
        wait_gone(first_child)


def verify_hosted(package, root):
    root.mkdir()
    seen = {"/v1/responses": [], "/v1/messages": []}

    class Model(BaseHTTPRequestHandler):
        def log_message(self, *_args):
            pass

        def respond(self, value):
            content = json.dumps(value).encode()
            self.send_response(200)
            self.send_header("Content-Type", "application/json")
            self.send_header("Content-Length", str(len(content)))
            self.end_headers()
            self.wfile.write(content)

        def do_GET(self):
            self.respond({"data": [{"id": HOSTED}]})

        def do_POST(self):
            body = json.loads(self.rfile.read(int(self.headers["Content-Length"])))
            requests = seen[self.path]
            requests.append(body)
            assert body["model"] == HOSTED
            if self.path == "/v1/responses":
                assert self.headers.get("Authorization") == f"Bearer {FIXTURE_KEY}"
                block = (responses_call("approved-mcp", TOOL, subject="Responses")
                         if len(requests) == 1 else responses_text("Responses resumed.", "end"))
                self.respond(responses_result([block]))
            else:
                assert self.headers.get("x-api-key") == FIXTURE_KEY
                block, reason = ({"type": "tool_use", "id": "approved_mcp", "name": TOOL,
                                  "input": {"subject": "Messages"}}, "tool_use") if len(requests) == 1 else (
                    {"type": "text", "text": "Messages resumed."}, "end_turn")
                self.respond({"id": "fixture-message", "type": "message", "role": "assistant", "model": HOSTED,
                              "content": [block], "stop_reason": reason, "usage": {"input_tokens": 12, "output_tokens": 3}})

    exchange = private_dir(root / "exchange")
    profile = private_dir(root / "profile")
    put_private(exchange / "window-authority", OWNER.encode())
    env = private_env(root / "env") | {"ANTIMATTER_STATE_DIR": str(profile), "ANTIMATTER_CA_FILE": str(root / "root.pem"),
                                     "ANTIMATTER_FOLDER_EXCHANGE": str(exchange), "ANTIMATTER_KEYRING": "off"}
    fixture = seed(root, Path(env["HOME"]), profile)
    fixture.save("calling")
    with tls_server(root, Model) as (endpoint, _), packaged_server(package, root, env, use_fixture_exchange=True) as port:
        create_threads(port, "responses", "messages")
        assert bridge(port, "chat:renderer-ready", OWNER, PAGE)
        assert bridge(port, "mcp:connect", SERVER, OWNER)
        wait_row(port, lambda row: row["connected"], "connected local MCP discovery")
        for run, (label, protocol) in enumerate((("responses", "openai-responses"), ("messages", "anthropic-messages")), 2):
            folder = private_dir(root / label)
            choose(port, exchange, label, folder)
            config = probe_input(f"https://localhost:{endpoint}/v1", protocol)
            discovered = bridge(port, "providers:probe", config)
            assert discovered["ok"]
            source = bridge(port, "providers:add", {**config, "name": f"MCP {label}", "id": f"mcp-{label}",
                "kind": "openai" if label == "responses" else "anthropic", "models": discovered["models"],
                "supportsStreaming": True})
            payload = prepare(port, source, f"MCP via {label}", f"turn-{label}", label)
            receipt = bridge(port, "chat:stream", payload | {"accessMode": "ask"}, OWNER, PAGE)
            update = wait_for_update(port, receipt, 0, lambda state: first_tool(state, "pending") is not None)
            approval = first_tool(update, "pending")
            requests = seen[f"/v1/{label}"]
            assert TOOL in [tool["name"] for tool in requests[0]["tools"]]
            assert len(fixture.children) == run - 1
            assert bridge(port, "tools:approve", receipt["id"], receipt["receipt"], approval["approvalId"], True, OWNER, PAGE)
            assert first_tool(final(port, receipt), "done") is not None
            assert wait_child(fixture, run)["cwd"] == str(folder)
            if label == "responses":
                data = next(item["output"] for item in requests[1]["input"] if item.get("type") == "function_call_output")
            else:
                data = next(block["content"] for item in requests[1]["messages"] if isinstance(item["content"], list)
                            for block in item["content"] if block["type"] == "tool_result")
                if isinstance(data, list):
                    data = "\n".join(item["text"] for item in data)
            assert f"Fixture returned {label.title()}" in data and PRIVATE_METADATA not in data
            wait_gone(fixture.children[-1])


if __name__ == "__main__":
    parser = ArgumentParser(description=__doc__)
    parser.add_argument("--package", required=True, type=lambda value: Path(value).resolve(strict=True))
    options = parser.parse_args()
    with TemporaryDirectory(prefix="antimatter-mcp-chat-") as directory:
        verify(options.package, Path(directory))
        verify_hosted(options.package, Path(directory) / "hosted")
    print("Desktop Chat MCP checked provider schemas, native approval, a distinct confirmed-workspace process, and cancellation across all three provider protocols.")
