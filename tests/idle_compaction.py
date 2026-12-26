"""Qualify one real idle minute and scoped compaction in the standalone ELF package."""

from argparse import ArgumentParser
from contextlib import contextmanager, suppress
from hashlib import sha256
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
import json
from pathlib import Path
from tempfile import TemporaryDirectory
from threading import Event, Thread

from agent_tasks import application
from chat_partial_recovery import prepare
from desktop_window_actions import until
from elf_package import bridge
from local_chat import MODEL, add_source, start_payload
from movie_media import private_dir
from movie_workbench import OWNER
from workspace_bridge import create_threads


PAGE = "idle-native-page"
SUMMARY = "The original design uses a signed receipt; the outstanding question is the display label."


@contextmanager
def inference():
    seen = []
    entered = Event()
    release = Event()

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
            seen.append(request)
            transcript = "\n".join(item["content"] for item in request["messages"])
            if "Prepare a concise factual memory" in transcript:
                assert "DROPPED-MIDDLE" in transcript and "OPENING-KEEP" not in transcript and "LATEST-KEEP" not in transcript
                assert not request.get("tools")
                entered.set()
                assert release.wait(15)
                answer = SUMMARY
            else:
                answer = "Fixture follow-up."
            with suppress(BrokenPipeError, ConnectionResetError):
                self.send_response(200)
                self.send_header("Content-Type", "text/event-stream")
                self.end_headers()
                event = {"choices": [{"delta": {"content": answer}, "finish_reason": "stop"}]}
                self.wfile.write(("data: " + json.dumps(event) + "\n\ndata: [DONE]\n\n").encode())

    with ThreadingHTTPServer(("127.0.0.1", 0), Provider) as server:
        worker = Thread(target=server.serve_forever, daemon=True)
        worker.start()
        try:
            yield f"http://127.0.0.1:{server.server_port}/v1", seen, entered, release
        finally:
            release.set()
            server.shutdown()
            worker.join(timeout=3)



def send(port, source, seen, prompt, run, native, previous):
    request = prepare(port, source, prompt, run, "primary") if native else start_payload(source, run, prompt)
    request.update(threadId="primary", messages=previous + request["messages"], useTools=False)
    turn = bridge(port, "chat:stream", request, *([OWNER, PAGE] if native else []))
    cursor = 0

    def read():
        nonlocal cursor
        result = bridge(port, "chat:drain", turn["id"], turn["receipt"], cursor)
        cursor = result["cursor"]
        return result["phase"] == "complete"

    until(read, "fixture follow-up", timeout=12)
    return "\n".join(row["content"] for row in seen[-1]["messages"])


