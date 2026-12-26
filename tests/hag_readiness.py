#!/usr/bin/env python3
"""Verify the experimental HAG readiness and prompt boundary without a device or weights."""

from argparse import ArgumentParser
from contextlib import contextmanager, suppress
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
import json
import os
from pathlib import Path
import subprocess
import sys
from tempfile import TemporaryDirectory
from threading import Thread

from elf_package import private_env
from movie_media import private_dir, put_private


ROOT = Path(__file__).resolve().parents[1]
MODEL = "qwen3-0.6b-hag-16k"
FIXED = "You are a text-only experimental assistant. Answer briefly. No tools or project access are available. /no_think"
INFO = {"schema_version": 1, "generation": 2, "service": "beholdd", "runtime": "native", "operations": {"unload": True},
        "execution_backends": ["cpu", "hag"], "architectures": ["qwen3"], "model_formats": ["gguf"]}
ROW = {"id": MODEL, "loaded": False, "execution_limits": {"max_evaluated_tokens": 16384}}
OWNER_CHANGED = "The owned HAG listener changed before it could be verified."
METADATA_ERROR = "The owned HAG runtime did not return bounded JSON."
CAPABILITY_ERROR = "The owned HAG runtime did not report a native HAG backend and unload support."
CATALOG_ERROR = "The owned HAG runtime did not report the required model and execution limit."
INFO_PATH = "/v1/beholdd/info"
MODELS_PATH = "/v1/models"
CHAT_PATH = "/v1/chat/completions"
ANSWER = "The short local HAG reply."


@contextmanager
def peer(case):
    requests = []
    submitted = []

    class Handler(BaseHTTPRequestHandler):
        def log_message(self, *_):
            pass

        def do_POST(self):
            requests.append(self.path)
            assert case == "chat-turn" and self.path == CHAT_PATH and self.headers.get("Authorization") is None
            submitted.append(json.loads(self.rfile.read(int(self.headers["Content-Length"]))))
            opened = {"choices": [{"delta": {"content": ANSWER}, "finish_reason": None}]}
            finished = {"choices": [{"delta": {}, "finish_reason": "stop"}]}
            body = b"".join(b"data: " + json.dumps(row).encode() + b"\n\n" for row in (opened, finished)) + b"data: [DONE]\n\n"
            self.send_response(200)
            self.send_header("Content-Type", "text/event-stream")
            self.send_header("Content-Length", str(len(body)))
            self.end_headers()
            self.wfile.write(body)

        def do_GET(self):
            requests.append(self.path)
            assert self.path in (INFO_PATH, MODELS_PATH) and self.headers.get("Authorization") is None
            status, mime = 200, "application/json; charset=utf-8"
            if self.path == INFO_PATH:
                if case == "missing-hag":
                    value = INFO | {"execution_backends": ["cpu"]}
                elif case == "missing-unload":
                    value = INFO | {"operations": {"unload": False}}
                elif case == "unknown-runtime":
                    value = INFO | {"runtime": "unknown"}
                else:
                    value = INFO
                if case == "wrong-mime":
                    mime = "text/html"
                if case == "redirect":
                    status = 302
                if case == "replaced-listener":
                    self.server.socket.close()
            else:
                if case in ("warm", "unexpected-warm"):
                    rows = [ROW | {"loaded": True}]
                elif case == "wrong-limit":
                    rows = [ROW | {"execution_limits": {"max_evaluated_tokens": 1024}}]
                elif case == "duplicate-models":
                    rows = [ROW, ROW]
                elif case == "wrong-model":
                    rows = [ROW | {"id": "different-native-model"}]
                else:
                    rows = [ROW]
                value = {"data": rows}
            data = json.dumps(value).encode()
            if case == "oversized-info":
                data += b" " * 65536
            if case == "broken-json":
                data = b"{"
            with suppress(BrokenPipeError, ConnectionResetError):
                self.send_response(status)
                self.send_header("Content-Type", mime)
                self.send_header("Content-Length", str(len(data)))
                if case == "redirect":
                    self.send_header("Location", f"http://127.0.0.1:{self.server.server_port}/v1/models")
                self.end_headers()
                self.wfile.write(data)

    with ThreadingHTTPServer(("127.0.0.1", 0), Handler) as server:
        worker = Thread(target=server.serve_forever, kwargs={"poll_interval": 0.025}, daemon=True)
        worker.start()
        try:
            yield server.server_port, requests, submitted
        finally:
            server.shutdown()
            worker.join(timeout=2)


