"""Test opt-in, bounded native Chat continuation in the standalone ELF package."""

from argparse import ArgumentParser
from contextlib import contextmanager, suppress
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
import json
from pathlib import Path
from tempfile import TemporaryDirectory
from threading import Thread

from agent_tasks import application
from chat_partial_recovery import prepare
from desktop_window_actions import until
from elf_package import bridge
from image_preview import choose
from local_chat import MODEL, add_source, start_payload
from memory_tools import call, tool_results
from movie_media import private_dir
from movie_workbench import OWNER
from workspace_bridge import create_threads


PAGE = "automatic-continuation-page"
MID_WORK = "Now let me check the result:"
HANDOFF = "Let me know if you want the result explained."
RESULT = "LOCAL-FIXTURE-READ"
FINAL = "The requested work is complete."


@contextmanager
def inference():
    traces = {}

    class Provider(BaseHTTPRequestHandler):
        def log_message(self, *_):
            pass

        def do_GET(self):
            assert self.path == "/v1/models"
            data = json.dumps({"data": [{"id": MODEL}]}).encode()
            self.send_response(200)
            self.send_header("Content-Type", "application/json")
            self.send_header("Content-Length", str(len(data)))
            self.end_headers()
            self.wfile.write(data)

        def do_POST(self):
            assert self.path == "/v1/chat/completions" and self.headers.get("Authorization") is None
            request = json.loads(self.rfile.read(int(self.headers["Content-Length"])))
            messages = request["messages"]
            cue = next(item["content"] for item in messages if item["role"] == "user")
            rounds = traces.setdefault(cue, [])
            rounds.append(request)
            phase = len(rounds)
            reply = {}
            finish = "stop"
            if cue in {"No tools", "Untrusted browser"}:
                reply["content"] = MID_WORK
            elif cue in {"Round extension", "Round extension disabled"} and phase <= 5:
                reply["tool_calls"] = [{"index": 0, **call(f"read-{phase}", "read_file", path=f"fixture-{phase}.txt")}]
                finish = "tool_calls"
            elif phase == 1:
                reply["tool_calls"] = [{"index": 0, **call("read-once", "read_file", path="fixture.txt")}]
                finish = "tool_calls"
            elif cue == "Round extension":
                assert phase == 6 and "Antimatter extended" in json.dumps(request)
                assert len(tool_results(request)) == 5 and RESULT in tool_results(request)[-1]["content"]
                reply["content"] = FINAL
            elif phase == 2:
                [output] = tool_results(request)
                assert RESULT in output["content"]
                reply["content"] = HANDOFF if cue == "User handoff" else MID_WORK
            else:
                assert phase == 3 and "Antimatter is continuing" in json.dumps(request)
                assert any(item["role"] == "assistant" and MID_WORK in (item["content"] or "") for item in messages)
                assert RESULT in tool_results(request)[-1]["content"]
                reply["content"] = MID_WORK if cue == "One allowance only" else FINAL
            with suppress(BrokenPipeError, ConnectionResetError):
                self.send_response(200)
                self.send_header("Content-Type", "text/event-stream")
                self.end_headers()
                packet = {"choices": [{"delta": reply, "finish_reason": finish}]}
                self.wfile.write(("data: " + json.dumps(packet) + "\n\ndata: [DONE]\n\n").encode())

    with ThreadingHTTPServer(("127.0.0.1", 0), Provider) as host:
        worker = Thread(target=host.serve_forever, daemon=True)
        worker.start()
        try:
            yield f"http://127.0.0.1:{host.server_port}/v1", traces
        finally:
            host.shutdown()
            worker.join(timeout=3)


def verify(bundle, room):
    profile = private_dir(room / "profile")
    workspace = private_dir(room / "workspace")
    (workspace / "fixture.txt").write_text(RESULT)
    for phase in range(1, 6):
        (workspace / f"fixture-{phase}.txt").write_text(RESULT)
    with inference() as (url, traces), application(bundle, room / "server", profile) as (port, _):
        source = add_source(port, url, MODEL)
        create_threads(port, "primary")
        choose(port, room / "server/exchange", "primary", workspace)
        assert bridge(port, "chat:renderer-ready", OWNER, PAGE)
        read = lambda: bridge(port, "chat-auto-continue:get", OWNER)
        update = lambda settings: bridge(port, "chat-auto-continue:set", OWNER, settings)
        assert read() == {"enabled": False, "maxContinues": 3, "onRoundLimit": True}
        bridge(port, "chat-auto-continue:set", "not-the-owner", {"enabled": True}, status=403)

        def run(case, count, *, native=True, phase="complete"):
            run_id = "continuation-" + str(len(traces))
            payload = prepare(port, source, case, run_id) if native else start_payload(source, run_id, case)
            turn = bridge(port, "chat:stream", payload | {"useTools": True, "accessMode": "read"},
                          *([OWNER, PAGE] if native else []))
            cursor = 0
            visible = ""
            notices = []

            def drain():
                nonlocal cursor, visible
                result = bridge(port, "chat:drain", turn["id"], turn["receipt"], cursor)
                cursor = result["cursor"]
                visible += "".join(event["content"] for event in result["events"] if event["kind"] == "content")
                notices.extend(event["content"] for event in result["events"] if event["kind"] == "auto-continued")
                return result if result["phase"] != "running" else None

            finished = until(drain, f"finished {case}", timeout=15)
            assert finished["phase"] == phase and len(traces[case]) == count, (finished, {key: len(value) for key, value in traces.items()})
            expected = {"Continue active work": ["stopped-mid-work"], "One allowance only": ["stopped-mid-work"],
                        "Round extension": ["round-limit"]}
            assert notices == expected.get(case, []), (case, notices)
            return visible

        assert MID_WORK in run("Off by default", 2)
        assert update({"enabled": True, "maxContinues": 1})["enabled"]
        assert FINAL in run("Continue active work", 3)
        assert FINAL not in run("One allowance only", 3)
        assert HANDOFF in run("User handoff", 2)
        assert MID_WORK in run("No tools", 1)
        assert MID_WORK in run("Untrusted browser", 1, native=False)
        assert bridge(port, "chat-turn-budget:set", OWNER, {"enabled": True, "limit": 4}) == {"enabled": True, "limit": 4}
        update({"onRoundLimit": False})
        run("Round extension disabled", 5, phase="failed")
        update({"onRoundLimit": True})
        assert FINAL in run("Round extension", 6)
        assert update({"maxContinues": 80})["maxContinues"] == 50

    with application(bundle, room / "restart", profile) as (port, _):
        assert bridge(port, "chat-auto-continue:get", OWNER) == {"enabled": True, "maxContinues": 50, "onRoundLimit": True}
        assert (profile / "chat-auto-continue.json").stat().st_mode & 0o777 == 0o600


if __name__ == "__main__":
    parser = ArgumentParser(description=__doc__)
    parser.add_argument("--package", type=Path, required=True)
    with TemporaryDirectory(prefix="antimatter-auto-continue-") as directory:
        verify(parser.parse_args().package.resolve(strict=True), Path(directory))
    print("Desktop Chat honored opt-in continuation, completed tool results, user handoff, and a bounded tool allowance extension.")
