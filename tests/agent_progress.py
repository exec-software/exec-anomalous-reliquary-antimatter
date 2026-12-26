#!/usr/bin/env python3
"""Verify scoped progress reports with exact ELF, a synthetic model, and private D-Bus."""

from argparse import ArgumentParser
from http.server import BaseHTTPRequestHandler
import json
from pathlib import Path
from tempfile import TemporaryDirectory
from time import sleep

from agent_schedules import MINUTE, START, PrivateClock, interval, once, wait_for_runs
from anthropic_memory_tools import usage
from agent_tasks import application, add_provider, create_agent, wait_for
from desktop_window_actions import until
from elf_package import bridge
from hosted_chat import tls_server
from local_chat import MODEL
from memory_tools import Turn, call, names, provider, tool_results
from movie_workbench import OWNER
from notifications import alerts, notification_bus
from responses_memory_tools import answer, call as responses_call, response
from workspace_bridge import create_threads


TOOL = "report_progress"
PRIVATE_NOTE = "PRIVATE_SYNTHETIC_MILESTONE "
FINISHED = {"choices": [{"message": {"content": "Fixture finished."}, "finish_reason": "stop"}]}


def verify(package, root):
    clock = PrivateClock(root / "clock")
    profile = root / "profile"
    profile.mkdir(mode=0o700)
    scenarios = {
        "periodic": [
            [call("quiet", TOOL, notable=False, note="All 7 checks are green.")],
            FINISHED,
            [call("milestone", TOOL, notable=True, note="All 8 checks are green.")],
            FINISHED,
        ],
        "replace": [
            [call("first", TOOL, notable=False, note="Initial note.")],
            [call("later", TOOL, notable=True, note=PRIVATE_NOTE + ("🌿" * 1800))],
            [call("invalid", TOOL, notable="false", note="Invalid replacement.")],
            FINISHED,
        ],
        "missing": [FINISHED],
        "forbidden": [
            [call("foreign", "remember", name="must remain absent", content="private", scope="user")],
            [call("report", TOOL, notable=False, note="I could only record progress.")],
            FINISHED,
        ],
        "never": [[call("never", TOOL, notable=True, note=PRIVATE_NOTE)]],
        "manual": [[call("manual", TOOL, notable=True, note=PRIVATE_NOTE)]],
        "chat": [[call("chat", TOOL, notable=True, note=PRIVATE_NOTE)], FINISHED],
        "always_plain": [FINISHED],
    }
    with (provider(scenarios) as (origin, submitted),
          notification_bus(root) as (bus, environment)):
        stamp = START
        with application(package, root / "server", profile, extra_env=clock.env | environment) as (port, _):
            source = add_provider(port, "progress-source", MODEL, origin)
            create_agent(port, "progress-agent", provider=source, model=MODEL)

            def task(prompt, policy="notable", *, repeats=False):
                nonlocal stamp
                stamp += MINUTE
                return bridge(port, "agents:dispatch", OWNER, {
                    "agentId": "progress-agent", "prompt": prompt, "source": "schedule", "notify": policy,
                    "spec": interval(1, "clock") if repeats else once(stamp),
                }, None)

            def silence(expected):
                sleep(0.28)
                assert len(alerts(bus)) == expected

            def delivered(count):
                shown = until(lambda: found if len(found := alerts(bus)) == count else None, "delivery on the private bus")
                assert all(alert["title"] == "Scheduled Agent" and alert["silent"] for alert in shown)
                assert PRIVATE_NOTE not in str(shown) and "checks are green" not in str(shown)
                return shown[-1]

            periodic = task("periodic", repeats=True)
            clock.move(stamp)
            routine = wait_for_runs(port, periodic["id"], 1)["runs"][0]
            assert routine["ok"] and not routine["notable"] and routine["note"] == "All 7 checks are green."
            assert routine["summary"] == "2 rounds, 1 tool call"
            assert "Fixture finished." in bridge(port, "agents:runTranscript", OWNER, routine["carbonId"])["markdown"]
            silence(0)
            assert all(names(body) == {TOOL} for body in submitted["periodic"])
            schema = submitted["periodic"][0]["tools"][0]["function"]["parameters"]
            assert schema["required"] == ["notable", "note"] and schema["additionalProperties"] is False
            assert "Recorded as routine" in tool_results(submitted["periodic"][1])[-1]["content"]
            stamp += MINUTE
            clock.move(stamp)
            second = wait_for_runs(port, periodic["id"], 2)["runs"][0]
            assert second["ok"] and second["notable"] and second["note"] == "All 8 checks are green."
            assert "All 7 checks are green." in submitted["periodic"][2]["tools"][0]["function"]["description"]
            assert "completed" in delivered(1)["body"]
            bridge(port, "agents:setSchedulePaused", OWNER, periodic["id"], True)

            changed = task("replace")
            clock.move(stamp)
            stored = wait_for(port, changed["id"], "done")["runs"][0]
            assert stored["notable"] and stored["note"].startswith(PRIVATE_NOTE) and stored["note"].endswith("…")
            assert len(stored["note"].encode("utf-16-le")) // 2 <= 2000 and "Invalid replacement" not in stored["note"]
            assert stored["summary"] == "4 rounds, 3 tool calls"
            assert "Provide a boolean notable value" in tool_results(submitted["replace"][-1])[-1]["content"]
            delivered(2)

            missing = task("missing")
            clock.move(stamp)
            failure = wait_for(port, missing["id"], "failed")["runs"][0]
            assert not failure["ok"] and failure["notable"] and failure["note"] is None
            assert "without reporting progress" in failure["error"]
            assert "Fixture finished." in bridge(port, "agents:runTranscript", OWNER, failure["carbonId"])["markdown"]
            assert "failed" in delivered(3)["body"]

            denied = task("forbidden")
            clock.move(stamp)
            assert wait_for(port, denied["id"], "done")["runs"][0]["note"] == "I could only record progress."
            assert "unavailable" in tool_results(submitted["forbidden"][1])[-1]["content"]
            assert all(names(body) == {TOOL} for body in submitted["forbidden"])
            silence(3)

            never = task("never", "never")
            clock.move(stamp)
            assert wait_for(port, never["id"], "failed")["runs"][0]["note"] is None
            assert names(submitted["never"][0]) == set()
            manual = bridge(port, "agents:dispatch", OWNER, {
                "agentId": "progress-agent", "prompt": "manual", "source": "manual", "notify": "notable",
            }, None)
            wait_for(port, manual["id"], "failed")
            assert names(submitted["manual"][0]) == set()
            silence(3)

            create_threads(port, "primary")
            ordinary = Turn(port, {"id": source, "models": [{"id": MODEL}]}, "chat", owner=OWNER)
            ordinary.finish()
            assert TOOL not in names(submitted["chat"][0])
            assert [(event["toolName"], event["status"]) for event in ordinary.activities()] == [(TOOL, "denied")]
            silence(3)

            always = task("always_plain", "always")
            clock.move(stamp)
            assert wait_for(port, always["id"], "done")["runs"][0]["notable"]
            assert names(submitted["always_plain"][0]) == {TOOL}
            delivered(4)

        with application(package, root / "restarted", profile, extra_env=clock.env | environment) as (port, _):
            restored = wait_for(port, changed["id"], "done")["runs"][0]
            assert restored["notable"] and restored["note"] == stored["note"]
            assert bridge(port, "agents:runTranscript", OWNER, restored["carbonId"])["markdown"]
            silence(4)


