"""Exercise the interactive desktop Chat call allowance with private tools."""

from argparse import ArgumentParser
import json
from pathlib import Path
import stat
from tempfile import TemporaryDirectory
from threading import Event

from agent_tasks import application
from chat_auto_continue import MID_WORK
from chat_partial_recovery import prepare
from elf_package import bridge
from image_preview import choose
from local_chat import MODEL, add_source
from memory_tools import Turn, call, provider, tool_results
from movie_media import private_dir, put_private
from movie_workbench import OWNER
from workspace_bridge import create_threads


PAGE = "turn-budget-fixture"
RECORD = "chat-turn-budget.json"
DEFAULT = {"enabled": True, "limit": 2048}
NOTE = "Selected private fixture note."


def read(identifier, path="fixture.txt"):
    return call(identifier, "read_file", path=path)


def write(identifier):
    return call(identifier, "write_file", path="would-have-written.txt", content="Selected fixture output.")


def start(port, source, name, mode="read", *, page=True, wait_seconds=9):
    def invoke(address, channel, *args):
        if channel == "chat:stream" and page:
            request = prepare(address, source, name, args[0]["requestId"])
            return bridge(address, channel, request | {"useTools": True, "accessMode": mode}, OWNER, PAGE)
        return bridge(address, channel, *args)

    return Turn(port, source, name, mode=mode, owner=OWNER, invoke_bridge=invoke, wait_seconds=wait_seconds)


