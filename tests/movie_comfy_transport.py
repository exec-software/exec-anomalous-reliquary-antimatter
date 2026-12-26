#!/usr/bin/env python3
"""Exercise private loopback ComfyUI Movie dispatch, polling, streaming and cancellation."""

from contextlib import contextmanager
from hashlib import sha256
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
import json
import os
from pathlib import Path
import re
import subprocess
import tempfile
from threading import Event, Thread
from urllib.parse import quote

from elf_package import private_env
from movie_media import make_video


ROOT = Path(__file__).resolve().parents[1]
FOLDER = "Scene λ + & #%/nested?"
PROMPT_ID = "test_0123-ABC"


@contextmanager
def engine(scenario, clip, suffix="webm"):
    calls = []
    posts = []
    history_polls = 0
    release = Event()
    expected_query = f"/api/view?filename=first.{suffix.upper()}&subfolder={quote(FOLDER, safe='')}&type=temp"

    class Handler(BaseHTTPRequestHandler):
        protocol_version = "HTTP/1.1"

        def log_message(self, *_):
            pass

        def reply(self, data=b"", mime="application/json", status=200, size=None, location=None):
            self.send_response(status)
            self.send_header("Content-Type", mime)
            self.send_header("Content-Length", str(len(data) if size is None else size))
            if location is not None:
                self.send_header("Location", location)
            self.send_header("Connection", "close")
            self.end_headers()
            self.close_connection = True
            if data:
                self.wfile.write(data)

        def document(self, body, **kwargs):
            self.reply(json.dumps(body).encode(), **kwargs)

        def do_POST(self):
            calls.append(("POST", self.path))
            assert self.path == "/api/prompt" and not self.headers.get("Authorization")
            assert self.headers["Content-Type"] == "application/json"
            posts.append(json.loads(self.rfile.read(int(self.headers["Content-Length"]))))
            if scenario == "bad-id":
                self.document({"prompt_id": "../interrupt"})
            elif scenario == "json-limit":
                self.reply(size=1048577)
            elif scenario == "submit-errors":
                self.document({"error": "private raw prompt detail", "node_errors": {}})
            else:
                self.document({"prompt_id": PROMPT_ID})

        def do_GET(self):
            nonlocal history_polls
            calls.append(("GET", self.path))
            assert not self.headers.get("Authorization")
            if self.path == f"/api/history/{PROMPT_ID}":
                history_polls += 1
                if scenario == "pending" and history_polls == 1:
                    self.document({"another-id": {"status": {"completed": True}}})
                    return
                if scenario == "workflow-error":
                    self.document({PROMPT_ID: {"status": {"completed": True, "status_str": "error", "data": "private raw detail"}}})
                    return
                good = {"filename": f"first.{suffix.upper()}", "subfolder": FOLDER, "type": "temp"}
                rows = [
                    {"filename": "../wrong.webm"}, {"filename": "bad.webm", "subfolder": "nested/../outside"},
                    {"filename": "bad.webm", "subfolder": r"outside\other"},
                    {"filename": "bad.webm", "subfolder": "nested/.. "},
                    {"filename": "bad.webm", "subfolder": "/outside"},
                    {"filename": "bad.webm", "subfolder": "C:outside"},
                    {"filename": "bad.webm", "subfolder": "nested\0outside"},
                    {"filename": "bad.webm", "type": "input"}, {"filename": "bad.webm", "type": "output\0"},
                    {"filename": "unsupported.mov"},
                ]
                if scenario != "missing":
                    rows.append(good)
                nodes = {"2": {"videos": [{"filename": "preview.png"}], "gifs": rows}}
                if scenario != "missing":
                    nodes = {"10": {"videos": [{"filename": "wrong.mp4"}]}, **nodes}
                self.document({PROMPT_ID: {
                    "status": {"completed": True, "status_str": "success"}, "outputs": nodes,
                }})
                return

            assert self.path == expected_query, self.path
            if scenario == "redirect":
                self.reply(status=302, location="/must-not-follow")
                return
            if scenario == "length-limit":
                self.reply(mime="application/octet-stream", size=len(clip))
                return
            if scenario == "mismatch":
                self.reply(clip, mime="video/mp4" if suffix == "webm" else "video/webm")
                return
            if scenario == "empty":
                self.reply(mime=f"video/{suffix}")
                return
            if scenario == "truncated":
                self.reply(clip[:17], mime=f"video/{suffix}", size=len(clip))
                return
            if scenario in ("chunked", "cancel-download"):
                self.send_response(200)
                self.send_header("Content-Type", f"Video/{suffix}; fixture=1")
                self.send_header("Transfer-Encoding", "chunked")
                self.end_headers()
                self.wfile.write(b"11\r\n" + clip[:17] + b"\r\n")
                self.wfile.flush()
                if scenario == "cancel-download":
                    assert release.wait(5)
                    return
                tail = clip[17:]
                self.wfile.write(f"{len(tail):x}\r\n".encode() + tail + b"\r\n0\r\n\r\n")
                return
            self.reply(clip, mime="application/octet-stream")

        def do_DELETE(self):
            calls.append(("DELETE", self.path))
            self.reply(status=500)

    with ThreadingHTTPServer(("127.0.0.1", 0), Handler) as server:
        worker = Thread(target=server.serve_forever, daemon=True)
        worker.start()
        try:
            yield f"http://127.0.0.1:{server.server_port}/api/", expected_query, calls, posts
        finally:
            release.set()
            server.shutdown()
            worker.join(5)


