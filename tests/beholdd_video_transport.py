#!/usr/bin/env python3
"""Exercise the Matrix Wan adapter with private, byte-exact synthetic video responses."""

import hashlib
import json
import os
from contextlib import suppress
from http.server import BaseHTTPRequestHandler
from pathlib import Path
import subprocess
import tempfile
import time

from image_generation import http_server


ROOT = Path(__file__).resolve().parents[1]
VIDEO_LIMIT = 32 * 1024 * 1024
MP4 = b"\0\0\0\x10ftypmp42\0\0\0\0" + bytes(range(256)) * ((VIDEO_LIMIT - 16) // 256) + bytes(range(240))
WEBM = b"\x1a\x45\xdf\xa3\x87\x42\x82\x84webm\xff\0\x80\x90"
OUTPUT = {"width": 1280, "height": 704, "frames": 97, "fps": 24.0, "seconds": 4.042,
          "seed": 4_000_000_000, "audio": True, "path": "/private/unknown-output"}
REQUEST = {"model": "fixture/wan", "prompt": "Synthetic transport fixture", "seconds": "4", "size": "1280x704",
           "fps": 24, "steps": 12, "guidance": 0, "seed": 4_000_000_000, "negative_prompt": "titles"}
CAPABILITY = {"id": "fixture/wan", "available": True}
LOOKUP = ("GET", "/v1/videos/models")
POST = ("POST", "/v1/videos")
POLL = ("GET", "/v1/videos/owned-job")
CONTENT = ("GET", "/v1/videos/owned-job/content")
DELETE = ("DELETE", "/v1/videos/owned-job")


def fixture(scenario, seen):
    class Handler(BaseHTTPRequestHandler):
        protocol_version = "HTTP/1.1"

        def log_message(self, *_):
            pass

        def respond(self, status, data, media="application/json", size=None):
            raw = json.dumps(data).encode() if isinstance(data, dict) else data
            with suppress(OSError):
                self.send_response(status)
                self.send_header("Content-Type", media)
                self.send_header("Content-Length", str(size if size is not None else len(raw)))
                self.send_header("Connection", "close")
                self.end_headers()
                if scenario == "cancel-content" and self.path == CONTENT[1]:
                    time.sleep(0.15)
                self.wfile.write(raw)
            self.close_connection = True

        def do_GET(self):
            seen.append(("GET", self.path))
            assert self.headers.get("Authorization") is None
            if self.path == LOOKUP[1]:
                entry = {"id": CAPABILITY["id"], "reason": "Private runtime details", "unexpected": [1]}
                if scenario == "unavailable":
                    entry["available"] = False
                self.respond(200, {"data": [entry]})
            elif self.path == POLL[1]:
                if scenario == "changed-id":
                    self.respond(200, {"id": "foreign-job", "status": "completed", "output": OUTPUT})
                elif scenario == "cancel-poll" or seen.count(POLL) == 1:
                    phase = "generating" if scenario == "cancel-poll" else "unrecognized runtime detail"
                    self.respond(200, {"status": "in_progress", "phase": phase, "progress": 27.5})
                else:
                    self.respond(200, {"status": "completed", "output": OUTPUT})
            elif self.path == CONTENT[1]:
                assert "video/mp4" in self.headers["Accept"] and "video/webm" in self.headers["Accept"]
                if scenario == "empty":
                    self.respond(200, b"", "video/mp4")
                elif scenario == "oversized":
                    self.respond(200, b"", "video/mp4", size=VIDEO_LIMIT + 1)
                elif scenario == "wrong-mime":
                    self.respond(200, b"fake private body", "text/html")
                elif scenario == "redirect":
                    self.send_response(307)
                    self.send_header("Location", "/foreign-video")
                    self.send_header("Content-Length", "0")
                    self.end_headers()
                elif scenario == "mp4":
                    self.respond(200, MP4, "application/octet-stream")
                else:
                    self.respond(200, WEBM, "ViDeO/WeBm; profile=fixture")
            else:
                raise AssertionError(f"Unexpected video GET {self.path}")

        def do_POST(self):
            seen.append(("POST", self.path))
            assert self.path == POST[1] and self.headers.get("Authorization") is None
            assert json.loads(self.rfile.read(int(self.headers["Content-Length"]))) == REQUEST
            if scenario == "cancel-submission":
                time.sleep(0.15)
            if scenario == "invalid-id":
                self.respond(202, {"id": "../foreign-job", "status": "queued"})
            elif scenario == "invalid-output":
                self.respond(202, {"id": "owned-job", "status": "completed", "output": OUTPUT | {"fps": 24.5}})
            elif scenario == "remote-failed":
                self.respond(202, {"id": "owned-job", "status": "failed", "error": {"message": "fake private body"}})
            elif scenario in {"mp4", "oversized", "wrong-mime", "empty", "cancel-content", "redirect"}:
                self.respond(202, {"id": "owned-job", "status": "completed", "output": OUTPUT})
            else:
                self.respond(202, {"id": "owned-job", "status": "queued"})

        def do_DELETE(self):
            seen.append(("DELETE", self.path))
            assert self.path == DELETE[1] and self.headers.get("Authorization") is None
            self.respond(200, {"status": "cancelled"})

    return Handler


def exercise(interpreter, program, scenario, methods, expected_failure=None, media=None, data=None):
    seen = []
    with http_server(fixture(scenario, seen)) as port:
        lines = subprocess.check_output([interpreter, "--no-ai", program, "--", str(port), scenario, json.dumps(REQUEST)],
                                        text=True, timeout=24).splitlines()
    assert seen == methods, (scenario, seen, lines)
    if scenario in {"reject-host", "reject-key"}:
        assert lines == ["Choose an unauthenticated local Beholdd connection."], lines
        return
    if scenario != "unavailable":
        assert json.loads(lines.pop(0)) == CAPABILITY, lines
    if scenario == "webm":
        assert "in_progress 27.5" in lines
        lines = [line for line in lines if line != "in_progress 27.5"]
    if scenario in {"cancel-poll", "cancel-submission", "cancel-content"}:
        assert lines[-2:] == ["cancelled", ""], lines
    elif expected_failure:
        assert lines[0] == "failed" and expected_failure in lines[1], lines
        assert "fake private body" not in lines[1] and "Private runtime details" not in lines[1]
    else:
        assert lines[:4] == ["received", media, str(len(data)), hashlib.sha256(data).hexdigest()], lines
        assert [int(value) for value in lines[4:8]] == [1280, 704, 97, 24], lines
        assert float(lines[8]) == 4.042 and lines[9] == "true" and int(lines[10]) == 4_000_000_000, lines


def verify():
    sdk = Path(os.environ.get("NIL_SDK", ROOT / "build/nil-sdk"))
    compiler = Path(os.environ.get("NIL_COMPILER", sdk / "bin/nilcompiler"))
    interpreter = Path(os.environ.get("NIL_INTERPRETER", sdk / "bin/nilinterpreter"))
    stdlib = Path(os.environ.get("NIL_STD", ROOT / "build/deps/nil/nilstd/src"))
    web = Path(os.environ.get("NIL_WEB_ROOT", ROOT / "build/deps/nil-web")) / "src"
    assert len(MP4) == VIDEO_LIMIT

    with tempfile.TemporaryDirectory(prefix="wan-transport-fixture-") as directory:
        program = Path(directory) / "wan-transport.nil"
        for flags in ([], ["--emit-binary-nil"]):
            subprocess.run([compiler, "--quiet", "--no-bundle", *flags,
                            "-I", stdlib, "-I", web, "-I", ROOT / "backend",
                            "--output", program, ROOT / "tests/beholdd_video_transport.matrix"], check=True, timeout=45)
            exercise(interpreter, program, "reject-host", [])
            exercise(interpreter, program, "reject-key", [])
            exercise(interpreter, program, "unavailable", [LOOKUP], expected_failure="does not advertise")
            exercise(interpreter, program, "webm", [LOOKUP, POST, POLL, POLL, CONTENT], media="video/webm", data=WEBM)
            exercise(interpreter, program, "mp4", [LOOKUP, POST, CONTENT], media="video/mp4", data=MP4)
            exercise(interpreter, program, "invalid-output", [LOOKUP, POST], expected_failure="invalid video output metadata")
            exercise(interpreter, program, "remote-failed", [LOOKUP, POST], expected_failure="generation failed")
            exercise(interpreter, program, "wrong-mime", [LOOKUP, POST, CONTENT], expected_failure="non-video response")
            exercise(interpreter, program, "redirect", [LOOKUP, POST, CONTENT], expected_failure="HTTP 307")
            exercise(interpreter, program, "empty", [LOOKUP, POST, CONTENT], expected_failure="empty video")
            exercise(interpreter, program, "oversized", [LOOKUP, POST, CONTENT], expected_failure="size limit")
            exercise(interpreter, program, "invalid-id", [LOOKUP, POST], expected_failure="invalid video job ID")
            exercise(interpreter, program, "changed-id", [LOOKUP, POST, POLL, DELETE], expected_failure="different video job ID")
            exercise(interpreter, program, "cancel-poll", [LOOKUP, POST, POLL, DELETE])
            exercise(interpreter, program, "cancel-submission", [LOOKUP, POST, DELETE])
            exercise(interpreter, program, "cancel-content", [LOOKUP, POST, CONTENT])

    print("Wan transport verified private admission, MP4/WebM bytes, bounded metadata, and owned cancellation in textual and binary NIL.")


if __name__ == "__main__":
    verify()
