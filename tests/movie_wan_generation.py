#!/usr/bin/env python3
"""Render a private synthetic Wan one-off from the standalone Movie queue."""

from argparse import ArgumentParser
from contextlib import contextmanager
import fcntl
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
import json
from pathlib import Path
from tempfile import TemporaryDirectory
from threading import Event, Thread
import time

from desktop_window_actions import reject, until
from elf_package import bridge, packaged_server, private_env
from movie_media import make_video, private_dir, put_private, video_response
from movie_playback_ranges import media, mint
from movie_workbench import OWNER


GENERATOR = "wan-2-2-beholdd"
MODEL = "Wan-AI/Wan2.2-TI2V-5B-Diffusers"
SOURCE = "wan-loopback-fixture"


@contextmanager
def engine(video):
    submitted = {}
    finish = Event()
    calls = []
    cancelled = []
    first_post = Event()
    release_post = Event()

    class Wan(BaseHTTPRequestHandler):
        def document(self, body):
            self.reply(json.dumps(body).encode(), "application/json")

        def reply(self, content, content_type):
            self.send_response(200)
            self.send_header("Content-Type", content_type)
            self.send_header("Content-Length", str(len(content)))
            self.end_headers()
            try:
                self.wfile.write(content)
            except (BrokenPipeError, ConnectionResetError):
                pass

        def do_GET(self):
            assert not self.headers.get("Authorization")
            calls.append(("GET", self.path))
            if self.path == "/v1/videos/models":
                self.document({"data": [{"id": MODEL, "available": True}]})
                return
            if self.path.endswith("/content"):
                self.reply(video, "video/webm")
                return
            if not self.path.startswith("/v1/videos/"):
                self.send_error(404)
                return
            identity = self.path.split("/")[3]
            assert identity in submitted
            if submitted[identity]["prompt"] in ("A private moonlit scene", "Render a matching take") and not finish.is_set():
                self.document({"id": identity, "status": "in_progress", "phase": "generating", "progress": 40})
                return
            self.document({"id": identity, "status": "completed", "progress": 100, "notes": ["Encoded VP8", "Encoded VP8"], "output": {
                "width": 240, "height": 144, "frames": 72, "fps": 24, "seconds": 3,
                "audio": False, "seed": 19,
            }})

        def do_POST(self):
            assert self.path == "/v1/videos" and not self.headers.get("Authorization")
            calls.append(("POST", self.path))
            submitted[f"wan-{len(submitted) + 1}"] = body = json.loads(self.rfile.read(int(self.headers["Content-Length"])))
            if body["prompt"] == "Cancel after submit":
                first_post.set()
                assert release_post.wait(6)
            self.document({"id": f"wan-{len(submitted)}", "status": "queued", "phase": "queued"})

        def do_DELETE(self):
            assert not self.headers.get("Authorization")
            calls.append(("DELETE", self.path))
            identity = self.path.split("/")[3]
            assert identity in submitted
            cancelled.append(identity)
            self.document({"id": identity, "status": "cancelled"})

        def log_message(self, *_):
            pass

    with ThreadingHTTPServer(("127.0.0.1", 0), Wan) as server:
        thread = Thread(target=server.serve_forever, daemon=True)
        thread.start()
        try:
            yield server.server_port, submitted, finish, calls, cancelled, first_post, release_post
        finally:
            release_post.set()
            server.shutdown()
            thread.join(timeout=5)


def wait_for_job(port, identity, state):
    deadline = time.monotonic() + 10
    while time.monotonic() < deadline:
        queue = bridge(port, "generators:jobs", OWNER)
        job = next(row for row in queue["jobs"] if row["id"] == identity)
        if job["state"] == state:
            return job
        if job["state"] in ("done", "failed", "cancelled"):
            raise AssertionError(job)
        time.sleep(0.06)
    raise AssertionError(f"Movie job {identity} did not become {state}.")


