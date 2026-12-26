#!/usr/bin/env python3
"""Run ComfyUI Quick and shot renders against two disposable loopback fixtures."""

from argparse import ArgumentParser
from contextlib import contextmanager, suppress
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
import json
from pathlib import Path
import tempfile
from threading import Event, Thread
from urllib.parse import parse_qs, urlsplit

from desktop_window_actions import reject
from elf_package import bridge, private_env
from movie_media import make_video, private_dir, put_private, video_response
from movie_wan_streaming import application, settled, wait_for_stage
from movie_workbench import OWNER


COMFY = "wan-2-2-comfy"
WAN = "wan-2-2-beholdd"
PREFIX = "/media"
GOOD_INPUTS = {"text": "%prompt%", "negative": "%negative%", "seed": "%seed%", "width": "%width%",
               "height": "%height%", "frames": "%frames%", "fps": "%fps%", "model": "%model%"}


@contextmanager
def engine(clip, paused=()):
    gates = {label: (Event(), Event()) for label in paused}
    posts, calls = {}, []

    class Comfy(BaseHTTPRequestHandler):
        protocol_version = "HTTP/1.1"

        def log_message(self, *_ignored):
            pass

        def response(self, mime, size):
            self.send_response(200)
            self.send_header("Content-Type", mime)
            self.send_header("Content-Length", str(size))
            self.send_header("Connection", "close")
            self.end_headers()
            self.close_connection = True

        def document(self, value):
            payload = json.dumps(value).encode()
            self.response("application/json", len(payload))
            with suppress(BrokenPipeError, ConnectionResetError):
                self.wfile.write(payload)

        def do_POST(self):
            calls.append(("POST", self.path))
            assert self.path == f"{PREFIX}/prompt" and self.headers.get("Authorization") is None
            payload = json.loads(self.rfile.read(int(self.headers["Content-Length"])))
            identity = f"fixture-{len(posts) + 1}"
            posts[identity] = payload
            self.document({"prompt_id": identity})

        def do_GET(self):
            calls.append(("GET", self.path))
            assert self.headers.get("Authorization") is None
            parsed = urlsplit(self.path)
            if parsed.path.startswith(f"{PREFIX}/history/"):
                identity = parsed.path.split("/")[-1]
                assert identity in posts
                self.document({identity: {"status": {"status_str": "success", "completed": True}, "outputs": {
                    "1": {"images": [{"filename": "still.png", "type": "temp"}]},
                    "2": {"gifs": [{"filename": f"{identity}.webm", "subfolder": "private clips", "type": "output"}]},
                }}})
                return
            assert parsed.path == f"{PREFIX}/view", self.path
            parameters = parse_qs(parsed.query)
            (filename,) = parameters["filename"]
            assert parameters == {"filename": [filename], "subfolder": ["private clips"], "type": ["output"]}
            payload = posts[filename.removesuffix(".webm")]
            text = payload["prompt"]["7"]["inputs"]["text"]
            self.response("video/webm", len(clip))
            with suppress(BrokenPipeError, ConnectionResetError):
                if text in gates:
                    self.wfile.write(clip[:4096])
                    entered, released = gates[text]
                    entered.set()
                    if released.wait(15):
                        self.wfile.write(clip[4096:])
                else:
                    self.wfile.write(clip)

        def do_DELETE(self):
            calls.append(("DELETE", self.path))
            self.send_error(405)

    with ThreadingHTTPServer(("127.0.0.1", 0), Comfy) as server:
        thread = Thread(target=server.serve_forever, daemon=True)
        thread.start()
        try:
            yield f"http://127.0.0.1:{server.server_port}{PREFIX}", gates, posts, calls
        finally:
            for _, release in gates.values():
                release.set()
            server.shutdown()
            thread.join(timeout=5)


def workflow_file(path, inputs):
    put_private(path, json.dumps({"7": {"class_type": "Fixture", "inputs": inputs}}).encode())


