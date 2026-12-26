#!/usr/bin/env python3
"""Verify the pinned HAG download policy with private TLS and synthetic bytes."""

from argparse import ArgumentParser
from contextlib import suppress
from hashlib import sha256
from http.server import BaseHTTPRequestHandler
from pathlib import Path
import subprocess
from tempfile import TemporaryDirectory
from threading import Event

from elf_package import private_env
from hosted_chat import tls_server
from movie_media import private_dir, put_private


ROOT = Path(__file__).resolve().parents[1]
LEAF = "Qwen3-0.6B-Q8_0.gguf"
RESOLVE = "/unsloth/Qwen3-0.6B-GGUF/resolve/50968a4468ef4233ed78cd7c3de230dd1d61a56b/" + LEAF
PAYLOAD = (b"Synthetic exact-byte checkpoint transfer 0123456789\n" * 4200)[:163840]
PREFIX = 8192


def verify(args, directory, binary):
    directory.mkdir()
    artifact = directory / "hag-download.nil"
    options = ["--emit-binary-nil"] if binary else []
    subprocess.run([args.compiler, "--quiet", "--no-bundle", *options, "-I", args.stdlib, "-I", ROOT / "backend",
                    "-I", args.web / "src", "-o", artifact, ROOT / "tests/hag_checkpoint_download.matrix"], check=True, timeout=35)
    cases = {}
    requests = []
    released = Event()

    class Peer(BaseHTTPRequestHandler):
        protocol_version = "HTTP/1.1"

        def log_message(self, *_):
            pass

        def do_GET(self):
            assert self.path in (RESOLVE, "/private-transfer")
            assert self.headers.get("Authorization") is None
            header = self.headers.get("Range")
            requests.append((self.path, header))
            start = int(header[6:-1]) if header else 0
            mode = cases["mode"]
            with suppress(BrokenPipeError, ConnectionResetError):
                if mode == "loopback-redirect" and self.path == RESOLVE:
                    self.send_response(302)
                    self.send_header("Location", "/private-transfer")
                    self.send_header("Content-Length", "0")
                    self.end_headers()
                    return
                announced = len(PAYLOAD) - start
                self.send_response(206 if header else 200)
                self.send_header("Content-Type", "application/octet-stream")
                self.send_header("Content-Length", str(announced + (1 if mode == "wrong-size" else 0)))
                if header:
                    self.send_header("Content-Range", f"bytes {start}-{len(PAYLOAD) - 1}/{len(PAYLOAD)}")
                self.end_headers()
                if mode in ("cancel", "expire"):
                    self.wfile.write(PAYLOAD[start:start + PREFIX])
                    self.wfile.flush()
                    released.wait(5)
                    return
                body = (b"X" + PAYLOAD[1:]) if mode == "wrong-sha" else PAYLOAD
                self.wfile.write(body[start:])

    with tls_server(directory, Peer) as (port, names):
        env = private_env(directory / "environment")
        for mode in ("good", "loopback-redirect", "cached", "cached-bad", "installed", "installed-bad", "resume", "wrong-sha", "wrong-size", "symlink", "cancel", "expire"):
            cases["mode"] = mode
            requests.clear()
            released.clear()
            profile = private_dir(directory / mode)
            final = profile / "hag/models" / LEAF
            incomplete = final.with_name(LEAF + ".incomplete")
            if mode in ("cached", "cached-bad", "resume", "symlink"):
                private_dir(profile / "hag")
                private_dir(profile / "hag/models")
            previous = private_dir(directory / f"{mode}-home")
            if mode in ("installed", "installed-bad"):
                legacy = previous / ".beholdd/models/qwen3-0.6b-hag" / LEAF
                for parent in list(legacy.parents)[2::-1]:
                    private_dir(parent)
                put_private(legacy, PAYLOAD if mode == "installed" else b"X" + PAYLOAD[1:])
            if mode == "cached":
                put_private(final, PAYLOAD)
            elif mode == "cached-bad":
                put_private(final, b"X" + PAYLOAD[1:])
            elif mode == "resume":
                put_private(incomplete, PAYLOAD[:PREFIX])
            elif mode == "symlink":
                unrelated = profile / "unrelated"
                put_private(unrelated, b"Keep this")
                final.symlink_to(unrelated)
            with subprocess.Popen([args.interpreter, "--no-ai", "--memory-mode=safe", artifact], text=True,
                                  stdout=subprocess.PIPE, stderr=subprocess.PIPE,
                                  env=env | {"FIXTURE_PORT": str(port), "FIXTURE_CA": str(directory / "root.pem"),
                                             "FIXTURE_PROFILE": str(profile), "FIXTURE_MODE": mode, "FIXTURE_HOME": str(previous),
                                             "FIXTURE_SIZE": str(len(PAYLOAD)), "FIXTURE_SHA256": sha256(PAYLOAD).hexdigest()}) as run:
                try:
                    output, error = run.communicate(timeout=12)
                    assert run.returncode == 0, (mode, output, error)
                finally:
                    released.set()
            if mode in ("good", "loopback-redirect", "cached", "installed", "installed-bad", "resume"):
                assert output.strip() == str(final) and final.read_bytes() == PAYLOAD and final.stat().st_mode & 0o777 == 0o600
                assert not incomplete.exists()
            elif mode == "cached-bad":
                assert final.read_bytes() == b"X" + PAYLOAD[1:] and "checksum" in output.lower()
            elif mode == "symlink":
                assert final.is_symlink() and final.read_bytes() == b"Keep this" and not incomplete.exists()
            else:
                assert not final.exists(), mode
                keywords = {"wrong-sha": "checksum", "wrong-size": "interrupted", "cancel": "cancelled", "expire": "timed out"}
                assert keywords[mode] in output.lower(), (mode, output)
                if mode in ("wrong-sha", "cancel", "expire"):
                    assert not incomplete.exists(), (mode, incomplete)
            expected = [] if mode in ("cached", "cached-bad", "installed", "symlink") else [(RESOLVE, f"bytes={PREFIX}-" if mode == "resume" else None)]
            if mode == "loopback-redirect":
                expected.append(("/private-transfer", None))
            assert requests == expected, (mode, requests)
        assert set(names) == {"localhost"}


if __name__ == "__main__":
    parser = ArgumentParser(description=__doc__)
    for name in ("compiler", "interpreter", "stdlib", "web"):
        parser.add_argument("--" + name, type=lambda value: Path(value).resolve(strict=True), required=True)
    args = parser.parse_args()
    with TemporaryDirectory(prefix="am-hag-checkpoint-download-") as room:
        for binary in (False, True):
            verify(args, Path(room) / ("binary" if binary else "text"), binary)
    print("Verified the pinned private HAG checkpoint transfer, restart reuse, integrity and cancellation in both NIL formats.")