def verify(args, directory, binary):
    directory.mkdir()
    artifact = directory / "hag-readiness.nil"
    options = ["--emit-binary-nil"] if binary else []
    subprocess.run([args.compiler, "--quiet", "--no-bundle", *options, "-I", args.stdlib, "-I", ROOT / "backend",
                    "-I", args.web / "src", "-o", artifact, ROOT / "tests/hag_readiness.matrix"], check=True, timeout=35)
    env = private_env(directory / "environment")

    def run(mode, **variables):
        completed = subprocess.run([args.interpreter, "--no-ai", "--memory-mode=safe", artifact],
                                   env=env | {"FIXTURE_MODE": mode} | variables, capture_output=True,
                                   text=True, timeout=8)
        assert completed.returncode == 0, (mode, completed.stdout, completed.stderr)
        return completed.stdout.strip()

    cases = {
        "good": (None, [INFO_PATH, MODELS_PATH]),
        "warm": (None, [INFO_PATH, MODELS_PATH]),
        "missing-hag": (CAPABILITY_ERROR, [INFO_PATH]),
        "missing-unload": (CAPABILITY_ERROR, [INFO_PATH]),
        "unknown-runtime": (CAPABILITY_ERROR, [INFO_PATH]),
        "wrong-mime": (METADATA_ERROR, [INFO_PATH]),
        "redirect": (METADATA_ERROR, [INFO_PATH]),
        "oversized-info": (METADATA_ERROR, [INFO_PATH]),
        "broken-json": (METADATA_ERROR, [INFO_PATH]),
        "wrong-limit": (CATALOG_ERROR, [INFO_PATH, MODELS_PATH]),
        "wrong-model": (CATALOG_ERROR, [INFO_PATH, MODELS_PATH]),
        "duplicate-models": (CATALOG_ERROR, [INFO_PATH, MODELS_PATH]),
        "unexpected-warm": (CATALOG_ERROR, [INFO_PATH, MODELS_PATH]),
        "wrong-owner": (OWNER_CHANGED, []),
        "replaced-listener": (OWNER_CHANGED, [INFO_PATH]),
        "cancel": (METADATA_ERROR, []),
    }
    for case, (expected, paths) in cases.items():
        with peer(case) as (port, requests, submitted):
            output = run(case, FIXTURE_PID=str(os.getpid()), FIXTURE_PORT=str(port))
            assert requests == paths and not submitted, (case, requests)
            if expected:
                assert output == expected, (case, output)
            else:
                source = json.loads(output)
                assert source["id"] == "bundled-hag-experimental" and source["kind"] == "beholdd"
                assert source["baseUrl"] == f"http://127.0.0.1:{port}/v1"
                assert len(source["models"]) == 1 and source["models"][0]["maxEvaluatedTokens"] == 16384

    message = {"role": "user", "id": "last-note", "content": "A plain request 🧪"}
    request = {"model": MODEL, "messages": [message], "useTools": False,
               "standingInstructions": "PRIVATE STATIC PREFERENCE", "thinkingLevel": "high"}
    history = {"messages": [message]}
    normalized = run("wire", FIXTURE_CHAT=json.dumps(request), FIXTURE_VISIBLE=json.dumps(history))
    assert json.loads(normalized) == {
        "model": MODEL, "temperature": 0, "max_tokens": 64, "stream": True,
        "messages": [{"role": "system", "content": FIXED}, {"role": "user", "content": message["content"]}],
    }
    profile = private_dir(directory / "owned-chat")
    snapshot = {"version": 1, "activeThreadId": "fixture-thread", "pinned": [], "drafts": {}, "threads": [{
        "id": "fixture-thread", "title": "HAG fixture", "createdAt": 1,
        "messages": [message, {"id": "hag-fixture-reply", "role": "assistant", "content": ""}],
    }]}
    put_private(profile / "conversations.json", json.dumps(snapshot).encode())
    chat = request | {"providerId": "bundled-hag-experimental", "threadId": "fixture-thread",
                      "requestId": "hag-fixture-reply", "responseMessageId": "hag-fixture-reply"}
    with peer("chat-turn") as (port, requests, submitted):
        streamed = run("chat-turn", FIXTURE_PID=str(os.getpid()), FIXTURE_PORT=str(port),
                       FIXTURE_PROFILE=str(profile), FIXTURE_CHAT=json.dumps(chat))
        assert streamed == f"complete\n{ANSWER}", streamed
        assert requests == [INFO_PATH, MODELS_PATH, CHAT_PATH] and submitted == [json.loads(normalized)], submitted

    cases = (
        (request | {"useTools": True}, history, "supports bounded text-only"),
        (request | {"maxTokens": 65}, history, "supports bounded text-only"),
        (request | {"temperature": 1}, history, "supports bounded text-only"),
        (request | {"messages": [message | {"content": "🧪" * 245}]}, history, "preview budget"),
        (request | {"messages": [{"role": "system", "content": "Different instructions"}, message]}, history, "supports bounded text-only"),
        (request, {"messages": [message | {"attachments": [{"name": "private-asset"}]}]}, "contains files, tool history"),
    )
    for candidate, saved, problem in cases:
        output = run("wire", FIXTURE_CHAT=json.dumps(candidate), FIXTURE_VISIBLE=json.dumps(saved))
        assert problem in output and "PRIVATE STATIC PREFERENCE" not in output, output


if __name__ == "__main__":
    # The Linux ownership check expects an absolute executable in the observed argv.
    if not Path(os.fsdecode(Path("/proc/self/cmdline").read_bytes().split(b"\0", 1)[0])).is_absolute():
        executable = Path(sys.executable).resolve()
        os.execv(executable, [str(executable), str(Path(__file__).resolve()), *sys.argv[1:]])
    parser = ArgumentParser(description=__doc__)
    for name in ("compiler", "interpreter", "stdlib", "web"):
        parser.add_argument("--" + name, type=lambda value: Path(value).resolve(strict=True), required=True)
    args = parser.parse_args()
    with TemporaryDirectory(prefix="am-hag-readiness-") as room:
        for binary in (False, True):
            verify(args, Path(room) / ("binary" if binary else "text"), binary)
    print("Verified exact HAG source, native/cold catalog, loopback ownership and text-only wire in both NIL formats.")