def run(package, root):
    clip = make_video(root, private_env(root / "fixture"))
    profile = private_dir(root / "profile")
    movie = profile / "universes/movie"
    library = movie / "one-offs"
    queue_state = profile / "universes/queue.json"
    workflow = root / "Movie workflow API.json"
    changed_workflow = root / "Edited while queued.json"
    unbound = root / "Workflow controls the seed.json"
    workflow_file(workflow, GOOD_INPUTS)
    workflow_file(changed_workflow, GOOD_INPUTS)
    workflow_file(unbound, {"text": "%prompt%"})

    with (engine(clip, ["Quick %seed% stays literal"]) as (first_endpoint, first_gates, first_posts, first_calls),
          engine(clip, ["Cancel during transfer", "Shutdown transfer"]) as (second_endpoint, second_gates, second_posts, second_calls)):
        with application(package, private_dir(root / "first"), profile) as (port, process):
            reject(port, "generators:bindings", 403, "_" * 48)
            wan = bridge(port, "generators:binding", OWNER)
            assert wan["generatorId"] == WAN and not wan["enabled"]
            bindings = bridge(port, "generators:bindings", OWNER)
            assert [item["generatorId"] for item in bindings] == [WAN, COMFY, "video-endpoint"]
            assert not bindings[2]["enabled"]
            for invalid in ("https://127.0.0.1:3412", "http://localhost:3412", "http://127.0.0.1:3412/media/../wrong"):
                reject(port, "universes:bindGenerator", 422, OWNER, COMFY, {"enabled": True, "endpoint": invalid})
            assert not first_calls and not second_calls

            def bind(endpoint, path, model):
                return bridge(port, "universes:bindGenerator", OWNER, COMFY, {
                    "enabled": True, "endpoint": endpoint, "workflow": str(path), "model": model,
                })

            def queue(prompt, **fields):
                arguments = {"generatorId": COMFY, "prompt": prompt, "negative": "No titles",
                             "seconds": 3, "width": 960, "height": 544, "seed": 73, **fields}
                return bridge(port, "generators:queue", OWNER, arguments)["jobs"][0]

            assert bind(first_endpoint, workflow, "fixture-model-A")["endpoint"] == first_endpoint
            quick = queue("Quick %seed% stays literal")
            entered, released = first_gates["Quick %seed% stays literal"]
            assert entered.wait(8)
            wait_for_stage(process.pid, movie)
            assert not library.exists()

            film = bridge(port, "movie:create", OWNER, "ComfyUI production")
            bridge(port, "movie:edit", OWNER, film["id"], [
                {"op": "add-shot", "shot": {"id": "scene", "slug": "A shot"}},
                {"op": "cut-insert", "shotId": "scene", "before": None},
            ])
            direct = queue("Direct shot", productionId=film["id"], shotId="scene")
            bind(second_endpoint, changed_workflow, "fixture-model-B")
            stale = queue("Workflow changed")
            workflow_file(changed_workflow, GOOD_INPUTS | {"extra": "changed after enqueue"})
            waiting = queue("Cancel queued")
            bridge(port, "generators:cancel", OWNER, waiting["id"])
            settled(port, waiting["id"], "cancelled")
            bridge(port, "movie:edit", OWNER, film["id"], [
                {"op": "update-shot", "id": "scene", "patch": {"intent": "An edit during rendering"}},
            ])
            released.set()

            complete = settled(port, quick["id"], "done")
            attached = settled(port, direct["id"], "done")
            changed = settled(port, stale["id"], "failed")
            assert "workflow changed after this render was queued" in changed["error"]
            assert not second_calls
            assert [entry["prompt"]["7"]["inputs"]["text"] for entry in first_posts.values()] == [
                "Quick %seed% stays literal", "Direct shot",
            ]
            for entry in first_posts.values():
                assert entry["client_id"] and entry["prompt"]["7"]["inputs"] | {"text": "%prompt%"} == {
                    "text": "%prompt%", "negative": "No titles", "seed": 73, "width": 960, "height": 544,
                    "frames": 73, "fps": 24, "model": "fixture-model-A",
                }
            assert complete["seed"] == 73 and complete.get("outputInfo") is None and attached.get("outputInfo") is None
            assert video_response(port, "movie:one-off-video", OWNER, quick["id"]) == (200, clip)
            production = bridge(port, "movie:read", OWNER, film["id"])
            (shot,) = production["shots"]
            (take,) = shot["takes"]
            assert shot["selectedTakeId"] == take["id"] and shot["intent"] == "An edit during rendering"
            assert production["cut"] == [{"shotId": "scene"}]
            assert take["path"] == attached["outputPath"] and take["audio"] is False
            assert [take[key] for key in ("width", "height", "seconds", "seed")] == [960, 544, 3, 73]
            assert take["author"]["name"] == "Wan 2.2 (ComfyUI)"
            assert video_response(port, "movie:take-video", OWNER, film["id"], "scene", take["id"]) == (200, clip)

            bind(second_endpoint, unbound, "")
            active = queue("Cancel during transfer")
            entered, released = second_gates["Cancel during transfer"]
            assert entered.wait(8)
            wait_for_stage(process.pid, movie)
            bridge(port, "generators:cancel", OWNER, active["id"])
            settled(port, active["id"], "cancelled")
            released.set()
            unbound_job = queue("Workflow supplies its own seed")
            unbound_done = settled(port, unbound_job["id"], "done")
            assert unbound_done["seed"] is None and unbound_done.get("outputInfo") is None
            assert any("seed is unknown" in note for note in unbound_done["notes"])
            assert any("requested negative prompt was not applied" in note for note in unbound_done["notes"])
            assert video_response(port, "movie:one-off-video", OWNER, unbound_job["id"]) == (200, clip)
            assert bridge(port, "generators:binding", OWNER) == wan

            shutdown = queue("Shutdown transfer")
            assert second_gates["Shutdown transfer"][0].wait(8)
            wait_for_stage(process.pid, movie)
        second_gates["Shutdown transfer"][1].set()
        persisted = json.loads(queue_state.read_bytes())
        assert next(row for row in persisted["jobs"] if row["id"] == shutdown["id"])["state"] == "cancelled"
        assert {path.name for path in library.iterdir()} == {complete["outputPath"], unbound_done["outputPath"]}
        assert all(method in {"GET", "POST"} and "/interrupt" not in path and "/queue" not in path
                   for method, path in first_calls + second_calls)

        # Simulate a crash with local running/queued receipts, as in the Wan compatibility test.
        recovered_jobs = [direct | {"state": "running"}, waiting]
        put_private(queue_state, json.dumps(persisted | {"jobs": recovered_jobs}).encode())
        observed = first_calls + second_calls
        with application(package, private_dir(root / "second"), profile) as (port, _):
            restored = bridge(port, "generators:jobs", OWNER)
            assert [(row["id"], row["state"]) for row in restored["jobs"]] == [(direct["id"], "failed"), (waiting["id"], "cancelled")]
            assert bridge(port, "generators:bindings", OWNER)[1]["endpoint"] == second_endpoint
            assert observed == first_calls + second_calls


if __name__ == "__main__":
    parser = ArgumentParser(description=__doc__)
    parser.add_argument("--package", type=Path, required=True)
    options = parser.parse_args()
    with tempfile.TemporaryDirectory(prefix="antimatter-comfy-movie-") as scratch:
        run(options.package.resolve(strict=True), Path(scratch))
    print("ComfyUI Quick and shot clips, pinned workflow, scoped cancellation, settings, and restart passed on the standalone ELF.")
