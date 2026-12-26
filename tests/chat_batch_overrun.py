"""Exercise complete oversized native Chat batches using a loopback fixture."""

from argparse import ArgumentParser
import json
from pathlib import Path
from tempfile import TemporaryDirectory

from agent_tasks import application
from chat_turn_budget import OWNER, PAGE, read, start, write
from elf_package import bridge
from image_preview import choose
from local_chat import MODEL, add_source
from memory_tools import call, provider, tool_results
from movie_media import private_dir, put_private
from workspace_bridge import create_threads


CHANNEL = "chat-batch-overruns:"


def oversized(index):
    return [read(f"keep-{index}", f"note-{index}.txt"), write("omitted-write")]


def reply(calls, reason="tool_calls"):
    return {"choices": [{"message": {"tool_calls": calls}, "finish_reason": reason}]}


def oversized_arguments():
    def event(delta, finish_reason=None):
        return "data: " + json.dumps({"choices": [{"delta": delta, "finish_reason": finish_reason}]}) + "\n\n"

    parts = [event({"tool_calls": [{"index": index, **call(f"large-{index}", "read_file", path="x" * 60000)}]})
             for index in range(9)]
    return "".join(parts) + event({}, "tool_calls") + "data: [DONE]\n\n"


def admitted_and_notices(turn, limit=1):
    admitted = [item["callId"] for item in turn.activities() if item["toolName"] == "read_file" and item["status"] == "done"]
    notices = [item for item in turn.activities() if item["toolName"] == "tool_batch_limit"]
    assert all(item["status"] == "done" for item in notices)
    assert all(json.loads(item["args"]) == {"limit": limit, "admitted": limit} for item in notices)
    return admitted, notices


