#!/usr/bin/env python3
"""Verify Wan transfers and private publication against a synthetic local runtime."""

from argparse import ArgumentParser
from contextlib import contextmanager, suppress
from hashlib import file_digest, sha256
from http.client import HTTPException
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
import json
from pathlib import Path
import secrets
import stat
import struct
from tempfile import TemporaryDirectory
from threading import Event, Thread
import time

from elf_package import bridge, launch, private_env, request, require_port_closed, unused_port
from movie_media import private_dir, put_private
from movie_one_off_publication import make_clips
from movie_wan_generation import GENERATOR, MODEL, OWNER, SOURCE


LIMIT = 512 * 1024 * 1024
ZEROES = bytes(256 * 1024)


@contextmanager
def fixture_engine(mp4, large_size, fixed_length):
    submitted = {}
    streams = {name: Event() for name in ("cancel", "deleted", "shutdown")}
    releases = {name: Event() for name in streams}
    cancelled = []
    large_header = mp4 + struct.pack(">I4s", large_size - len(mp4), b"free")
    output = {"width": 240, "height": 144, "frames": 72, "fps": 24, "seconds": 3, "audio": False, "seed": 29}

    class Wan(BaseHTTPRequestHandler):
        protocol_version = "HTTP/1.1"

        def log_message(self, *_ignored):
            pass

        def prepare(self, mime, count):
            self.send_response(200)
            self.send_header("Content-Type", mime)
            if count is None:
                self.send_header("Transfer-Encoding", "chunked")
            else:
                self.send_header("Content-Length", str(count))
            self.send_header("Connection", "close")
            self.end_headers()
            self.close_connection = True

        def json(self, response):
            payload = json.dumps(response).encode()
            self.prepare("application/json", len(payload))
            self.wfile.write(payload)

        def write_chunks(self, data):
            for offset in range(0, len(data), 4096):
                part = data[offset:offset + 4096]
                self.wfile.write(f"{len(part):x}\r\n".encode() + part + b"\r\n")

        def do_POST(self):
            assert self.path == "/v1/videos" and self.headers.get("Authorization") is None
            payload = json.loads(self.rfile.read(int(self.headers["Content-Length"])))
            identity = f"fixture-{len(submitted)}"
            submitted[identity] = payload["prompt"]
            self.json({"id": identity, "status": "completed", "output": output})

        def do_GET(self):
            assert self.headers.get("Authorization") is None
            if self.path == "/v1/videos/models":
                self.json({"data": [{"id": MODEL, "available": True}]})
                return
            assert self.path.startswith("/v1/videos/") and self.path.endswith("/content"), self.path
            case = submitted[self.path.split("/")[3]]
            with suppress(BrokenPipeError, ConnectionResetError):
                if case == "large":
                    self.prepare("video/mp4", large_size if fixed_length else None)
                    write = self.wfile.write if fixed_length else self.write_chunks
                    write(large_header)
                    for offset in range(len(large_header), large_size, len(ZEROES)):
                        write(ZEROES[:min(len(ZEROES), large_size - offset)])
                    if not fixed_length:
                        self.wfile.write(b"0\r\n\r\n")
                elif case == "too-large":
                    self.prepare("video/mp4", LIMIT + 1)
                elif case == "truncated":
                    self.prepare("video/mp4", len(mp4) + 100)
                    self.wfile.write(mp4)
                elif case == "bad-clip":
                    self.prepare("video/mp4", len(ZEROES))
                    self.wfile.write(ZEROES)
                elif case == "chunked":
                    self.prepare("video/mp4", None)
                    self.write_chunks(mp4)
                    self.wfile.write(b"0\r\n\r\n")
                else:
                    self.prepare("video/mp4", len(mp4) + len(ZEROES))
                    self.wfile.write(mp4)
                    streams[case].set()
                    if releases[case].wait(15):
                        self.wfile.write(ZEROES)

        def do_DELETE(self):
            cancelled.append(self.path)
            self.json({"status": "cancelled"})

    with ThreadingHTTPServer(("127.0.0.1", 0), Wan) as server:
        thread = Thread(target=server.serve_forever, daemon=True)
        thread.start()
        try:
            yield server.server_port, streams, releases, cancelled, large_header
        finally:
            for release in releases.values():
                release.set()
            server.shutdown()
            thread.join(timeout=5)


@contextmanager
def application(bundle, root, profile, *, extra_env=None):
    exchange = private_dir(root / "exchange")
    session = private_dir(root / "session")
    put_private(exchange / "window-authority", OWNER.encode())
    port = unused_port()
    token = secrets.token_hex(16)
    program = bundle / "share/antimatter"
    env = private_env(root / "runtime") | {
        "ANTIMATTER_STATE_DIR": str(profile), "ANTIMATTER_FOLDER_EXCHANGE": str(exchange),
        "ANTIMATTER_SESSION_DIR": str(session), "ANTIMATTER_PORT": str(port),
        "ANTIMATTER_READY_TOKEN": token, "ANTIMATTER_RENDERER_DIR": str(program / "renderer"),
    } | (extra_env or {})
    with launch([bundle / "bin/nilinterpreter", "--no-ai", program / "server.nil"], root, env) as (process, _):
        deadline = time.monotonic() + 60
        while time.monotonic() < deadline:
            assert process.poll() is None
            with suppress(OSError, HTTPException):
                if request(port, "GET", "/healthz", timeout=0.25) == (200, token.encode()):
                    break
            time.sleep(0.05)
        else:
            raise AssertionError("The packaged Movie server did not start.")
        try:
            yield port, process
        finally:
            (session / "server-stop").touch()
            assert process.wait(timeout=6) == 0
            require_port_closed(port)


