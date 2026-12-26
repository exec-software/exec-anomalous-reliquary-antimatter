"""Check that native Responses and Messages replay only their admitted tool calls."""

from argparse import ArgumentParser
from pathlib import Path
from tempfile import TemporaryDirectory
import json

from anthropic_memory_tools import usage
from chat_partial_recovery import prepare
from chat_thinking_retries import AFTER, BEFORE, KEY, MODEL, OWNER, PAGE, fixture, json_body
from elf_package import bridge, packaged_server, private_env
from image_preview import choose
from local_chat import wait_for_update
from movie_media import private_dir, put_private
from responses_memory_tools import answer, call, response
from workspace_bridge import create_threads


TAIL = "not-admitted"
COUNT = 32


def provider_packet(protocol, step):
    if protocol == "openai-responses":
        if step == "answer":
            return json_body(response([answer(AFTER, "final")]))
        calls = [call(f"read-{index}", "read_file", path="fixture.txt") for index in range(COUNT)]
        if step == "malformed":
            calls[0]["arguments"] = '{"path":'
        return json_body(response([
            answer(BEFORE, "before"),
            {"type": "reasoning", "id": "native-reasoning", "summary": [],
             "encrypted_content": "opaque-retained"},
            *calls,
            call(TAIL, "write_file", path="must-not-write.txt", content="unadmitted"),
        ], "incomplete" if step == "unfinished" else "completed"))
    if step == "answer":
        return json_body({"type": "message", "content": [{"type": "text", "text": AFTER}], "stop_reason": "end_turn"})
    tools = [usage(f"read-{index}", "read_file", path="fixture.txt") for index in range(COUNT)]
    if step == "malformed":
        tools[0]["input"] = ["not-an-arguments-object"]
    return json_body({"type": "message", "content": [
        {"type": "text", "text": BEFORE},
        {"type": "thinking", "thinking": "retained thought", "signature": "opaque-retained"},
        *tools,
        usage(TAIL, "write_file", path="must-not-write.txt", content="unadmitted"),
    ], "stop_reason": "max_tokens" if step == "unfinished" else "tool_use"})


def replayed_call_ids(protocol, payload):
    if protocol == "openai-responses":
        items = payload["input"]
        return ([row["call_id"] for row in items if row.get("type") == "function_call"],
                [row["call_id"] for row in items if row.get("type") == "function_call_output"])
    blocks = [block for message in payload["messages"] for block in message["content"] if isinstance(block, dict)]
    return ([row["id"] for row in blocks if row["type"] == "tool_use"],
            [row["tool_use_id"] for row in blocks if row["type"] == "tool_result"])


def verify(bundle, root, protocol):
    profile, exchange, workspace = (private_dir(root / name) for name in ("profile", "exchange", "workspace"))
    put_private(exchange / "window-authority", OWNER.encode())
    (workspace / "fixture.txt").write_text("Selected fixture contents.")
    environment = private_env(root / "native") | {
        "ANTIMATTER_STATE_DIR": str(profile),
        "ANTIMATTER_FOLDER_EXCHANGE": str(exchange),
        "ANTIMATTER_CA_FILE": str(root / "root.pem"),
    }
    builder = lambda step: provider_packet(protocol, step)
    with fixture(root, protocol, build_packet=builder) as (url, plans, recorded, _, _), \
            packaged_server(bundle, root, environment, use_fixture_exchange=True) as port:
        source = bridge(port, "providers:add", {
            "id": "prefix-fixture", "name": "Private provider fixture", "baseUrl": url, "protocol": protocol,
            "kind": "openai" if protocol == "openai-responses" else "anthropic", "apiKey": KEY,
            "models": [{"id": MODEL, "name": MODEL}], "supportsStreaming": True,
        })
        create_threads(port, "primary")
        choose(port, exchange, "primary", workspace)
        assert bridge(port, "chat:renderer-ready", OWNER, PAGE)

        def provoke(case, steps, phase="complete", *, native=True):
            plans[case] = steps
            payload = prepare(port, source, case, f"prefix-fixture-{len(plans)}")
            turn = bridge(port, "chat:stream", payload | {"useTools": True, "accessMode": "read"},
                          *((OWNER, PAGE) if native else (OWNER,)))
            result = wait_for_update(port, turn, 0, lambda row: row["phase"] != "running")
            assert result["phase"] == phase, (case, result)
            assert len(recorded[case]) == len(steps), recorded[case]
            activities = [json.loads(row["content"]) for row in result["events"] if row["kind"] == "tool"]
            return result, activities

        completed, activities = provoke("admitted-prefix-fixture", ["batch", "answer"])
        call_prefix = "call_" if protocol == "openai-responses" else ""
        expected = [f"{call_prefix}read-{index}" for index in range(COUNT)]
        assert [item["callId"] for item in activities if item["toolName"] == "read_file" and item["status"] == "done"] == expected, activities
        assert [item["toolName"] for item in activities if item["toolName"] != "read_file"] == ["tool_batch_limit"]
        replay = recorded["admitted-prefix-fixture"][-1]
        assert replayed_call_ids(protocol, replay) == (expected, expected)
        for expected_text in (BEFORE, "opaque-retained", f"Only the first {COUNT} were accepted."):
            assert expected_text in json.dumps(replay)
        assert TAIL not in json.dumps(replay)
        assert " ".join(row["content"] for row in completed["events"] if row["kind"] == "content").endswith(AFTER)
        assert not (workspace / "must-not-write.txt").exists()

        bridge(port, "chat-turn-budget:set", OWNER, {"enabled": True, "limit": 16})
        stopped, activities = provoke("strict-turn-fixture", ["batch"], "failed")
        assert not activities and "0 of 16 used" in stopped["error"], stopped
        bridge(port, "chat-turn-budget:set", OWNER, {"enabled": False, "limit": 16})

        stopped, activities = provoke("unclosed-batch-fixture", ["unfinished"], "failed")
        assert not activities, stopped
        stopped, activities = provoke("malformed-batch-fixture", ["malformed"], "failed")
        assert not activities and "incomplete" in stopped["error"], stopped
        stopped, activities = provoke("owner-without-page-fixture", ["batch"], "failed", native=False)
        assert not activities and ("buffer" in stopped["error"] or "block limit" in stopped["error"]), stopped


if __name__ == "__main__":
    parser = ArgumentParser(description=__doc__)
    parser.add_argument("--package", type=lambda path: Path(path).resolve(strict=True), required=True)
    for protocol in ("openai-responses", "anthropic-messages"):
        with TemporaryDirectory(prefix="am-provider-batch-") as temporary:
            verify(parser.parse_args().package, Path(temporary), protocol)
        print(f"Verified retained tool replay and whole-turn budget precedence over {protocol}.")