def verify(bundle, room):
    profile = private_dir(room / "profile")
    workspace = private_dir(room / "workspace")
    for index in range(4):
        (workspace / f"note-{index}.txt").write_text(f"Read fixture {index}.")
    legacy = profile / "developer.json"
    put_private(legacy, b'{"guardrails":{"batchOverrun":{"enabled":true,"limit":3}}}')
    bad_prefix = oversized(0)
    bad_prefix[0]["function"]["arguments"] = '{"path":'
    plans = {
        "three-strikes": [oversized(index) for index in range(4)],
        "legal-batch-resets": [oversized(0), [read("legal", "note-1.txt")], oversized(2), oversized(3)],
        "disabled-still-clips": [oversized(index) for index in range(4)],
        "whole-count-before-prefix": [oversized(index) for index in range(3)],
        "budget-fits-no-prefix": [oversized(0)],
        "incomplete-prefix": [reply(bad_prefix)],
        "no-tool-finish": [reply(oversized(0), "stop")],
        "sparse-batch": [reply([oversized(0)[0], dict(oversized(0)[1], index=2)])],
        "duplicate-identities": [reply([oversized(0)[0], write("keep-0")])],
        "tail-reoffered": [oversized(0), [read("omitted-write", "note-1.txt")]],
        "strict-owner-only": [oversized(0)],
        "default-overrun": [[read(f"default-{index}", f"note-{index}.txt") for index in range(4)] + [write("default-omitted")]],
        "collector-ceiling": [[read(f"cap-{index}") for index in range(161)]],
        "argument-buffer-ceiling": [oversized_arguments()],
        "native-default-overrun": [[read(f"native-{index}", "note-0.txt") for index in range(32)] + [write("default-extra")]],
        "maximum-native-overrun": [[read(f"maximum-{index}", "note-0.txt") for index in range(128)] + [write("maximum-extra")]],
    }

    with provider(plans, first_user=True) as (url, requests), application(bundle, room / "server", profile) as (port, _):
        assert bridge(port, CHANNEL + "get", OWNER) == {"enabled": True, "limit": 3}
        bridge(port, CHANNEL + "set", "f" * 48, {"enabled": False, "limit": 2}, status=403)
        bridge(port, CHANNEL + "set", OWNER, {"enabled": True, "limit": 0}, status=422)
        source = add_source(port, url, MODEL)
        create_threads(port, "primary")
        choose(port, room / "server/exchange", "primary", workspace)
        assert bridge(port, "chat:renderer-ready", OWNER, PAGE)

        def larger_prefix(prompt, label, limit):
            turn = start(port, source, prompt, wait_seconds=25)
            turn.finish()
            ids, notes = admitted_and_notices(turn, limit=limit)
            assert ids == [f"{label}-{index}" for index in range(limit)] and len(notes) == 1
            results = tool_results(requests[prompt][-1])
            assert [item["tool_call_id"] for item in results] == ids

        bridge(port, "model-workloads:setDefaultSettings", source["id"], MODEL, {"contextTokens": 131072})
        profile_default = bridge(port, "model-workloads:resolve", source["id"], MODEL)
        assert profile_default["maxToolCallsPerMessage"] == 32 and profile_default["toolCallSource"] == "default"
        larger_prefix("native-default-overrun", "native", 32)
        bridge(port, "model-workloads:setDefaultSettings", source["id"], MODEL, {"maxToolCallsPerMessage": 999})
        profile_maximum = bridge(port, "model-workloads:resolve", source["id"], MODEL)
        assert profile_maximum["maxToolCallsPerMessage"] == 128 and profile_maximum["toolCallSource"] == "override"
        larger_prefix("maximum-native-overrun", "maximum", 128)
        bridge(port, "model-workloads:setDefaultSettings", source["id"], MODEL, {"maxToolCallsPerMessage": 1})

        def set_overrun(enabled, limit):
            setting = {"enabled": enabled, "limit": limit}
            assert bridge(port, CHANNEL + "set", OWNER, setting) == setting

        def outcome(name, expected_ids, notices, error=None):
            turn = start(port, source, name)
            result = turn.finish("failed" if error else "complete")
            if error:
                assert error in result["error"], result
            ids, found = admitted_and_notices(turn)
            assert ids == expected_ids and len(found) == notices, turn.activities()
            assert not any(row["toolName"] == "write_file" for row in turn.activities())
            return turn

        outcome("three-strikes", ["keep-0", "keep-1", "keep-2"], 3, "3 replies in a row")
        assert len(requests["three-strikes"]) == 3
        for index, body in enumerate(requests["three-strikes"][1:], 1):
            messages = body["messages"]
            expected = [f"keep-{n}" for n in range(index)]
            assistant_ids = [call["id"] for row in messages for call in row.get("tool_calls", [])]
            assert assistant_ids == expected
            assert [item["tool_call_id"] for item in tool_results(body)] == expected
            assert "Only the first 1 were accepted." in messages[-1]["content"]
        outcome("legal-batch-resets", ["keep-0", "legal", "keep-2", "keep-3"], 3)

        set_overrun(False, 1)
        outcome("disabled-still-clips", ["keep-0", "keep-1", "keep-2", "keep-3"], 4)
        outcome("tail-reoffered", ["keep-0", "omitted-write"], 1)
        bridge(port, "chat-turn-budget:set", OWNER, {"enabled": True, "limit": 3})
        outcome("whole-count-before-prefix", ["keep-0", "keep-1"], 2, "2 of 3 used")
        bridge(port, "chat-turn-budget:set", OWNER, {"enabled": True, "limit": 1})
        outcome("budget-fits-no-prefix", [], 0, "0 of 1 used")
        bridge(port, "chat-turn-budget:set", OWNER, {"enabled": False, "limit": 1})

        outcome("incomplete-prefix", [], 0, "incomplete tool call in the admitted batch")
        outcome("no-tool-finish", [], 0, "incomplete tool call")
        outcome("sparse-batch", [], 0, "invalid tool call identity")
        outcome("duplicate-identities", [], 0, "repeated a tool call identity")
        owner_only = start(port, source, "strict-owner-only", page=False)
        assert "profile's tool call limit" in owner_only.finish("failed")["error"]
        assert not owner_only.activities()
        set_overrun(True, 2)
        bridge(port, "model-workloads:setDefaultSettings", source["id"], MODEL, {"maxToolCallsPerMessage": 4})
        default = start(port, source, "default-overrun")
        default.finish()
        ids, notes = admitted_and_notices(default, limit=4)
        assert ids == [f"default-{index}" for index in range(4)] and len(notes) == 1
        assert [item["tool_call_id"] for item in tool_results(requests["default-overrun"][-1])] == ids
        outcome("collector-ceiling", [], 0, "exceeded the tool reply buffer")
        bridge(port, "chat-turn-budget:set", OWNER, {"enabled": True, "limit": 16})
        outcome("argument-buffer-ceiling", [], 0, "tool arguments exceeded the batch size limit")
        assert not (workspace / "would-have-written.txt").exists()

    with application(bundle, room / "restart", profile) as (port, _):
        assert bridge(port, CHANNEL + "get", OWNER) == {"enabled": True, "limit": 2}


if __name__ == "__main__":
    parser = ArgumentParser(description=__doc__)
    parser.add_argument("--package", type=lambda value: Path(value).resolve(strict=True), required=True)
    with TemporaryDirectory(prefix="am-batch-overrun-") as directory:
        verify(parser.parse_args().package, Path(directory))
    print("Native OpenAI Chat retained complete tool prefixes, enforced both limits, and preserved a valid replay.")