def verify(bundle, root):
    environment = private_env(root / "runtime")
    video = make_video(root, environment)
    profile = private_dir(root / "profile")
    state_file = profile / "universes/queue.json"
    exchange = private_dir(root / "exchange")
    put_private(exchange / "window-authority", OWNER.encode())
    environment |= {"ANTIMATTER_STATE_DIR": str(profile), "ANTIMATTER_FOLDER_EXCHANGE": str(exchange)}

    def application():
        return packaged_server(bundle, root, environment, use_fixture_exchange=True)

    with engine(video) as (upstream, submitted, finish, calls, cancelled, first_post, release_post):
        with application() as port:
            reject(port, "generators:jobs", 403, "_" * 48)
            bridge(port, "providers:add", {"id": SOURCE, "name": "Private Wan fixture", "kind": "beholdd", "protocol": "openai-chat",
                                         "baseUrl": f"http://127.0.0.1:{upstream}/v1", "apiKey": "", "models": []})
            assert not bridge(port, "generators:binding", OWNER)["enabled"]
            enabled = bridge(port, "universes:bindGenerator", OWNER, GENERATOR, {"enabled": True, "sourceId": SOURCE, "steps": 5})
            assert enabled["sourceId"] == SOURCE and enabled["steps"] == 5

            def queue(prompt, **details):
                state = bridge(port, "generators:queue", OWNER, {
                    "generatorId": GENERATOR, "prompt": prompt, "width": 1280, "height": 704, "seconds": 3, **details,
                })
                return state["jobs"][0]["id"]

            rendered = queue("A private moonlit scene", seed=17)
            running = wait_for_job(port, rendered, "running")
            queued = queue("Cancel while waiting")
            waiting = wait_for_job(port, queued, "queued")
            bridge(port, "generators:cancel", OWNER, queued)
            wait_for_job(port, queued, "cancelled")
            finish.set()
            completed = wait_for_job(port, rendered, "done")
            assert completed["seed"] == 19 and completed["outputInfo"]["seconds"] == 3
            assert completed["notes"].count("Encoded VP8") == 1
            assert submitted["wan-1"] == {"model": MODEL, "prompt": "A private moonlit scene", "seconds": "3", "size": "1280x704",
                                          "fps": 24, "steps": 5, "guidance": 5, "seed": 17}
            assert not cancelled and len(submitted) == 1
            queue_state = bridge(port, "generators:jobs", OWNER)
            (take,) = queue_state["oneOffs"]
            assert take["id"] == rendered and take["path"] == completed["outputPath"]
            assert take["notes"] == completed["notes"]
            assert video_response(port, "movie:one-off-video", OWNER, rendered) == (200, video)
            created = bridge(port, "movie:create", OWNER, "Fixture production")
            adopted = bridge(port, "movie:adopt-one-off", OWNER, created["id"], rendered)
            assert len(adopted["shots"]) == 1
            original_shot = adopted["shots"][0]
            shot_id = original_shot["id"]
            selected_take = original_shot["selectedTakeId"]
            reject(port, "generators:queue", 422, OWNER, {
                "generatorId": GENERATOR, "prompt": "Missing shot", "productionId": created["id"], "shotId": "missing",
            })
            finish.clear()
            direct = queue("Render a matching take", productionId=created["id"], shotId=shot_id)
            wait_for_job(port, direct, "running")
            bridge(port, "movie:edit", OWNER, created["id"], [
                {"op": "update-shot", "id": shot_id, "patch": {"intent": "Concurrent shot edit"}},
            ])
            production_file = profile / "universes/movie/productions" / f'{created["id"]}.json'
            with state_file.open("rb") as locked_queue:
                fcntl.flock(locked_queue, fcntl.LOCK_EX)
                finish.set()
                until(lambda: len(json.loads(production_file.read_bytes())["shots"][0]["takes"]) == 2,
                      "take publishes while its queue receipt is locked", timeout=8)
                still_running = next(job for job in json.loads(state_file.read_bytes())["jobs"] if job["id"] == direct)
                assert still_running["state"] == "running"
            finished = wait_for_job(port, direct, "done")
            latest = bridge(port, "movie:read", OWNER, created["id"])
            (latest_shot,) = latest["shots"]
            prior, new_take = latest_shot["takes"]
            assert latest_shot["intent"] == "Concurrent shot edit" and latest_shot["selectedTakeId"] == selected_take
            assert prior == original_shot["takes"][0] and latest["cut"] == adopted["cut"]
            assert new_take["path"] == finished["outputPath"] and new_take["notes"] == finished["notes"]
            assert new_take["seconds"] == 3 and new_take["width"] == 240 and new_take["height"] == 144
            assert video_response(port, "movie:take-video", OWNER, created["id"], shot_id, new_take["id"]) == (200, video)
            assert [take["id"] for take in bridge(port, "generators:jobs", OWNER)["oneOffs"]] == [rendered]

            active = queue("Cancel after submit")
            assert first_post.wait(timeout=5)
            bridge(port, "generators:cancel", OWNER, active)
            release_post.set()
            wait_for_job(port, active, "cancelled")
            assert cancelled == ["wan-3"], cancelled
            assert bridge(port, "generators:clearFinished", OWNER)["jobs"] == []
        saved = json.loads(state_file.read_bytes())
        library = profile / "universes/movie/one-offs"
        original = library / take["path"]
        assert original.name == f"render-{rendered.removeprefix('job-')}.webm"
        assert original.read_bytes() == video
        old = "legacy-one-off"
        old_path = library / "finished.webm"
        put_private(old_path, video)
        folder_job = "job-11111111-1111-4111-8111-111111111111"
        folder_path = private_dir(library / f"render-{folder_job.removeprefix('job-')}.webm")
        put_private(folder_path / "keep.webm", video)
        linked_job = "job-22222222-2222-4222-8222-222222222222"
        linked_path = library / f"render-{linked_job.removeprefix('job-')}.webm"
        linked_path.symlink_to(old_path.name)
        unpaired_job = "job-33333333-3333-4333-8333-333333333333"
        protected_path = library / "render-44444444-4444-4444-8444-444444444444.webm"
        put_private(protected_path, video)
        saved["oneOffs"] += [take | {"id": job, "path": path.name} for job, path in (
            (old, old_path), (folder_job, folder_path), (linked_job, linked_path), (unpaired_job, protected_path),
        )]
        put_private(state_file, json.dumps(saved | {"jobs": [running, waiting]}).encode())
        before_restart = calls[:]
        with application() as port:
            restored = bridge(port, "generators:jobs", OWNER)
            assert restored["oneOffs"][0]["id"] == rendered
            assert [(row["id"], row["state"]) for row in restored["jobs"]] == [(rendered, "failed"), (queued, "cancelled")]
            assert before_restart == calls
            reject(port, "generators:removeOneOff", 403, "_" * 48, rendered)
            playback = mint(port, take=rendered)
            adopted_url = mint(port, created["id"], shot_id, selected_take)
            direct_url = mint(port, created["id"], shot_id, new_take["id"])
            with state_file.open("rb") as locked_queue:
                fcntl.flock(locked_queue, fcntl.LOCK_EX)
                reject(port, "generators:removeOneOff", 422, OWNER, rendered)
                assert original.read_bytes() == video
            with media(port, playback, Range="bytes=0-31") as response:
                assert response.status == 206 and response.read() == video[:32]
            remaining = bridge(port, "generators:removeOneOff", OWNER, rendered)["oneOffs"]
            assert {row["id"] for row in remaining} == {old, folder_job, linked_job, unpaired_job}
            assert not original.exists()
            with media(port, playback, Range="bytes=0-31") as response:
                assert response.status == 404
            mint(port, take=rendered, status=404)
            assert video_response(port, "movie:one-off-video", OWNER, rendered)[0] == 404
            shot = adopted["shots"][0]
            assert video_response(port, "movie:take-video", OWNER, created["id"], shot["id"], shot["selectedTakeId"]) == (200, video)
            assert video_response(port, "movie:take-video", OWNER, created["id"], shot_id, new_take["id"]) == (200, video)
            for url in (adopted_url, direct_url):
                with media(port, url) as response:
                    assert response.status == 200 and response.read() == video
            for job in (old, folder_job, linked_job, unpaired_job):
                remaining = bridge(port, "generators:removeOneOff", OWNER, job)["oneOffs"]
            assert remaining == []
            assert old_path.read_bytes() == protected_path.read_bytes() == (folder_path / "keep.webm").read_bytes() == video
            assert linked_path.is_symlink() and linked_path.readlink() == Path(old_path.name)


if __name__ == "__main__":
    parser = ArgumentParser(description=__doc__)
    parser.add_argument("--package", type=Path, required=True)
    args = parser.parse_args()
    with TemporaryDirectory(prefix="antimatter-wan-one-off-") as temporary:
        verify(args.package.resolve(strict=True), Path(temporary))
    print("Movie verified the persisted Wan queue, adoption, cancellation, restart, and owned Recent file removal.")