def check_cases(invoke, webm, mp4):
    for invalid in ("http://localhost:8188", "http://127.0.0.2:8188", "https://127.0.0.1:8188",
                    "http://user@127.0.0.1:8188", "http://127.0.0.1", "http://127.0.0.1:65536",
                    "http://127.0.0.1:8188/?foo=1", "http://127.0.0.1:8188/api/../private",
                    "http://127.0.0.1:8188/api/%2e%2e", "http://127.0.0.1:8188//api"):
        assert "unauthenticated ComfyUI" in invoke(invalid, rejected=True)
    assert "512 MiB" in invoke("http://127.0.0.1:8188", limit=536870913, rejected=True)
    for scenario, terminal, hint in [
        ("pending", "done", ""), ("chunked", "done", ""), ("cancel-wait", "cancelled", ""),
        ("cancel-download", "cancelled", ""), ("submit-errors", "failed", "invalid prompt ID"),
        ("bad-id", "failed", "invalid prompt ID"), ("json-limit", "failed", "1 MiB"),
        ("workflow-error", "failed", "runtime log"), ("missing", "failed", "no supported video"),
        ("redirect", "failed", "HTTP 302"), ("mismatch", "failed", "incompatible video"),
        ("empty", "failed", "empty video"), ("length-limit", "failed", "size limit"),
        ("truncated", "failed", "complete ComfyUI video"),
    ]:
        suffix = "mp4" if scenario == "chunked" else "webm"
        video = mp4 if suffix == "mp4" else webm
        with engine(scenario, video, suffix) as (url, query, calls, posts):
            result = invoke(url, mode=scenario, limit=len(video) - 1 if scenario == "length-limit" else 536870912)
            state, problem, mime, received, declared, seed, fragments, digest = result
        assert state == terminal and hint in problem, (scenario, result, calls)
        assert "private raw" not in problem
        assert seed == "17"
        assert calls[0] == ("POST", "/api/prompt")
        assert all(method != "DELETE" and "/interrupt" not in path and "/queue" not in path for method, path in calls)
        assert len(posts) == 1 and re.fullmatch(r"[0-9a-f-]{36}", posts[0]["client_id"])
        assert posts[0]["prompt"] == {"1": {"class_type": "Fixture", "inputs": {
            "text": "A fixture leaves %seed% literal", "seed": 17, "width": 1280, "height": 704, "seconds": 3, "fps": 24,
        }}}
        if scenario in {"pending", "chunked", "cancel-download", "redirect", "mismatch", "empty", "length-limit", "truncated"}:
            assert calls[-1] == ("GET", query), calls
        else:
            assert all("/view" not in path for _, path in calls)
        if scenario == "cancel-wait":
            assert calls == [("POST", "/api/prompt")]
        if scenario == "pending":
            assert calls.count(("GET", f"/api/history/{PROMPT_ID}")) == 2
        if state == "done":
            assert mime == f"video/{suffix}" and int(received) == len(video) and int(fragments) >= 1
            assert int(declared) == (0 if scenario == "chunked" else len(video))
            assert digest == sha256(video).hexdigest()
        if scenario == "cancel-download":
            assert received == "17" and digest == sha256(video[:17]).hexdigest()


def main():
    sdk = Path(os.environ.get("NIL_SDK", ROOT / "build/nil-sdk"))
    stdlib = Path(os.environ.get("NIL_STD", ROOT / "build/deps/nil/nilstd/src"))
    web_files = Path(os.environ.get("NIL_WEB_ROOT", ROOT / "build/deps/nil-web")) / "src"
    compiler = Path(os.environ.get("NIL_COMPILER", sdk / "bin/nilcompiler"))
    interpreter = Path(os.environ.get("NIL_INTERPRETER", sdk / "bin/nilinterpreter"))
    with tempfile.TemporaryDirectory(prefix="antimatter-comfy-transport-") as scratch:
        root = Path(scratch)
        env = private_env(root / "runtime")
        webm = make_video(root, env)
        mp4_path = root / "synthetic.mp4"
        subprocess.run(["gst-launch-1.0", "-q", "videotestsrc", "num-buffers=12", "!", "video/x-raw,width=240,height=144",
                        "!", "x264enc", "!", "mp4mux", "!", "filesink", f"location={mp4_path}"],
                       env=env, check=True, timeout=12)
        mp4 = mp4_path.read_bytes()
        for name, options in (("text", []), ("binary", ["--emit-binary-nil"])):
            artifact = root / f"{name}.nil"
            subprocess.run([compiler, "--quiet", "--no-bundle", *options, "-I", stdlib, "-I", web_files, "-I", ROOT / "backend",
                            "-o", artifact, ROOT / "tests/movie_comfy_transport.matrix"], check=True, timeout=30)

            def invoke(url, *, mode="run", limit=536870912, rejected=False):
                result = subprocess.run([interpreter, "--no-ai", artifact, "--", url, mode, str(limit)],
                                        env=env, text=True, capture_output=True, timeout=14)
                assert result.returncode == (2 if rejected else 0), (mode, result.stdout, result.stderr)
                return result.stdout if rejected else result.stdout.splitlines()

            check_cases(invoke, webm, mp4)
    print("Text and binary NIL streamed loopback ComfyUI MP4/WebM in bounded fragments and verified status, failures and local cancellation.")


if __name__ == "__main__":
    main()
