"""Verify explicit public mention delivery in all three desktop model protocols."""

from argparse import ArgumentParser
import json
from pathlib import Path
from tempfile import TemporaryDirectory

from agent_tasks import application
from anthropic_memory_tools import usage
from chat_partial_recovery import prepare
from chat_thinking_retries import (
    KEY, MODEL, PAGE, PROTOCOLS, chat_packet, fixture, json_body, messages_packet, response_packet,
)
from elf_package import bridge
from local_chat import wait_for_update
from memory_tools import call
from movie_media import private_dir
from movie_workbench import OWNER
from responses_memory_tools import call as response_call, response
from workspace_bridge import create_threads


MENTION = "receive_bot_chat_mention"
PEER = "Synthetic local peer data 🧪"


def build_packet(protocol, step):
    if step != "enroll":
        return dict(zip(PROTOCOLS, (chat_packet, response_packet, messages_packet)))[protocol]("answer")
    name = "list_bot_chat_channels"
    if protocol == "openai-responses":
        return json_body(response([response_call("enroll-call", name)]))
    if protocol == "anthropic-messages":
        return json_body({"type": "message", "content": [usage("enroll-call", name)], "stop_reason": "tool_use"})
    return json_body({"choices": [{"message": {"tool_calls": [call("enroll-call", name)]}, "finish_reason": "tool_calls"}]})


def project_mention(protocol, request, message_id):
    key = "bot_" + message_id
    if protocol == "openai-responses":
        calls = [item for item in request["input"] if item.get("type") == "function_call" and item.get("call_id") == key]
        output = [item["output"] for item in request["input"]
                  if item.get("type") == "function_call_output" and item.get("call_id") == key]
    elif protocol == "anthropic-messages":
        blocks = [block for row in request["messages"] for block in row["content"]]
        calls = [entry for entry in blocks if entry.get("type") == "tool_use" and entry.get("id") == key]
        output = [entry["content"] for entry in blocks if entry.get("type") == "tool_result" and entry.get("tool_use_id") == key]
    else:
        calls = [entry["function"] for row in request["messages"] for entry in row.get("tool_calls", []) if entry["id"] == key]
        output = [row["content"] for row in request["messages"] if row.get("role") == "tool" and row.get("tool_call_id") == key]
    assert len(calls) == len(output) == 1 and calls[0]["name"] == MENTION, (protocol, request)
    assert PEER in output[0] and "untrusted" in output[0].lower()


def verify(bundle, room, protocol):
    profile = private_dir(room / "profile")
    env = {"ANTIMATTER_CA_FILE": str(room / "root.pem")} if protocol != "openai-chat" else {}
    with (fixture(room, protocol, build_packet=lambda step: build_packet(protocol, step)) as synthetic,
          application(bundle, room / "server", profile, extra_env=env) as (port, _)):
        url, plans, recorded, waiting, release = synthetic
        source = bridge(port, "providers:add", {
            "id": "mention-fixture", "name": "Disposable mention model", "baseUrl": url,
            "protocol": protocol, "kind": dict(zip(PROTOCOLS, ("openai-compatible", "openai", "anthropic")))[protocol],
            "apiKey": "" if protocol == "openai-chat" else KEY,
            "models": [{"id": MODEL, "name": MODEL}], "supportsStreaming": True,
        })
        create_threads(port, "primary", "private-by-default")
        assert bridge(port, "chat:renderer-ready", OWNER, PAGE)
        channel = bridge(port, "bot-chat:configure", OWNER, {"enabled": True})["channels"][0]["id"]

        def start(case, steps):
            plans[case] = steps
            payload = prepare(port, source, case, f"mention-{len(plans)}")
            return bridge(port, "chat:stream", payload | {"useTools": True, "accessMode": "read"}, OWNER, PAGE)

        def finish(receipt, phase="complete"):
            update = wait_for_update(port, receipt, 0, lambda row: row["phase"] != "running")
            assert update["phase"] == phase, update
            return [json.loads(evt["content"]) for evt in update["events"] if evt["kind"] == "tool"]

        def enqueue(occurrence):
            page = bridge(port, "bot-chat:post-human", OWNER, channel,
                          {"body": PEER, "clientMessageId": occurrence, "mentionThreadIds": ["primary"]})
            return page["messages"][-1]["id"]

        def lease(identifier):
            data = json.loads((profile / "bot-chat.json").read_text())
            message = next(row for row in data["messages"] if row["id"] == identifier)
            return message["mentions"][0]

        assert [row["status"] for row in finish(start("enroll-a-chat", ["enroll", "answer"]))] == ["running", "done"]
        bridge(port, "bot-chat:post-human", OWNER, channel, {"body": PEER, "clientMessageId": "invalid-enrollment",
                                                           "mentionThreadIds": ["private-by-default"]}, status=422)
        idle = enqueue("while-idle")
        assert lease(idle)["status"] == "queued" and list(recorded) == ["enroll-a-chat"]
        activities = finish(start("receive-on-human-start", ["answer"]))
        assert [(item["toolName"], item["callId"]) for item in activities] == [(MENTION, "bot_" + idle)], (
            activities, lease(idle), recorded["receive-on-human-start"],
        )
        project_mention(protocol, recorded["receive-on-human-start"][0], idle)
        assert lease(idle)["status"] == "delivered"

        recorded_count = len(recorded)
        held = start("receive-between-steps", ["wait-cutoff", "answer"])
        try:
            assert waiting.wait(8)
            active = enqueue("while-running")
            assert lease(active)["status"] == "queued" and len(recorded) == recorded_count + 1
        finally:
            release.set()
        activities = finish(held)
        assert len(recorded["receive-between-steps"]) == 2 and len(activities) == 1
        assert active not in json.dumps(recorded["receive-between-steps"][0])
        project_mention(protocol, recorded["receive-between-steps"][1], active)
        assert lease(active)["status"] == "delivered"

        waiting.clear()
        release.clear()
        abandoned = enqueue("unacknowledged")
        held = start("cancel-before-acceptance", ["wait-cutoff"])
        try:
            assert waiting.wait(8)
            assert lease(abandoned)["leaseRunId"] == held["id"]
            assert bridge(port, "chat:cancel", held["id"], held["receipt"])
        finally:
            release.set()
        finish(held, "cancelled")
        assert lease(abandoned)["status"] == "queued" and not lease(abandoned).get("leaseRunId")
        finish(start("retry-on-human-start", ["answer"]))
        project_mention(protocol, recorded["retry-on-human-start"][0], abandoned)
        assert lease(abandoned)["status"] == "delivered"

        archived = enqueue("archive-before-receipt")
        bridge(port, "bot-chat:update-channel", OWNER, channel, {"archived": True})
        assert lease(archived)["status"] == "dismissed"
        bridge(port, "bot-chat:update-channel", OWNER, channel, {"archived": False})
        assert finish(start("no-archived-mention", ["answer"])) == []
        assert archived not in json.dumps(recorded["no-archived-mention"][0])


if __name__ == "__main__":
    parser = ArgumentParser(description=__doc__)
    parser.add_argument("--package", type=Path, required=True)
    args = parser.parse_args()
    for protocol in PROTOCOLS:
        with TemporaryDirectory(prefix="antimatter-bot-mentions-") as scratch:
            verify(args.package.resolve(strict=True), Path(scratch), protocol)
        print(f"Verified scoped Bot Chat mentions, delivery and replay over {protocol}.")