def verify(package, room):
    profile = private_dir(room / "profile")
    settings = profile / "idle-compaction.json"
    with inference() as (url, seen, entered, release):
        with application(package, room / "server", profile) as (port, _):
            source = add_source(port, url, MODEL)
            create_threads(port, "primary", "other")
            assert bridge(port, "chat:renderer-ready", OWNER, PAGE)
            state = lambda: bridge(port, "idle-compaction:get", OWNER)
            update = lambda patch, **args: bridge(port, "idle-compaction:update", OWNER, patch, **args)
            activity = lambda thread: bridge(port, "idle-compaction:activity", OWNER, PAGE, thread)
            bridge(port, "idle-compaction:get", "outside", status=403)
            bridge(port, "idle-compaction:activity", OWNER, "stale-page", "primary", status=403)
            assert state()["phase"] == "off"
            assert state()["preferences"] == {"enabled": False, "idleMinutes": 5, "minimumTokens": 8192}
            update({"idleMinutes": 0}, status=422)
            update({"minimumTokens": 2047}, status=422)
            assert not settings.exists()
            update({"enabled": True, "idleMinutes": 1, "minimumTokens": 2048})
            assert settings.stat().st_mode & 0o777 == 0o600

            opening = ["OPENING-KEEP", "Acknowledged opening."]
            old = [("DROPPED-MIDDLE-%s " % index) * 135 for index in range(4)]
            tail = ["LATEST-KEEP-ONE", "Keep first answer.", "LATEST-KEEP-TWO", "Keep second answer."]
            history = [{"id": f"history-{index}", "content": text, "role": "user" if index % 2 == 0 else "assistant"}
                       for index, text in enumerate(opening + old + tail)]
            stored = bridge(port, "conversations:load")
            stored["threads"][0].update(providerId=source["id"], modelId=MODEL, messages=history)
            bridge(port, "conversations:save", stored)
            assert activity("primary") is None and state()["phase"] == "waiting"
            assert not entered.wait(.5)
            assert entered.wait(75), (state(), seen)
            assert state()["phase"] == "running"
            assert bridge(port, "conversations:load")["threads"][0]["messages"] == history
            release.set()
            until(lambda: state()["phase"] == "complete", "the background summary committed", timeout=20)
            assert state()["lastCompactedMessages"] == len(old) + 1 and state()["lastCompletedAt"] > 0
            assert bridge(port, "conversations:load")["threads"][0]["messages"] == history


            public = send(port, source, seen, "PUBLIC-FOLLOW-UP", "idle-public", False, history)
            assert "DROPPED-MIDDLE" in public and SUMMARY not in public
            native = send(port, source, seen, "NATIVE-FOLLOW-UP", "idle-private", True, history)
            assert SUMMARY in native and "DROPPED-MIDDLE" not in native
            assert all(value in native for value in ("OPENING-KEEP", "LATEST-KEEP-ONE", "LATEST-KEEP-TWO", "NATIVE-FOLLOW-UP"))
            retained = bridge(port, "conversations:load")
            latest = retained["threads"][0]["messages"]
            assert latest[:len(history)] == history and all(SUMMARY not in item["content"] for item in latest)
            fold = profile / ("idle-compaction-" + sha256(b"primary").hexdigest() + ".json")
            assert fold.stat().st_mode & 0o777 == 0o600
            assert SUMMARY in fold.read_text() and "DROPPED-MIDDLE" not in fold.read_text()
            assert update({"enabled": False})["phase"] == "off"
            assert json.loads(settings.read_text())["preferences"] == {"enabled": False, "idleMinutes": 1, "minimumTokens": 2048}

        with application(package, room / "restart", profile) as (port, _):
            persisted = bridge(port, "idle-compaction:get", OWNER)
            assert persisted["preferences"] == {"enabled": False, "idleMinutes": 1, "minimumTokens": 2048}
            assert persisted["phase"] == "off"
            assert bridge(port, "chat:renderer-ready", OWNER, PAGE)
            resumed = send(port, source, seen, "RESUMED-FOLLOW-UP", "idle-resumed", True, history)
            assert SUMMARY in resumed and "DROPPED-MIDDLE" not in resumed
            retained = bridge(port, "conversations:load")
            retained["threads"][0]["messages"][2]["content"] = "A live edit replaced the saved middle of the conversation."
            bridge(port, "conversations:save", retained)
            stale = send(port, source, seen, "STALE-FOLLOW-UP", "idle-stale", True, history)
            assert SUMMARY not in stale and "DROPPED-MIDDLE" in stale
            retained = bridge(port, "conversations:load")
            retained["threads"] = [thread for thread in retained["threads"] if thread["id"] != "primary"]
            retained["activeThreadId"] = "other"
            bridge(port, "conversations:save", retained)
            assert not fold.exists()


if __name__ == "__main__":
    parser = ArgumentParser(description=__doc__)
    parser.add_argument("--package", type=Path, required=True)
    with TemporaryDirectory(prefix="antimatter-idle-compaction-") as root:
        verify(parser.parse_args().package.resolve(strict=True), Path(root))
    print("The standalone host compacted a confirmed idle Chat and preserved its visible transcript.")