def verify(bundle, room):
    profile = private_dir(room / "profile")
    workspace = private_dir(room / "workspace")
    (workspace / "fixture.txt").write_text(NOTE)
    for index in range(12):
        (workspace / f"round-{index}.txt").write_text(NOTE)
    record = profile / RECORD
    formed, release = Event(), Event()
    plans = {
        "default": [[read("default-1"), read("default-2")]],
        "exact-prose": [[read("exact-1")], [read("exact-2")]],
        "full-batch-refusal": [[write("would-have-written"), read("read-after-write")]],
        "ordinary-denial": [[write("unapproved-write")], [read("over-after-denial")]],
        "deduplicated": [[read("dedup-1"), read("dedup-2")], [read("over-after-dedup")]],
        "capture": [[read("captured-1"), read("captured-2")]],
        "next-turn": [[read("new-1"), read("new-2")]],
        "owner-only": [[read("owner-only-1"), read("owner-only-2")]],
        "existing-message-cap": [[read("small-profile-1"), read("small-profile-2")]],
        "long-default": [[read(f"default-{index}", f"round-{index}.txt")] for index in range(12)],
        "auto-round": [[read(f"auto-{index}", f"round-{index}.txt")] for index in range(5)],
        "strict-after-round": [[read(f"strict-{index}", f"round-{index}.txt")] for index in range(5)],
        "mid-work": [[read("mid-work-first")], {"choices": [{"message": {"content": MID_WORK}, "finish_reason": "stop"}]},
                     [read("over-after-auto")]],
        "after-off": [[read(f"off-{index}", f"round-{index}.txt")] for index in range(12)],
    }

    def before_response(name, index):
        if name == "capture" and index == 0:
            formed.set()
            assert release.wait(7)

    with (provider(plans, before_response=before_response, first_user=True) as (url, requests),
          application(bundle, room / "server", profile) as (port, _)):
        assert bridge(port, "chat-turn-budget:get", OWNER) == DEFAULT and not record.exists()
        bridge(port, "chat-turn-budget:get", status=403)
        bridge(port, "chat-turn-budget:set", "f" * 48, DEFAULT, status=403)
        for bad in ({}, {"enabled": True}, {"enabled": True, "limit": 0}, {"enabled": True, "limit": 100001},
                    {"enabled": True, "limit": 2.5}, {"enabled": True, "limit": "2"},
                    {"enabled": "true", "limit": 2}, {"enabled": True, "limit": 2, "scope": "paired"}):
            bridge(port, "chat-turn-budget:set", OWNER, bad, status=422)
        assert not record.exists()
        source = add_source(port, url, MODEL)
        create_threads(port, "primary")
        choose(port, room / "server/exchange", "primary", workspace)
        saved = bridge(port, "conversations:load")
        saved["threads"][0]["accessMode"] = "full"
        bridge(port, "conversations:save", saved)
        assert bridge(port, "chat:renderer-ready", OWNER, PAGE)

        def set_budget(limit, enabled=True):
            wanted = {"enabled": enabled, "limit": limit}
            assert bridge(port, "chat-turn-budget:set", OWNER, wanted) == wanted
            assert bridge(port, "chat-turn-budget:get", OWNER) == wanted
            assert json.loads(record.read_bytes()) == {"version": 1, "turnBudget": wanted}
            assert stat.S_IMODE(record.stat().st_mode) == 0o600

        def finish_case(case, *, mode="read", page=True):
            turn = start(port, source, case, mode, page=page)
            turn.finish()
            assert "Fixture finished." in "".join(event["content"] for event in turn.events if event["kind"] == "content")
            return turn

        def denied_budget(case, count, limit, *, mode="read"):
            turn = start(port, source, case, mode)
            result = turn.finish("failed")
            assert result["error"] == f"This Chat turn reached its configured tool budget ({count} of {limit} used). That tool batch did not run."
            return turn

        finish_case("default")
        assert len(tool_results(requests["default"][-1])) == 2 and not record.exists()
        long_run = finish_case("long-default")
        assert len(requests["long-default"]) == 13
        assert len([row for row in long_run.activities() if row["status"] == "done"]) == 12
        assert not any(event["kind"] == "auto-continued" for event in long_run.events)
        set_budget(100000)
        set_budget(2)
        exact = finish_case("exact-prose")
        assert [item["tool_call_id"] for item in tool_results(requests["exact-prose"][-1])] == ["exact-1", "exact-2"]
        assert [row["status"] for row in exact.activities()] == ["running", "done"] * 2
        deduplicated = denied_budget("deduplicated", 2, 2)
        assert [row["status"] for row in deduplicated.activities()] == ["running", "done"] * 2
        assert "Identical workspace read in this batch" in tool_results(requests["deduplicated"][-1])[-1]["content"]

        set_budget(1)
        refused = denied_budget("full-batch-refusal", 0, 1, mode="full")
        assert not refused.activities() and len(requests["full-batch-refusal"]) == 1 and not (workspace / "would-have-written.txt").exists()
        denied = denied_budget("ordinary-denial", 1, 1)
        assert [row["status"] for row in denied.activities()] == ["denied"]
        assert len(requests["ordinary-denial"]) == 2 and not (workspace / "would-have-written.txt").exists()
        finish_case("owner-only", page=False)
        assert len(tool_results(requests["owner-only"][-1])) == 2

        held = start(port, source, "capture")
        try:
            assert formed.wait(5)
            set_budget(2)
        finally:
            release.set()
        assert "0 of 1 used" in held.finish("failed")["error"] and not held.activities()
        finish_case("next-turn")
        assert len(tool_results(requests["next-turn"][-1])) == 2

        set_budget(1)
        bridge(port, "model-workloads:setDefaultSettings", source["id"], MODEL, {"maxToolCallsPerMessage": 1})
        model_cap = denied_budget("existing-message-cap", 0, 1)
        assert not model_cap.activities() and len(requests["existing-message-cap"]) == 1
        bridge(port, "model-workloads:setDefaultSettings", source["id"], MODEL, {"maxToolCallsPerMessage": 4})
        auto = {"enabled": True, "maxContinues": 1, "onRoundLimit": True}
        assert bridge(port, "chat-auto-continue:set", OWNER, auto) == auto
        auto_record = (profile / "chat-auto-continue.json").read_bytes()
        set_budget(4)
        extension = finish_case("auto-round")
        assert [event["content"] for event in extension.events if event["kind"] == "auto-continued"] == ["round-limit"]
        assert len(tool_results(requests["auto-round"][-1])) == 5
        assert bridge(port, "chat-auto-continue:set", OWNER, {"onRoundLimit": False}) == (auto | {"onRoundLimit": False})
        no_extension = denied_budget("strict-after-round", 4, 4)
        assert not any(event["kind"] == "auto-continued" for event in no_extension.events)
        assert [row["status"] for row in no_extension.activities()] == ["running", "done"] * 4
        set_budget(1)
        middle = denied_budget("mid-work", 1, 1)
        assert [event["content"] for event in middle.events if event["kind"] == "auto-continued"] == ["stopped-mid-work"]
        assert len(requests["mid-work"]) == 3 and len(tool_results(requests["mid-work"][-1])) == 1
        assert bridge(port, "chat-auto-continue:set", OWNER, {"onRoundLimit": True}) == auto
        assert (profile / "chat-auto-continue.json").read_bytes() == auto_record
        set_budget(1, enabled=False)
        unlimited = finish_case("after-off")
        assert len(requests["after-off"]) == 13
        assert len([row for row in unlimited.activities() if row["status"] == "done"]) == 12
        assert not any(event["kind"] == "auto-continued" for event in unlimited.events)
        set_budget(3)

    with application(bundle, room / "restart", profile) as (port, _):
        assert bridge(port, "chat-turn-budget:get", OWNER) == {"enabled": True, "limit": 3}
        assert bridge(port, "chat-auto-continue:get", OWNER) == auto
        original = record.read_bytes()
        record.chmod(0o644)
        bridge(port, "chat-turn-budget:get", OWNER, status=422)
        bridge(port, "chat-turn-budget:set", OWNER, DEFAULT, status=422)
        assert record.read_bytes() == original and stat.S_IMODE(record.stat().st_mode) == 0o644
        target = room / "outside-preferences"
        put_private(target, original)
        record.unlink()
        record.symlink_to(target)
        bridge(port, "chat-turn-budget:set", OWNER, DEFAULT, status=422)
        assert record.is_symlink() and target.read_bytes() == original


if __name__ == "__main__":
    parser = ArgumentParser(description=__doc__)
    parser.add_argument("--package", type=Path, required=True)
    options = parser.parse_args()
    with TemporaryDirectory(prefix="antimatter-chat-turn-budget-") as folder:
        verify(options.package.resolve(strict=True), Path(folder))
    print("Desktop Chat enforced the opted-in whole-turn tool cap, preserving budget ownership, final replies, and Auto Continue.")
