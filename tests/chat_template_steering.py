"""Private OpenAI-compatible template admission around a real Chat tool boundary."""

from argparse import ArgumentParser
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
import json
from pathlib import Path
from tempfile import TemporaryDirectory
from threading import Thread

from agent_tasks import application
from assistant_setup import DEFAULT_IDENTITY
from chat_partial_recovery import prepare
from desktop_window_actions import until
from elf_package import bridge
from image_preview import choose
from local_chat import MODEL, wait_for_update
from memory_tools import call
from movie_media import private_dir
from movie_workbench import OWNER
from workspace_bridge import create_threads

STRICT = "After the optional system message, conversation roles must alternate user and assistant roles except for tool calls and results."
ALTERNATE = "After the optional system message, conversation roles must alternate user/assistant/user/assistant/..."
NOTE = "Pause the previous task and answer this correction."
BOUNDARY = "[Antimatter conversation boundary:"


def verify(bundle, root):
    seen = {}

    class Source(BaseHTTPRequestHandler):
        def log_message(self, *_):
            pass

        def document(self, document, status=200):
            body = json.dumps(document).encode()
            self.send_response(status)
            self.send_header("Content-Type", "application/json")
            self.send_header("Content-Length", str(len(body)))
            self.end_headers()
            self.wfile.write(body)

        def do_GET(self):
            self.document({"data": [{"id": MODEL}]})

        def do_POST(self):
            assert self.path == "/v1/chat/completions"
            request = json.loads(self.rfile.read(int(self.headers["Content-Length"])))
            rows = request["messages"]
            prompt = next(row["content"] for row in rows if row["role"] == "user")
            attempts = seen.setdefault(prompt, [])
            attempts.append(request)
            if len(attempts) == 1:
                task = call("unapproved", "remember", name="guarded", content="Do not save.")
                self.document({"choices": [{"message": {"tool_calls": [task]}, "finish_reason": "tool_calls"}]})
                return
            if prompt in ("unrelated", "credential", "generic", "retry-failed"):
                reason = "Text mentioning " + STRICT if prompt == "unrelated" else STRICT
                self.document({"error": reason}, 401 if prompt == "credential" else 500)
                return
            if not any(str(row.get("content")).startswith(BOUNDARY) for row in rows):
                if prompt == "second-model":
                    self.document({"error": ALTERNATE}, 422)
                else:
                    self.document({"error": {"message": "template trace\r\nError: Jinja Exception: " + STRICT + "\r\n"}}, 400)
                return
            if prompt == "at-limit" and rows[-1]["role"] == "user":
                requested = call("new-instruction", "read_file", path="fixture.txt")
                self.document({"choices": [{"message": {"tool_calls": [requested]}, "finish_reason": "tool_calls"}]})
                return
            self.document({"choices": [{"message": {"content": "Corrected."}, "finish_reason": "stop"}]})

    profile = private_dir(root / "profile")
    workspace = private_dir(root / "project")
    (workspace / "fixture.txt").write_text("Verified one extra batch.")
    with ThreadingHTTPServer(("127.0.0.1", 0), Source) as server, application(bundle, root / "server", profile) as (port, _):
        thread = Thread(target=server.serve_forever, daemon=True)
        thread.start()
        try:
            url = f"http://127.0.0.1:{server.server_port}/v1"
            for kind in ("llama-cpp", "openai-compatible"):
                bridge(port, "providers:add", {"id": kind, "name": kind, "kind": kind, "baseUrl": url,
                       "protocol": "openai-chat", "apiKey": "", "models": [{"id": m, "name": m} for m in (MODEL, "second")]})
            create_threads(port, "primary")
            choose(port, root / "server/exchange", "primary", workspace)
            assert bridge(port, "chat:renderer-ready", OWNER, "page")

            def scenario(prompt, attempts, *, model=MODEL, failed=False):
                kind = "openai-compatible" if prompt == "generic" else "llama-cpp"
                payload = prepare(port, {"id": kind, "models": [{"id": model}]}, prompt, "run-" + prompt)
                token = bridge(port, "chat:stream", payload | {"useTools": True, "accessMode": "ask"}, OWNER, "page")
                def pending():
                    result = bridge(port, "chat:drain", token["id"], token["receipt"], 0)
                    assert result["phase"] == "running", result
                    return any(json.loads(item["content"]).get("awaitingApproval") for item in result["events"] if item["kind"] == "tool")
                until(pending, "private memory approval")
                assert bridge(port, "chat:steer", token["id"], token["receipt"], NOTE, True)
                result = wait_for_update(port, token, 0, lambda item: item["phase"] != "running")
                assert result["phase"] == ("failed" if failed else "complete"), result
                assert len(seen[prompt]) == attempts, (prompt, len(seen[prompt]))
                for request in seen[prompt][1:]:
                    rows = request["messages"]
                    pos = next(i for i, row in enumerate(rows) if row.get("content") == NOTE)
                    assert pos > next(i for i, row in enumerate(rows) if row.get("tool_call_id") == "unapproved")
                    assert sum(row.get("content") == NOTE for row in rows) == 1
                    assert all("userOrigin" not in row for row in rows)
                return seen[prompt]

            for prompt in ("generic", "credential", "unrelated"):
                scenario(prompt, 2, failed=True)
            scenario("retry-failed", 3, failed=True)
            initial, original, repaired = scenario("strict", 3)
            for attempt in (initial, original, repaired):
                system, = [row["content"] for row in attempt["messages"] if row["role"] == "system"]
                assert system.startswith(DEFAULT_IDENTITY) and system.count(DEFAULT_IDENTITY) == 1
            assert not any(str(row.get("content")).startswith(BOUNDARY) for row in original["messages"])
            assert repaired["messages"][-2]["role"] == "assistant" and repaired["messages"][-2]["content"].startswith(BOUNDARY)
            assert repaired["messages"][:-2] == original["messages"][:-1]
            assert repaired["messages"][-1] == original["messages"][-1]
            assert initial["tools"] == original["tools"] == repaired["tools"]
            scenario("learned", 2)
            scenario("second-model", 3, model="second")
            bridge(port, "chat-turn-budget:set", OWNER, {"enabled": True, "limit": 1})
            attempts = scenario("at-limit", 3)
            assert any(row.get("tool_call_id") == "new-instruction" and "Verified one extra batch." in row["content"]
                       for row in attempts[-1]["messages"])
            assert bridge(port, "memory:state", {"threadId": "primary"})["project"]["notes"] == []
        finally:
            server.shutdown()
            thread.join(timeout=5)


if __name__ == "__main__":
    parser = ArgumentParser(description=__doc__)
    parser.add_argument("--package", type=Path, required=True)
    args = parser.parse_args()
    with TemporaryDirectory(prefix="am-local-template-") as folder:
        verify(args.package.resolve(strict=True), Path(folder))
    print("Verified chronological corrections, bounded local template retries, per-model learning, and final-budget guidance.")