def settled(port, job_id, expected, timeout=15):
    deadline = time.monotonic() + timeout
    while time.monotonic() < deadline:
        queue = bridge(port, "generators:jobs", OWNER)
        row = next(job for job in queue["jobs"] if job["id"] == job_id)
        if row["state"] not in {"queued", "running"}:
            assert row["state"] == expected, row
            return row
        time.sleep(0.08)
    raise AssertionError(row)


def clip_descriptors(pid, root):
    matches = []
    for link in Path(f"/proc/{pid}/fd").iterdir():
        with suppress(FileNotFoundError):
            item = link.readlink().as_posix()
            if item.startswith(root.as_posix() + "/") and item.endswith(" (deleted)"):
                matches.append(item)
    return matches


def wait_for_stage(pid, root):
    deadline = time.monotonic() + 5
    while time.monotonic() < deadline:
        if clip_descriptors(pid, root):
            return
        time.sleep(0.02)
    raise AssertionError("The runtime did not open an unnamed Movie stage.")


def memory_peak_kib(pid):
    status = Path(f"/proc/{pid}/status").read_text().splitlines()
    return next(int(line.split()[1]) for line in status if line.startswith("VmHWM:"))


def verify(bundle, root, large_size, fixed_length):
    _, mp4_path = make_clips(root, private_env(root / "fixture-runtime"))
    mp4 = mp4_path.read_bytes()
    profile = private_dir(root / "profile")
    universe = profile / "universes"
    movie = universe / "movie"
    library = movie / "one-offs"
    with fixture_engine(mp4, large_size, fixed_length) as (upstream, streams, releases, cancelled, header):
        with application(bundle, root, profile) as (port, process):
            bridge(port, "providers:add", {"id": SOURCE, "name": "Private Wan fixture", "kind": "beholdd", "protocol": "openai-chat",
                                         "baseUrl": f"http://127.0.0.1:{upstream}/v1", "apiKey": "", "models": []})
            bridge(port, "universes:bindGenerator", OWNER, GENERATOR, {"enabled": True, "sourceId": SOURCE})

            def queue(case, **destination):
                return bridge(port, "generators:queue", OWNER, {
                    "generatorId": GENERATOR, "prompt": case, "width": 1280, "height": 704, "seconds": 3, **destination,
                })["jobs"][0]["id"]

            for case in ("too-large", "truncated", "bad-clip"):
                settled(port, queue(case), "failed")
                assert not library.exists(), case
                assert not clip_descriptors(process.pid, movie), case

            cancelled_id = queue("cancel")
            assert streams["cancel"].wait(5)
            wait_for_stage(process.pid, movie)
            assert not library.exists()
            bridge(port, "generators:cancel", OWNER, cancelled_id)
            settled(port, cancelled_id, "cancelled")
            releases["cancel"].set()
            assert not clip_descriptors(process.pid, movie) and not library.exists()

            film = bridge(port, "movie:create", OWNER, "Delete during streaming")
            bridge(port, "movie:edit", OWNER, film["id"], [{"op": "add-shot", "shot": {"id": "clip", "slug": "Clip"}}])
            deleted = queue("deleted", productionId=film["id"], shotId="clip")
            assert streams["deleted"].wait(5)
            wait_for_stage(process.pid, movie)
            assert not (movie / "assets").exists()
            assert bridge(port, "movie:remove", OWNER, film["id"]) == []
            releases["deleted"].set()
            settled(port, deleted, "cancelled")
            assert not (movie / "assets").exists()

            chunked = settled(port, queue("chunked"), "done")
            small_file = library / chunked["outputPath"]
            assert small_file.read_bytes() == mp4
            prior_peak = memory_peak_kib(process.pid)
            large = settled(port, queue("large"), "done", timeout=160)
            large_file = library / large["outputPath"]
            expected = sha256(header)
            for offset in range(len(header), large_size, len(ZEROES)):
                expected.update(ZEROES[:min(len(ZEROES), large_size - offset)])
            with large_file.open("rb") as clip:
                assert file_digest(clip, "sha256").hexdigest() == expected.hexdigest()
            assert large_file.stat().st_size == large_size and stat.S_IMODE(large_file.stat().st_mode) == 0o600
            peak = memory_peak_kib(process.pid)
            assert large_size != LIMIT or peak - prior_peak < 128 * 1024, (prior_peak, peak)
            framing = "fixed-length" if fixed_length else "chunked"
            print(f"Published {large_size} byte-exact {framing} bytes with a {peak} KiB interpreter peak RSS ({prior_peak} KiB before transfer).")

            shutdown = queue("shutdown")
            assert streams["shutdown"].wait(5)
            wait_for_stage(process.pid, movie)
        releases["shutdown"].set()
        assert not cancelled
        assert {path.name for path in library.iterdir()} == {small_file.name, large_file.name}
        state = json.loads((universe / "queue.json").read_bytes())
        assert next(job for job in state["jobs"] if job["id"] == shutdown)["state"] == "cancelled"


if __name__ == "__main__":
    parser = ArgumentParser(description=__doc__)
    parser.add_argument("--package", type=Path, required=True)
    parser.add_argument("--full-size", action="store_true")
    parser.add_argument("--fixed-length", action="store_true")
    options = parser.parse_args()
    with TemporaryDirectory(prefix="antimatter-wan-stream-") as scratch:
        verify(options.package.resolve(strict=True), Path(scratch), LIMIT if options.full_size else 48 * 1024 * 1024, options.fixed_length)