def verify_https_protocols(package, root):
    root.mkdir(mode=0o700)
    profile = root / "profile"
    profile.mkdir(mode=0o700)
    clock = PrivateClock(root / "clock")
    key = "synthetic-progress-token"
    submitted = {"/v1/messages": [], "/v1/responses": []}

    class Synthetic(BaseHTTPRequestHandler):
        def log_message(self, *_):
            pass

        def do_POST(self):
            seen = submitted[self.path]
            request = json.loads(self.rfile.read(int(self.headers["Content-Length"])))
            seen.append(request)
            note = f"Routine progress via {self.path}."
            if self.path == "/v1/messages":
                assert self.headers.get("x-api-key") == key
                assert [tool["name"] for tool in request["tools"]] == [TOOL]
                if len(seen) == 1:
                    result = {"type": "message", "content": [usage("toolu_progress", TOOL, notable=False, note=note)], "stop_reason": "tool_use"}
                else:
                    result_block = request["messages"][-1]["content"][0]
                    assert result_block["tool_use_id"] == "toolu_progress" and not result_block["is_error"]
                    assert "Recorded as routine" in result_block["content"]
                    result = {"type": "message", "content": [{"type": "text", "text": "Fixture finished."}], "stop_reason": "end_turn"}
            else:
                assert self.headers.get("Authorization") == f"Bearer {key}"
                assert [tool["name"] for tool in request["tools"]] == [TOOL]
                assert request["store"] is False
                if len(seen) == 1:
                    result = response([responses_call("progress", TOOL, notable=False, note=note)])
                else:
                    output = request["input"][-1]
                    assert output["type"] == "function_call_output" and output["call_id"] == "call_progress"
                    assert "Recorded as routine" in output["output"]
                    result = response([answer("Fixture finished.", "msg_progress")])
            payload = json.dumps(result).encode()
            self.send_response(200)
            self.send_header("Content-Type", "application/json")
            self.send_header("Content-Length", str(len(payload)))
            self.end_headers()
            self.wfile.write(payload)

    with tls_server(root, Synthetic) as (endpoint, _):
        with application(package, root / "server", profile, extra_env=clock.env | {"ANTIMATTER_CA_FILE": str(root / "root.pem")}) as (port, _):
            for index, (protocol, kind, route) in enumerate([
                ("anthropic-messages", "anthropic", "/v1/messages"),
                ("openai-responses", "openai", "/v1/responses"),
            ], 1):
                base = f"https://localhost:{endpoint}/v1"
                source = bridge(port, "providers:add", {
                    "id": kind, "name": kind, "baseUrl": base, "kind": kind, "protocol": protocol,
                    "apiKey": key, "models": [{"id": MODEL, "name": MODEL}], "supportsStreaming": True,
                })
                create_agent(port, f"progress-{kind}", provider=source["id"], model=MODEL)
                stamp = START + index * MINUTE
                task = bridge(port, "agents:dispatch", OWNER, {
                    "agentId": f"progress-{kind}", "prompt": "Private TLS fixture", "source": "schedule",
                    "notify": "notable", "spec": once(stamp),
                }, None)
                clock.move(stamp)
                report = wait_for(port, task["id"], "done")["runs"][0]
                assert report["note"] == f"Routine progress via {route}." and not report["notable"]
                assert len(submitted[route]) == 2


if __name__ == "__main__":
    parser = ArgumentParser(description=__doc__)
    parser.add_argument("--package", type=Path, required=True)
    options = parser.parse_args()
    with TemporaryDirectory(prefix="antimatter-agent-progress-") as temporary:
        package = options.package.resolve(strict=True)
        verify(package, Path(temporary))
        verify_https_protocols(package, Path(temporary) / "tls")
    print("ELF verified scoped progress calls, quiet and notable delivery, missing reports, previous-run context, durable history, restart and native HTTPS tool rounds.")
