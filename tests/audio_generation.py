#!/usr/bin/env python3
"""Qualify the standalone Audio generation bridge with a private Beholdd fixture."""

from argparse import ArgumentParser
from contextlib import ExitStack, contextmanager
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
import io
import json
from pathlib import Path
import secrets
import tempfile
from threading import Event, Thread
import time
import wave

from desktop_audio_workbench import session, source_bytes
from elf_package import bridge, launch, private_env, request, require_port_closed, unused_port
from movie_media import private_dir, put_private
from movie_workbench import OWNER


MODEL = "synthetic-wave"
SOURCE = "fixture-audio"
DOCUMENT = "generated-audio-fixture"


def wav(rate, channels, frames):
    buffer = io.BytesIO()
    with wave.open(buffer, "wb") as audio:
        audio.setparams((channels, 2, rate, 0, "NONE", "not compressed"))
        audio.writeframes(b"\x09\x00" * channels * frames)
    return buffer.getvalue()


@contextmanager
def fixture():
    outcomes = {"speech": wav(24000, 1, 2400), "music": wav(48000, 2, 384000), "effects": wav(48000, 1, 4800)}
    accepted = Event()
    release_submission = Event()
    posted = {}
    calls = []
    deleted = []
    capability = {
        "id": MODEL, "kinds": list(outcomes), "voices": ["fixture-voice"],
        "supported_fields": ["voice", "seconds", "steps", "seed", "bpm", "lyrics"],
    }

    class Engine(BaseHTTPRequestHandler):
        def reply(self, status, body, mime):
            self.send_response(status)
            self.send_header("Content-Type", mime)
            self.send_header("Content-Length", str(len(body)))
            self.end_headers()
            try:
                self.wfile.write(body)
            except (BrokenPipeError, ConnectionResetError):
                pass

        def document(self, body, status=200):
            self.reply(status, json.dumps(body).encode(), "application/json")

        def do_GET(self):
            calls.append(("GET", self.path))
            assert not self.headers.get("Authorization")
            if self.path == "/v1/audio/models":
                self.document({"object": "list", "data": [capability]})
                return
            if self.path == "/v1/models":
                self.document({"object": "list", "data": []})
                return
            if self.path == "/health":
                self.document({"status": "ok"})
                return
            if not self.path.startswith("/v1/audio/generations/"):
                self.document({"error": "Unknown fixture route"}, 404)
                return
            identity = self.path.split("/")[4]
            item = posted[identity]
            if self.path.endswith("/content"):
                result = outcomes["music" if item["prompt"] == "bad-format" else item["kind"]]
                self.reply(200, result, "audio/wav")
            elif item["prompt"] == "wait-for-shutdown":
                self.document({"id": identity, "status": "in_progress", "phase": "generating", "progress": 3})
            else:
                self.document({"id": identity, "status": "completed", "phase": "completed", "progress": 100,
                               "output": {"seed": 27}})

        def do_POST(self):
            assert self.path == "/v1/audio/generations" and not self.headers.get("Authorization")
            calls.append(("POST", self.path))
            body = json.loads(self.rfile.read(int(self.headers["Content-Length"])))
            identity = f"remote-{len(posted) + 1}"
            posted[identity] = body
            if body["prompt"] == "malformed-id":
                self.document({"id": "../outside", "status": "queued"}, status=202)
                return
            if body["prompt"] == "cancel-submit":
                accepted.set()
                assert release_submission.wait(timeout=8)
            self.document({"id": identity, "status": "queued", "phase": "loading", "progress": 10}, status=202)

        def do_DELETE(self):
            assert not self.headers.get("Authorization")
            identity = self.path.split("/")[4]
            assert self.path == f"/v1/audio/generations/{identity}" and identity in posted
            deleted.append(identity)
            self.document({"id": identity, "status": "cancelled"})

        def log_message(self, *_):
            pass

    with ThreadingHTTPServer(("127.0.0.1", 0), Engine) as server:
        worker = Thread(target=server.serve_forever, daemon=True)
        worker.start()
        try:
            yield server.server_port, outcomes, posted, calls, deleted, capability, accepted, release_submission
        finally:
            release_submission.set()
            server.shutdown()
            worker.join(timeout=5)


def wait_job(port, identity, state):
    deadline = time.monotonic() + 10
    while time.monotonic() < deadline:
        jobs = bridge(port, "audio-generation:state", OWNER)["jobs"]
        row = next(job for job in jobs if job["id"] == identity)
        if row["state"] == state:
            return row
        if row["state"] != "running":
            raise AssertionError(row)
        time.sleep(0.06)
    raise AssertionError(f"Audio job {identity} did not become {state}.")


