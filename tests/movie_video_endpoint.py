#!/usr/bin/env python3
"""Exercise the generic Movie video actor with private HTTP and TLS endpoints."""

from contextlib import contextmanager
from hashlib import sha256
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
import json
import os
from pathlib import Path
import ssl
import subprocess
import tempfile
from threading import Event, Thread
from urllib.parse import quote

from elf_package import private_env
from movie_media import make_video


ROOT = Path(__file__).resolve().parents[1]
SECRET = "synthetic-tls-fixture-credential"
PROMPT = 'A blue "fixture" with λ and %seed%'
REMOTE_ID = "render + λ?#&"
JOB_PATH = "/v1/videos/" + quote(REMOTE_ID, safe="")
CONTENT_PATH = JOB_PATH + "/content"


@contextmanager
def endpoint(scenario, video, content_type, tls=None):
    requests = []
    submissions = []
    polling = 0
    release = Event()
    secure = tls is not None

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

        def capture(self, method):
            expected = ["Bearer " + SECRET] if secure else None
            assert self.headers.get_all("Authorization") == expected
            assert self.headers.get("X-API-Key") is None
            requests.append((method, self.path))

        def do_POST(self):
            self.capture("POST")
            assert self.path == "/v1/videos" and self.headers["Content-Type"] == "application/json"
            submissions.append(json.loads(self.rfile.read(int(self.headers["Content-Length"]))))
            if scenario == "bad-id":
                self.document({"id": "../unsafe", "status": "completed"})
            elif scenario == "json-limit":
                self.reply(size=1048577)
            elif scenario == "invalid-json":
                self.reply(b"not JSON")
            elif scenario == "unauthorized":
                self.document({"error": SECRET}, status=401)
            elif scenario == "instant":
                self.document({"id": REMOTE_ID, "status": "completed"})
            else:
                self.document({"id": REMOTE_ID, "status": "queued", "progress": -8})

        def do_GET(self):
            nonlocal polling
            self.capture("GET")
            if self.path == JOB_PATH:
                polling += 1
                if scenario == "changed-id":
                    self.document({"id": "different", "status": "completed"})
                elif scenario == "failed":
                    self.document({"id": REMOTE_ID, "status": "failed", "error": {"message": SECRET}})
                elif scenario == "remote-cancelled":
                    self.document({"id": REMOTE_ID, "status": "cancelled"})
                elif scenario == "poll" and polling == 1:
                    self.document({"status": "server-specific-processing", "progress": 44.5})
                else:
                    self.document({"id": REMOTE_ID, "status": "completed", "progress": 900})
                return

            assert self.path == CONTENT_PATH, self.path
            if scenario == "redirect":
                self.reply(status=302, location="/do-not-follow")
                return
            if scenario == "length-limit":
                self.reply(mime=content_type, size=len(video))
                return
            if scenario == "not-video":
                self.reply(b"<html>unsafe content to publish</html>", mime="text/html")
                return
            if scenario == "partial":
                self.reply(video[:17], mime=content_type, status=206)
                return
            if scenario == "empty":
                self.reply(mime=content_type)
                return
            if scenario == "truncated":
                self.reply(video[:17], mime=content_type, size=len(video))
                return
            if scenario in ("chunked", "cancel-download"):
                self.send_response(200)
                self.send_header("Content-Type", f"{content_type}; fixture=1")
                self.send_header("Transfer-Encoding", "chunked")
                self.end_headers()
                self.wfile.write(b"11\r\n" + video[:17] + b"\r\n")
                self.wfile.flush()
                if scenario == "cancel-download":
                    # Keep the response incomplete until the fixture exits. The
                    # caller can restart the app before leaving this context.
                    release.wait()
                    self.close_connection = True
                    return
                tail = video[17:]
                self.wfile.write(f"{len(tail):x}\r\n".encode() + tail + b"\r\n0\r\n\r\n")
                return
            self.reply(video, mime=content_type)

        def do_DELETE(self):
            requests.append(("DELETE", self.path))
            self.reply(status=500)

    with ThreadingHTTPServer(("127.0.0.1", 0), Handler) as server:
        if secure:
            certificate, private_key = tls
            context = ssl.SSLContext(ssl.PROTOCOL_TLS_SERVER)
            context.load_cert_chain(certificate, private_key)
            server.socket = context.wrap_socket(server.socket, server_side=True)
        worker = Thread(target=server.serve_forever, daemon=True)
        worker.start()
        try:
            scheme = "https" if secure else "http"
            yield f"{scheme}://127.0.0.1:{server.server_port}/v1", requests, submissions
        finally:
            release.set()
            server.shutdown()
            worker.join(5)


