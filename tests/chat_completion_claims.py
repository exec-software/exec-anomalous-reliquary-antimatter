#!/usr/bin/env python3
"""Exercise the hollow completion guard in the standalone ELF desktop Chat loop."""

from argparse import ArgumentParser
from contextlib import ExitStack, contextmanager, suppress
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
import json
from pathlib import Path
from tempfile import TemporaryDirectory
from threading import Event, Thread

from anthropic_memory_tools import usage
from carbon import state_path as carbon_path
from chat_command_terminals import current_tool
from chat_partial_recovery import prepare, stored_thread
from chat_thinking_retries import KEY, MODEL, PROTOCOLS
from elf_package import bridge, packaged_server, private_env
from hosted_chat import tls_server
from image_preview import choose
from local_chat import wait_for_update
from memory_tools import call
from movie_media import private_dir, put_private
from movie_workbench import OWNER
from responses_memory_tools import answer, call as responses_call, response
from workspace_bridge import create_threads

PAGE = "hollow-claims-native-page"
CLAIM = "Implementation complete."
FINAL = "Here is the fixture result."
ECHO = "echo 'Implementation complete.'"
COMPOUND = """echo "ALL TESTS PASS && ready" && echo 'We implemented the fixture'"""
AFTER_WORK = "echo 'Implementation complete.' > work.txt"
NOTICE = "Antimatter stopped this turn after "
CHANNEL = "chat-completion-claims"


def hollow(*commands):
    return CLAIM, tuple(("run_command", {"command": command}) for command in commands)


def fixture_payload(protocol, round_number, content, calls):
    if protocol == "openai-chat":
        tool_calls = [call(f"tool-{round_number}-{index}", name, **args) for index, (name, args) in enumerate(calls)]
        return {"choices": [{"message": {"content": content, "tool_calls": tool_calls},
                            "finish_reason": "tool_calls" if calls else "stop"}]}
    if protocol == "openai-responses":
        entries = [responses_call(f"{round_number}_{index}", name, **args) for index, (name, args) in enumerate(calls)]
        return response([answer(content, f"msg_{round_number}"), *entries])
    entries = [usage(f"toolu_fixture_{round_number}_{index}", name, **args) for index, (name, args) in enumerate(calls)]
    return {"type": "message", "content": [{"type": "text", "text": content}, *entries],
            "stop_reason": "tool_use" if calls else "end_turn"}


@contextmanager
def inference(room, protocol):
    plans, recorded = {}, {}
    waiting, release = Event(), Event()
    route = dict(zip(PROTOCOLS, ("/v1/chat/completions", "/v1/responses", "/v1/messages")))[protocol]

    class Provider(BaseHTTPRequestHandler):
        def log_message(self, *_):
            pass

        def send_payload(self, payload):
            body = json.dumps(payload).encode()
            with suppress(BrokenPipeError, ConnectionResetError):
                self.send_response(200)
                self.send_header("Content-Type", "application/json")
                self.send_header("Content-Length", str(len(body)))
                self.end_headers()
                self.wfile.write(body)

        def do_GET(self):
            assert self.path == "/v1/models"
            self.send_payload({"data": [{"id": MODEL, "display_name": "Disposable provider"}], "has_more": False})

        def do_POST(self):
            assert self.path == route
            body = self.rfile.read(int(self.headers["Content-Length"]))
            case, = [name for name in plans if name in body.decode()]
            seen = recorded.setdefault(case, [])
            seen.append(json.loads(body))
            step = plans[case][len(seen) - 1]
            if step == "held":
                waiting.set()
                assert release.wait(8)
                step = hollow("exit 0")
            if callable(step):
                step = step()
            self.send_payload(fixture_payload(protocol, len(seen), *step))

    if protocol != "openai-chat":
        with tls_server(room, Provider, "IP:127.0.0.1") as (port, _):
            try:
                yield f"https://127.0.0.1:{port}/v1", plans, recorded, waiting, release
            finally:
                release.set()
        return
    with ThreadingHTTPServer(("127.0.0.1", 0), Provider) as server:
        worker = Thread(target=server.serve_forever, daemon=True)
        worker.start()
        try:
            yield f"http://127.0.0.1:{server.server_port}/v1", plans, recorded, waiting, release
        finally:
            release.set()
            server.shutdown()
            worker.join(timeout=3)


