#!/usr/bin/env python3
"""Verify manual and saved Agent model bindings against two private providers."""

from argparse import ArgumentParser
import json
from pathlib import Path
from tempfile import TemporaryDirectory

from agent_schedules import MINUTE, START, PrivateClock, once
from agent_tasks import application, create_agent, dispatch, provider, wait_for
from elf_package import bridge, request
from movie_media import private_dir
from movie_workbench import OWNER


def add_source(port, source_id, name, origin, models):
    row = bridge(port, "providers:add", {
        "id": source_id, "name": name, "baseUrl": origin, "apiKey": "",
        "kind": "openai-compatible", "protocol": "openai-chat",
        "models": [{"id": model, "name": model} for model in models],
    })
    assert row["id"] == source_id


def assert_refused(port, agent, choice, fragment):
    status, raw = request(port, "POST", "/api/bridge", body=json.dumps({
        "channel": "agents:dispatch",
        "args": [OWNER, {"agentId": agent, "prompt": "Never submit this prompt"}, choice],
    }), headers={"Origin": f"http://127.0.0.1:{port}", "Content-Type": "application/json"})
    assert status == 422 and fragment in raw.decode(), (status, raw)


def assert_finished(port, agent, brief, expected, source=None, model=None):
    identity = dispatch(port, agent, brief, source, model)
    row = wait_for(port, identity, "done")
    assert (row["providerId"], row["model"]) == expected


def observed(calls):
    return [(payload["messages"][-1]["content"], payload["model"]) for payload in calls]


def verify(package, root):
    profile = private_dir(root / "profile")
    clock = PrivateClock(root / "clock")
    first, second = "first-fixture", "second-fixture"
    primary, secondary, shared = "primary-model", "secondary-model", "shared-model"
    with (provider(primary, extra_models=(shared,)) as (first_url, first_calls, _),
          provider(secondary, extra_models=(shared,)) as (second_url, second_calls, _)):
        with application(package, root / "first", profile, extra_env=clock.env) as (port, _):
            add_source(port, first, "Primary Fixture", first_url, [primary, shared])
            add_source(port, second, "Secondary Fixture", second_url, [secondary, shared])
            create_agent(port, "inherits")
            assert_finished(port, "inherits", "Use first configured model", (first, primary))

            bridge(port, "model:set", second, secondary)
            create_agent(port, "model-only", model=primary)
            create_agent(port, "source-only", provider="Primary Fixture")
            create_agent(port, "both-pins", provider=first, model=shared)
            assert_finished(port, "model-only", "Find the unique model", (first, primary), second, secondary)
            assert_finished(port, "source-only", "Use the pinned source default", (first, primary), second, secondary)
            assert_finished(port, "source-only", "Use a choice on the same source", (first, shared), first, shared)
            add_source(port, "id-shadow", first, second_url, [secondary])
            assert_finished(port, "both-pins", "ID precedes a matching name", (first, shared), second, secondary)
            assert_finished(port, "inherits", "Use the explicitly selected pair", (first, primary), first, primary)
            assert_finished(port, "inherits", "Use the saved selection", (second, secondary))

            scheduled = bridge(port, "agents:dispatch", OWNER, {
                "agentId": "source-only", "prompt": "Keep the scheduled binding", "source": "schedule",
                "spec": once(START + MINUTE),
            }, {"providerId": first, "modelId": shared})
            assert (scheduled["providerId"], scheduled["model"]) == (first, shared)
            assert scheduled["state"] == "queued"

            add_source(port, "name-shadow", "Primary Fixture", second_url, [secondary])
            add_source(port, "empty-catalog", "Empty Fixture", second_url, [])
            create_agent(port, "ambiguous-model", model=shared)
            create_agent(port, "unknown-source", provider="not-configured", model=primary)
            create_agent(port, "wrong-pair", provider=first, model=secondary)
            create_agent(port, "unknown-model", model="not-advertised")
            create_agent(port, "empty-source", provider="Empty Fixture")
            saved_choice = bridge(port, "model:get")
            before = bridge(port, "agents:tasks", OWNER)
            assert_refused(port, "ambiguous-model", {"providerId": first, "modelId": shared}, "Multiple inference sources")
            assert_refused(port, "source-only", {"providerId": first, "modelId": primary}, "source name is ambiguous")
            assert_refused(port, "unknown-source", None, "pinned inference source is not configured")
            assert_refused(port, "wrong-pair", None, "model that is still configured on this source")
            assert_refused(port, "unknown-model", None, "No configured inference source")
            assert_refused(port, "empty-source", None, "does not advertise any models")
            assert_refused(port, "inherits", {"providerId": "gone", "modelId": primary}, "model that is still configured")
            assert bridge(port, "agents:tasks", OWNER) == before
            assert bridge(port, "model:get") == saved_choice
            assert observed(first_calls) == [
                ("Use first configured model", primary), ("Find the unique model", primary),
                ("Use the pinned source default", primary), ("Use a choice on the same source", shared),
                ("ID precedes a matching name", shared), ("Use the explicitly selected pair", primary),
            ]
            assert observed(second_calls) == [("Use the saved selection", secondary)]

        with application(package, root / "second", profile, extra_env=clock.env) as (port, _):
            clock.move(START + MINUTE)
            row = wait_for(port, scheduled["id"], "done")
            assert (row["providerId"], row["model"]) == (first, shared) and row["runs"][0]["ok"]
            assert observed(first_calls)[-1] == ("Keep the scheduled binding", shared)
            assert observed(second_calls) == [("Use the saved selection", secondary)]
            assert bridge(port, "model:get") == saved_choice


if __name__ == "__main__":
    parser = ArgumentParser(description=__doc__)
    parser.add_argument("--package", type=Path, required=True)
    args = parser.parse_args()
    with TemporaryDirectory(prefix="antimatter-agent-model-identity-") as scratch:
        verify(args.package.resolve(strict=True), Path(scratch))
    print("Agent task model pins, inference source ambiguity, and stable Scheduled binding verified.")
