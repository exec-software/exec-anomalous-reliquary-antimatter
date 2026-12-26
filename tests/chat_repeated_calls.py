#!/usr/bin/env python3
"""Exercise repeated calls and unchanged tool cycles in a native Chat profile."""

from argparse import ArgumentParser
import json
from pathlib import Path
from tempfile import TemporaryDirectory

from agent_tasks import application
from chat_turn_budget import OWNER, PAGE, start
from elf_package import bridge
from image_preview import choose
from local_chat import MODEL, add_source
from memory_tools import call, provider, tool_results
from movie_media import private_dir, put_private
from workspace_bridge import create_threads

NOTICE = "Antimatter paused after a sequence of tool calls returned the same results 3 times."


def read(identifier, path="same.txt"):
    return call(identifier, "read_file", path=path)


def read_rounds(prefix, paths):
    return [[read(f"{prefix}-{index}-{position}", path) for position, path in enumerate(batch)]
            for index, batch in enumerate(paths)]


def fixture(package, root):
    profile = private_dir(root / "profile")
    workspace = private_dir(root / "workspace")
    (workspace / "same.txt").write_text("Selected fixture content.")
    other = workspace / "other.txt"
    previous = "An intervening read resets the run."
    other.write_text(previous)
    (workspace / "third.txt").write_text("A third observation.")
    (workspace / "intro.txt").write_text("A leading observation before the cycle.")
    put_private(profile / "developer.json", json.dumps({"guardrails": {"repeatedCalls": {"enabled": True, "limit": 3}}}).encode())
    plans = {
        "repeated-across-replies": [[read(f"same-{index}")] for index in range(4)],
        "same-call-only-in-one-reply": [[read(f"batch-{index}") for index in range(4)]],
        "an-intervening-different-call": [
            [read("reset-1")], [read("reset-2", path="other.txt")], [read("reset-3")], [read("reset-4")],
        ],
        "explicitly-disabled": [[read(f"disabled-{index}")] for index in range(4)],
        "tighter-limit": [[read(f"tight-{index}")] for index in range(3)],
        "same-batch": read_rounds("same-batch", [("same.txt", "other.txt")] * 4),
        "alternating": read_rounds("alternating", [("same.txt",), ("other.txt",)] * 4),
        "advancing": read_rounds("advancing", [("same.txt",), ("other.txt",)] * 4),
        "three-round-cycle": read_rounds("three", [("intro.txt",)] + [("same.txt",), ("other.txt",), ("third.txt",)] * 4),
        "disabled-cycle": read_rounds("disabled-cycle", [("same.txt",), ("other.txt",)] * 4),
        "command-cycle": [[call(f"command-{index}", "run_command", command=f"printf 'fixture {index % 2}\\n'")] for index in range(8)],
    }

    def before_response(name, index):
        if name == "advancing":
            if index == 3:
                other.write_text("One observation returned new evidence.")
            if index == 4:
                other.write_text(previous)

    endpoint = "chat-repeated-calls:"
    with (provider(plans, before_response=before_response, first_user=True) as (url, seen),
          application(package, root / "server", profile) as (port, _)):
        bridge(port, endpoint + "get", status=403)
        bridge(port, endpoint + "get", "f" * 48, status=403)
        assert bridge(port, endpoint + "get", OWNER) == {"enabled": True, "limit": 3}
        for bad in ({}, {"enabled": True, "limit": 0}, {"enabled": "yes", "limit": 2},
                    {"enabled": True, "limit": 100001}, {"enabled": True, "limit": 2, "other": False}):
            bridge(port, endpoint + "set", OWNER, bad, status=422)
        source = add_source(port, url, MODEL)
        create_threads(port, "primary")
        choose(port, root / "server/exchange", "primary", workspace)
        stored = bridge(port, "conversations:load")
        stored["threads"][0]["accessMode"] = "full"
        bridge(port, "conversations:save", stored)
        assert bridge(port, "chat:renderer-ready", OWNER, PAGE)

        def stopped(prompt, limit):
            turn = start(port, source, prompt)
            update = turn.finish("failed")
            assert update["error"] == f"This Chat turn stopped after {limit} identical tool calls in a row.", update
            assert len(seen[prompt]) == limit
            assert len([action for action in turn.activities() if action["status"] == "done"]) == limit

        def completed(prompt, requests):
            turn = start(port, source, prompt)
            turn.finish()
            assert len(seen[prompt]) == requests
            assert not any(event["kind"] == "tool-cycle" for event in turn.events), turn.events

        def paused(prompt, requests, executions, mode="read"):
            turn = start(port, source, prompt, mode=mode)
            turn.finish()
            assert len(seen[prompt]) == requests
            assert len([action for action in turn.activities() if action["status"] == "done"]) == executions
            assert [event["content"] for event in turn.events if event["kind"] == "tool-cycle"] == [NOTICE]
            assert "".join(event["content"] for event in turn.events if event["kind"] == "content") == NOTICE

        stopped("repeated-across-replies", 3)
        completed("same-call-only-in-one-reply", 2)
        results = tool_results(seen["same-call-only-in-one-reply"][-1])
        assert len(results) == 4 and results[0]["content"] == "Selected fixture content.", results
        completed("an-intervening-different-call", 5)
        paused("same-batch", 3, 6)
        paused("alternating", 6, 6)
        paused("three-round-cycle", 10, 10)
        completed("advancing", 9)
        paused("command-cycle", 6, 6, "full")
        assert bridge(port, endpoint + "set", OWNER, {"enabled": False, "limit": 3}) == {"enabled": False, "limit": 3}
        completed("explicitly-disabled", 5)
        completed("disabled-cycle", 9)
        assert bridge(port, endpoint + "set", OWNER, {"enabled": True, "limit": 2}) == {"enabled": True, "limit": 2}
        stopped("tighter-limit", 2)
    with application(package, root / "restart", profile) as (port, _):
        assert bridge(port, endpoint + "get", OWNER) == {"enabled": True, "limit": 2}


if __name__ == "__main__":
    parser = ArgumentParser(description=__doc__)
    parser.add_argument("--package", type=lambda value: Path(value).resolve(strict=True), required=True)
    with TemporaryDirectory(prefix="am-repeated-calls-") as temporary:
        fixture(parser.parse_args().package, Path(temporary))
    print("Native Chat paused repeated calls and unchanged tool cycles while allowing changed results and disabled behavior.")