def verify(bundle, room, protocol):
    profile = private_dir(room / "profile")
    exchange = private_dir(room / "exchange")
    workspace = private_dir(room / "workspace")
    (workspace / "fixture.txt").write_text("PRIVATE FIXTURE FILE")
    put_private(exchange / "window-authority", OWNER.encode())
    env = private_env(room / "native") | {
        "ANTIMATTER_STATE_DIR": str(profile), "ANTIMATTER_FOLDER_EXCHANGE": str(exchange),
        "ANTIMATTER_KEYRING": "off", "ANTIMATTER_CA_FILE": str(room / "root.pem") if protocol != "openai-chat" else "",
    }
    with inference(room, protocol) as (url, plans, recorded, waiting, release), ExitStack() as stack:
        def server():
            return stack.enter_context(packaged_server(bundle, room, env, use_fixture_exchange=True))

        app = server()
        source = bridge(app, "providers:add", {
            "id": "completion-fixture", "name": "Disposable completion fixture", "baseUrl": url, "protocol": protocol,
            "kind": dict(zip(PROTOCOLS, ("openai-compatible", "openai", "anthropic")))[protocol],
            "apiKey": "" if protocol == "openai-chat" else KEY,
            "models": [{"id": MODEL, "name": MODEL}], "supportsStreaming": True,
        })
        create_threads(app, "primary")
        choose(app, exchange, "primary", workspace)
        assert bridge(app, "chat:renderer-ready", OWNER, PAGE)
        assert bridge(app, CHANNEL + ":get", OWNER) == {"enabled": True, "limit": 3}

        def setting(enabled, limit):
            expected = {"enabled": enabled, "limit": limit}
            assert bridge(app, CHANNEL + ":set", OWNER, expected) == expected

        def start(case, steps, mode="full"):
            plans[case] = steps
            stored = bridge(app, "conversations:load")
            stored["threads"][0]["accessMode"] = mode
            bridge(app, "conversations:save", stored)
            run = f"hollow-fixture-{len(plans)}"
            payload = prepare(app, source, case, run)
            return bridge(app, "chat:stream", payload | {"useTools": True, "accessMode": mode}, OWNER, PAGE)

        def finish(case, receipt, count, stopped=0, phase="complete", continuation_count=0):
            result = wait_for_update(app, receipt, 0, lambda event: event["phase"] != "running", timeout=18)
            assert result["phase"] == phase and len(recorded[case]) == count, (case, result, len(recorded[case]))
            events = result["events"]
            visible = "".join(row["content"] for row in events if row["kind"] == "content")
            stopped_activity = current_tool(result, "failed", "completion_loop_guard")
            assert len([event for event in events if event["kind"] == "auto-continued"]) == continuation_count, (case, result)
            assert all(NOTICE not in json.dumps(wire) for wire in recorded[case])
            if stopped:
                assert CLAIM in visible and visible.count(NOTICE) == 1 and FINAL not in visible, (case, result)
                assert ("\n\n" + NOTICE + str(stopped)) in visible, visible
                assert stopped_activity and stopped_activity["serverName"] == "Antimatter", result
                assert json.loads(stopped_activity["args"]) == {"consecutiveRounds": stopped}
                assert stopped_activity["result"] == visible.split("\n\n")[-1]
            else:
                assert not stopped_activity and NOTICE not in visible, (case, result)
                if phase == "complete":
                    assert FINAL in visible, (case, result)
            return result

        finish("default threshold fixture", start("default threshold fixture", [
            hollow(ECHO, "exit 0"), hollow(COMPOUND), hollow("exit 0"),
        ]), 3, stopped=3)
        assert "Exit status 0" in json.dumps(recorded["default threshold fixture"][-1])
        carbon = json.loads(carbon_path(profile, "primary").read_text())["events"]
        assert carbon[-2][2:] == ["guardrail", 3, "completion_loop_guard", 0, "no-progress"]
        assert CLAIM not in json.dumps(carbon)
        if protocol != "openai-chat":
            return

        bridge(app, CHANNEL + ":get", "foreign", status=403)
        for invalid in (0, 17, 1.5, "3"):
            bridge(app, CHANNEL + ":set", OWNER, {"enabled": True, "limit": invalid}, status=422)
        bridge(app, CHANNEL + ":set", "foreign", {"enabled": False, "limit": 1}, status=403)
        legacy = profile / "developer.json"
        put_private(legacy, json.dumps({"version": 1, "guardrails": {
            "completionClaims": {"enabled": False, "limit": 1},
        }}).encode())
        assert bridge(app, CHANNEL + ":get", OWNER) == {"enabled": False, "limit": 1}
        finish("disabled legacy fixture", start("disabled legacy fixture", [hollow(ECHO), (FINAL, ())]), 2)

        setting(True, 2)
        finish("productive shell fixture", start("productive shell fixture", [
            hollow(ECHO), hollow(ECHO, AFTER_WORK), hollow(COMPOUND), hollow("exit 0"),
        ]), 4, stopped=2)
        assert (workspace / "work.txt").read_text().strip() == CLAIM
        assert "Exit status 0" in json.dumps(recorded["productive shell fixture"][-1])
        finish("workspace read fixture", start("workspace read fixture", [
            hollow(ECHO), (CLAIM, (("read_file", {"path": "fixture.txt"}),)), hollow(ECHO), (FINAL, ()),
        ]), 4)
        assert "PRIVATE FIXTURE FILE" in json.dumps(recorded["workspace read fixture"][2])

        setting(True, 1)
        for index, prose in enumerate((
            "The application is not finished.", "The project isn’t complete.", "Logged `Implementation complete.`.",
            "Review the sample:\n```sh\nImplementation complete.\n```", "Open sample:\n```\nImplementation complete.",
        )):
            label = f"non-claim fixture {index}"
            finish(label, start(label, [(prose, hollow(ECHO)[1]), (FINAL, ())]), 2)
        for index, command in enumerate((
            "echo 'Implementation complete.' | cat", "echo 'Implementation complete.' # comment",
            'echo "Implementation complete. $(echo fixture)"', "echo 'Checking the fixture' && exit 0",
        )):
            label = f"nonliteral command fixture {index}"
            finish(label, start(label, [hollow(command), (FINAL, ())]), 2)

        mode = "ask"
        receipt = start("approval wait fixture", [hollow(ECHO), (FINAL, ())], mode)
        pending = wait_for_update(app, receipt, 0, lambda event: current_tool(event, "pending") is not None)
        approval = current_tool(pending, "pending")["approvalId"]
        assert len(recorded["approval wait fixture"]) == 1
        assert bridge(app, "tools:approve", receipt["id"], receipt["receipt"], approval, True, OWNER, PAGE)
        approved = finish("approval wait fixture", receipt, 2)
        assert current_tool(approved, "done")

        setting(True, 2)
        receipt = start("user steering fixture", [hollow(ECHO), "held", (FINAL, ())])
        assert waiting.wait(5)
        assert bridge(app, "chat:steer", receipt["id"], receipt["receipt"], "Check for the actual fixture.", False)
        release.set()
        steered = finish("user steering fixture", receipt, 3)
        assert any(event["kind"] == "steered" for event in steered["events"])
        waiting.clear()
        release.clear()
        receipt = start("turn cancellation fixture", [hollow(ECHO), "held"])
        assert waiting.wait(5)
        assert bridge(app, "chat:cancel", receipt["id"], receipt["receipt"])
        release.set()
        finish("turn cancellation fixture", receipt, 2, phase="cancelled")

        bridge(app, "chat-auto-continue:set", OWNER, {"enabled": True, "maxContinues": 2})
        default_budget = bridge(app, "chat-turn-budget:get", OWNER)
        fixture_budget = {"enabled": True, "limit": 5}
        assert bridge(app, "chat-turn-budget:set", OWNER, fixture_budget) == fixture_budget
        rounds = [hollow(f"echo 'Implementation complete fixture {index}'") for index in range(6)]
        setting(True, 5)
        finish("before auto continuation fixture", start("before auto continuation fixture", rounds[:5]), 5, stopped=5)
        setting(True, 6)
        receipt = start("after auto continuation fixture", rounds)
        finish("after auto continuation fixture", receipt, 6, stopped=6, continuation_count=1)
        assert "Antimatter extended" in json.dumps(recorded["after auto continuation fixture"][-1])
        assert bridge(app, "chat-turn-budget:set", OWNER, default_budget) == default_budget
        assert bridge(app, "chat:renderer-close", OWNER, PAGE)
        recovered = next(row for row in stored_thread(app)["messages"] if row["id"] == receipt["id"])
        assert recovered["content"].count(NOTICE) == 1 and not recovered["meta"]["failed"]

        stack.close()
        app = server()
        assert bridge(app, CHANNEL + ":get", OWNER) == {"enabled": True, "limit": 6}
        assert (profile / "chat-completion-claims.json").stat().st_mode & 0o777 == 0o600


if __name__ == "__main__":
    parser = ArgumentParser(description=__doc__)
    parser.add_argument("--package", required=True, type=lambda path: Path(path).resolve(strict=True))
    args = parser.parse_args()
    for protocol in PROTOCOLS:
        with TemporaryDirectory(prefix="am-completion-claims-") as folder:
            verify(args.package, Path(folder), protocol)
        print(f"Verified hollow completion claims over {protocol}.")