def check(invoke, media, tls):
    webm, mp4, mov = media
    certificate, _ = tls
    assert "validated HTTPS" in invoke("http://127.0.0.1:8188", mode="forged-http-key", rejected=True)
    assert "validated HTTPS" in invoke("http://127.0.0.1:8188", mode="changed-origin", rejected=True)
    assert "512 MiB" in invoke("http://127.0.0.1:8188", limit=536870913, rejected=True)
    for scenario, terminal, hint in [
        ("instant", "done", ""), ("poll", "done", ""), ("chunked", "done", ""), ("cancel-wait", "cancelled", ""),
        ("cancel-download", "cancelled", ""), ("failed", "failed", "render failed"), ("remote-cancelled", "failed", "render cancelled"),
        ("bad-id", "failed", "invalid render ID"), ("changed-id", "failed", "different render ID"),
        ("invalid-json", "failed", "invalid status JSON"), ("json-limit", "failed", "1 MiB"), ("unauthorized", "failed", "HTTP 401"),
        ("redirect", "failed", "HTTP 302"), ("length-limit", "failed", "size limit"), ("not-video", "failed", "non-video"),
        ("partial", "failed", "HTTP 206"), ("empty", "failed", "empty file"), ("truncated", "failed", "complete video"),
    ]:
        secure = scenario in ("poll", "redirect", "unauthorized", "failed")
        video, mime = (mp4, "application/octet-stream") if scenario == "instant" else (webm, "video/webm")
        if scenario == "chunked":
            video, mime = mov, "video/quicktime"
        model = "" if scenario == "instant" else "synthetic video model"
        with endpoint(scenario, video, mime, tls=tls if secure else None) as (url, requests, submissions):
            result = invoke(url, mode=scenario, ca=certificate if secure else "", secret=SECRET if secure else "",
                            limit=len(video) - 1 if scenario == "length-limit" else 536870912, model=model)
        state, problem, saved_mime, received, declared, progress, fragments, digest = result
        assert state == terminal and hint in problem, (scenario, result, requests)
        assert SECRET not in problem
        expected = {"prompt": PROMPT, "seconds": "3", "size": "1280x704"}
        assert submissions == [expected | ({"model": model} if model else {})]
        assert all(method != "DELETE" and path != "/do-not-follow" for method, path in requests)
        if scenario in ("instant", "poll", "chunked", "cancel-download", "redirect", "length-limit", "not-video", "partial", "empty", "truncated"):
            assert requests[-1] == ("GET", CONTENT_PATH), requests
        else:
            assert all(path != CONTENT_PATH for _, path in requests)
        if state == "done":
            assert int(received) == len(video) and digest == sha256(video).hexdigest() and int(fragments) >= 1
            assert int(declared) == (0 if scenario == "chunked" else len(video))
            assert saved_mime == ("video/mp4" if mime == "application/octet-stream" else mime)
        if scenario == "instant":
            assert requests == [("POST", "/v1/videos"), ("GET", CONTENT_PATH)]
        if scenario == "poll":
            assert requests.count(("GET", JOB_PATH)) == 2 and json.loads(progress) == [-1, 0, 44.5, 100]
        if scenario == "cancel-wait":
            assert requests == [("POST", "/v1/videos")]
        if scenario == "cancel-download":
            assert received == "17" and digest == sha256(video[:17]).hexdigest()

    with endpoint("instant", webm, "video/webm", tls=tls) as (url, requests, _):
        result = invoke(url.replace("127.0.0.1", "localhost"), ca=certificate, secret=SECRET)
        assert result[0] == "failed" and SECRET not in result[1] and not requests


def make_video_variant(root, env, extension, muxer):
    path = root / ("fixture." + extension)
    subprocess.run(["gst-launch-1.0", "-q", "videotestsrc", "num-buffers=12", "!", "video/x-raw,width=240,height=144",
                    "!", "x264enc", "!", muxer, "!", "filesink", f"location={path}"], env=env, check=True, timeout=12)
    return path.read_bytes()


def make_certificate(root, env):
    certificate, private_key = root / "ca.pem", root / "private-key.pem"
    subprocess.run(["openssl", "req", "-x509", "-newkey", "rsa:2048", "-nodes", "-days", "1", "-subj", "/CN=127.0.0.1",
                    "-addext", "subjectAltName=IP:127.0.0.1", "-keyout", private_key, "-out", certificate],
                   env=env, check=True, timeout=15, capture_output=True)
    return certificate, private_key


def main():
    sdk = Path(os.environ.get("NIL_SDK", ROOT / "build/nil-sdk"))
    stdlib = Path(os.environ.get("NIL_STD", ROOT / "build/deps/nil/nilstd/src"))
    web = Path(os.environ.get("NIL_WEB_ROOT", ROOT / "build/deps/nil-web")) / "src"
    compiler = Path(os.environ.get("NIL_COMPILER", sdk / "bin/nilcompiler"))
    interpreter = Path(os.environ.get("NIL_INTERPRETER", sdk / "bin/nilinterpreter"))
    with tempfile.TemporaryDirectory(prefix="antimatter-video-endpoint-") as scratch:
        root = Path(scratch)
        env = private_env(root / "runtime")
        media = (make_video(root, env), make_video_variant(root, env, "mp4", "mp4mux"), make_video_variant(root, env, "mov", "qtmux"))
        certificate, private_key = make_certificate(root, env)
        for name, options in (("text", []), ("binary", ["--emit-binary-nil"])):
            artifact = root / f"{name}.nil"
            subprocess.run([compiler, "--quiet", "--no-bundle", *options, "-I", stdlib, "-I", web, "-I", ROOT / "backend",
                            "-o", artifact, ROOT / "tests/movie_video_endpoint.matrix"], check=True, timeout=30)

            def invoke(url, *, mode="run", limit=536870912, ca="", secret="", model="fixture", rejected=False):
                result = subprocess.run([interpreter, "--no-ai", artifact, "--", url, mode, str(limit), ca, secret, model],
                                        env=env, text=True, capture_output=True, timeout=18)
                assert result.returncode == (2 if rejected else 0), (mode, result.stdout, result.stderr)
                return result.stdout if rejected else result.stdout.splitlines()

            check(invoke, media, (certificate, private_key))
    print("Text and binary NIL verified the generic video endpoint over private HTTP/TLS, media streaming, auth isolation, and local cancellation.")


if __name__ == "__main__":
    main()