def verify(bundle, root):
    profile = private_dir(root / "profile")
    exchange = private_dir(root / "exchange")
    control = private_dir(root / "session")
    put_private(exchange / "window-authority", OWNER.encode())
    environment = private_env(root / "runtime") | {
        "ANTIMATTER_STATE_DIR": str(profile), "ANTIMATTER_FOLDER_EXCHANGE": str(exchange),
    }

    @contextmanager
    def application():
        marker = control / "server-stop"
        marker.unlink(missing_ok=True)
        port = unused_port()
        token = secrets.token_hex(16)
        program = bundle / "share/antimatter"
        options = environment | {
            "ANTIMATTER_SESSION_DIR": str(control), "ANTIMATTER_PORT": str(port),
            "ANTIMATTER_READY_TOKEN": token, "ANTIMATTER_RENDERER_DIR": str(program / "renderer"),
        }
        with launch([bundle / "bin/nilinterpreter", "--no-ai", program / "server.nil"], root, options) as (process, _):
            deadline = time.monotonic() + 15
            while time.monotonic() < deadline and process.poll() is None:
                try:
                    if request(port, "GET", "/healthz", timeout=0.3) == (200, token.encode()):
                        break
                except OSError:
                    pass
                time.sleep(0.05)
            else:
                raise AssertionError("Packaged server did not become ready.")
            try:
                yield port
            finally:
                marker.touch()
                assert process.wait(timeout=7) == 0
                require_port_closed(port)

    with fixture() as (engine, outcomes, posted, calls, deleted, capability, accepted, release), ExitStack() as applications:
        port = applications.enter_context(application())
        status, _ = request(port, "POST", "/api/bridge", headers={"Content-Type": "application/json",
                            "Origin": f"http://127.0.0.1:{port}"}, body=json.dumps({"channel": "audio-generation:state", "args": []}))
        assert status == 403
        bridge(port, "providers:add", {
            "id": SOURCE, "name": "Private Audio fixture", "kind": "beholdd", "protocol": "openai-chat",
            "baseUrl": f"http://127.0.0.1:{engine}/v1", "apiKey": "", "models": [],
        })
        initial = bridge(port, "audio-editor:create", OWNER, DOCUMENT, session(DOCUMENT))["document"]
        assert not initial["clips"]
        for kind in outcomes:
            bridge(port, "audio-generation:configure", OWNER, {
                "kind": kind, "sourceId": SOURCE, "model": MODEL, "seconds": 10, "steps": 8, "voice": "fixture-voice",
            })

        def start(kind, prompt, **settings):
            state = bridge(port, "audio-generation:start", OWNER, {
                "kind": kind, "prompt": prompt, "documentId": DOCUMENT, "trackId": "track-1", "start": 1.5, **settings,
            })
            return state["jobs"][0]["id"]

        for kind in outcomes:
            settings = {"seed": 7, "bpm": 140, "lyrics": "Synthetic test"} if kind == "music" else {}
            identity = start(kind, f"render-{kind}", **settings)
            row = wait_job(port, identity, "completed")
            # Model output is owned by the original session and remains editable.
            document = bridge(port, "audio-editor:read", OWNER, DOCUMENT)["document"]
            clip = next(item for item in document["clips"] if item["id"] == row["clipId"])
            assert clip["trackId"] == "track-1" and clip["start"] == 1.5
            assert source_bytes(port, OWNER, DOCUMENT, clip["assetId"]) == outcomes[kind]
            if kind == "speech":
                assert "seed" not in row and posted["remote-1"] == {
                    "model": MODEL, "kind": kind, "prompt": "render-speech", "voice": "fixture-voice",
                }
            if kind == "music":
                assert row["seed"] == 27 and all(posted["remote-2"][key] == value for key, value in settings.items())
        assert not deleted

        capability["voices"] = []
        blocked = start("speech", "no-voice")
        assert "voice" in wait_job(port, blocked, "failed")["error"].lower() and len(posted) == 3
        capability["voices"] = ["fixture-voice"]
        malformed = start("speech", "malformed-id")
        assert "job id" in wait_job(port, malformed, "failed")["error"].lower() and not deleted

        malformed_wav = start("effects", "bad-format")
        assert "PCM WAV" in wait_job(port, malformed_wav, "failed")["error"]
        canceled = start("speech", "cancel-submit")
        assert accepted.wait(timeout=5)
        bridge(port, "audio-generation:cancel", OWNER, canceled)
        release.set()
        wait_job(port, canceled, "cancelled")
        assert deleted == ["remote-5", "remote-6"], deleted
        assert len(bridge(port, "audio-editor:read", OWNER, DOCUMENT)["document"]["clips"]) == 3

        closing = start("speech", "wait-for-shutdown")
        deadline = time.monotonic() + 5
        while "remote-7" not in posted and time.monotonic() < deadline:
            time.sleep(0.03)
        assert "remote-7" in posted
        applications.close()
        assert deleted == ["remote-5", "remote-6", "remote-7"], deleted
        before_restart = list(calls)
        with application() as restarted:
            restored = bridge(restarted, "audio-generation:state", OWNER)
            assert len(restored["jobs"]) == 8 and restored["jobs"][0]["id"] == closing
            assert restored["jobs"][0]["state"] == "cancelled"
            assert len(bridge(restarted, "audio-editor:read", OWNER, DOCUMENT)["document"]["clips"]) == 3
            assert calls == before_restart


if __name__ == "__main__":
    parser = ArgumentParser(description=__doc__)
    parser.add_argument("--package", type=Path, required=True)
    args = parser.parse_args()
    with tempfile.TemporaryDirectory(prefix="antimatter-audio-generation-") as temporary:
        verify(args.package.resolve(strict=True), Path(temporary))
    print("Audio generation verified three Beholdd capabilities, owned WAV insertion, format refusal, cancellation and restart.")
