#!/usr/bin/env python3
"""Verify generic Movie endpoint settings and generator queue in the standalone ELF."""

from argparse import ArgumentParser
import json
import os
from pathlib import Path
import stat
import subprocess
from tempfile import TemporaryDirectory

from desktop_window_actions import reject
from elf_package import bridge, private_env, request
from movie_media import make_video, private_dir, put_private, video_response
from movie_video_endpoint import CONTENT_PATH, ROOT, SECRET, endpoint, make_certificate, make_video_variant
from movie_wan_streaming import application, settled, wait_for_stage
from movie_workbench import OWNER


GENERATOR = "video-endpoint"
KEY_NAME = "ANTIMATTER_FIXTURE_MOVIE_VIDEO_KEY"
SYNTHETIC_KEY = {KEY_NAME: SECRET}
GENERATOR_IDS = ["wan-2-2-beholdd", "wan-2-2-comfy", GENERATOR]


def test_fitting(root):
    sdk = Path(os.environ.get("NIL_SDK", ROOT / "build/nil-sdk"))
    compiler = Path(os.environ.get("NIL_COMPILER", sdk / "bin/nilcompiler"))
    interpreter = Path(os.environ.get("NIL_INTERPRETER", sdk / "bin/nilinterpreter"))
    stdlib = Path(os.environ.get("NIL_STD", ROOT / "build/deps/nil/nilstd/src"))
    web = Path(os.environ.get("NIL_WEB_ROOT", ROOT / "build/deps/nil-web")) / "src"
    program = root / "test.nil"
    env = private_env(root / "runtime") | SYNTHETIC_KEY
    subprocess.run([compiler, "--quiet", "--no-bundle", "--emit-binary-nil", "-I", stdlib, "-I", web, "-I", ROOT / "backend",
                    "-o", program, ROOT / "tests/movie_endpoint_settings.matrix"], env=env, check=True, timeout=30)

    def plan(address, credential="", code=0, **order):
        patch = {"enabled": True, "endpoint": address, "credentialRef": credential, "apiKey": SECRET}
        data = {"generatorId": GENERATOR, "prompt": "Fixture only", **order}
        result = subprocess.run([interpreter, "--no-ai", program, "--", json.dumps(patch), json.dumps(data)], env=env,
                                text=True, capture_output=True, timeout=10)
        assert result.returncode == code and SECRET not in (result.stdout + result.stderr), result
        return result.stdout.strip() if code else [json.loads(line) for line in result.stdout.splitlines()]

    binding, render, notes = plan(" HTTP://127.0.0.1:7812/custom/v1/ ")
    assert binding["endpoint"] == "http://127.0.0.1:7812/custom/v1" and "apiKey" not in binding and not notes
    assert [render[name] for name in ("width", "height", "seconds", "fps")] == [2048, 1152, 5, 25]
    _, render, notes = plan(binding["endpoint"], width=3200, height=1800, seconds=28, seed=7, negative="No signs")
    assert [render[name] for name in ("width", "height", "seconds", "fps", "negative")] == [2048, 1152, 15, 25, ""]
    assert "seed" not in render and len(notes) == 4
    # The hostname-specific admission and fitting here are pure. No request is opened.
    official = "HTTPS://API.OpenAI.COM:443/v1/"
    for width, height, asked, fitted in ((2048, 1152, 1, [1280, 720, 4]), (520, 600, 7, [720, 1280, 8]),
                                          (510, 511, 99, [1280, 720, 12])):
        binding, render, notes = plan(official, KEY_NAME, width=width, height=height, seconds=asked)
        assert binding["endpoint"] == "https://api.openai.com/v1" and binding["credentialRef"] == KEY_NAME
        assert [render[name] for name in ("width", "height", "seconds")] == fitted and len(notes) == 2
    assert "credential environment variable" in plan(official, code=2)
    assert "unavailable" in plan(official, "MISSING_FIXTURE_KEY", code=2)
    assert "HTTPS" in plan("http://localhost:7812/v1", code=1)
    assert "blank" in plan("http://127.0.0.1:7812/v1", KEY_NAME, code=1)
    assert "name an environment variable" in plan(official, "Invalid=key", code=1)


def test_package(package, root):
    env = private_env(root / "fixture")
    webm = make_video(root, env)
    mov = make_video_variant(root, env, "mov", "qtmux")
    tls = make_certificate(root, env)
    running_env = SYNTHETIC_KEY | {"ANTIMATTER_CA_FILE": str(tls[0])}
    profile = private_dir(root / "profile")
    movie = profile / "universes/movie"
    queue_path = profile / "universes/queue.json"
    binding_path = profile / "movie-video-endpoint-binding.json"
    with (endpoint("instant", webm, "video/webm") as (http, http_calls, http_posts),
          endpoint("poll", mov, "video/quicktime", tls=tls) as (https, tls_calls, tls_posts),
          endpoint("cancel-download", webm, "video/webm") as (paused, paused_calls, _)):
        with application(package, private_dir(root / "first"), profile, extra_env=running_env) as (port, process):
            reject(port, "generators:bindings", 403, "_" * 48)
            bindings = bridge(port, "generators:bindings", OWNER)
            assert [binding["generatorId"] for binding in bindings] == GENERATOR_IDS
            assert not bindings[2]["enabled"]

            def bind(url, model="", credential=""):
                return bridge(port, "universes:bindGenerator", OWNER, GENERATOR, {
                    "enabled": True, "endpoint": url, "model": model, "credentialRef": credential, "apiKey": SECRET,
                })

            def order(prompt, **fields):
                return {"generatorId": GENERATOR, "prompt": prompt, **fields}

            def enqueue(prompt, **fields):
                return bridge(port, "generators:queue", OWNER, order(prompt, **fields))["jobs"][0]

            reject(port, "generators:queue", 422, OWNER, order("Disabled"))
            for options in ({"endpoint": http, "credentialRef": KEY_NAME},
                            {"endpoint": https, "credentialRef": "invalid name"}, {"endpoint": https + "?query=1"}):
                reject(port, "universes:bindGenerator", 422, OWNER, GENERATOR, {"enabled": True, **options})
            bind(https, "ignored model", "MISSING_FIXTURE_KEY")
            reject(port, "generators:queue", 422, OWNER, order("Missing env"))
            assert not http_calls and not tls_calls

            bind(http)
            quick = enqueue("Quick fixture", seed=17, negative="Unused negative", width=3200, height=1800, seconds=28)
            complete = settled(port, quick["id"], "done")
            assert complete["outputPath"].endswith(".webm") and complete["outputInfo"] is None and complete["seed"] is None
            assert len(complete["notes"]) == 4 and complete["progress"] == 1
            assert http_posts == [{"prompt": "Quick fixture", "seconds": "15", "size": "2048x1152"}]
            assert video_response(port, "movie:one-off-video", OWNER, quick["id"]) == (200, webm)

            bind(paused)
            cancel = enqueue("Cancel this transfer")
            wait_for_stage(process.pid, movie)
            assert paused_calls[-1] == ("GET", CONTENT_PATH)
            assert len(list((movie / "one-offs").iterdir())) == 1

            film = bridge(port, "movie:create", OWNER, "Private video endpoint")
            bridge(port, "movie:edit", OWNER, film["id"], [
                {"op": "add-shot", "shot": {"id": "scene", "slug": "One shot"}},
                {"op": "cut-insert", "shotId": "scene", "before": None},
            ])
            saved = bind(https, "mock model", KEY_NAME)
            assert saved["credentialRef"] == KEY_NAME and "apiKey" not in saved and SECRET not in json.dumps(saved)
            direct = enqueue("Direct fixture", productionId=film["id"], shotId="scene", width=722, height=1284, seconds=9)
            bind(http, "Changed after queuing")
            assert not tls_calls
            bridge(port, "generators:cancel", OWNER, cancel["id"])
            settled(port, cancel["id"], "cancelled")
            attached = settled(port, direct["id"], "done")
            assert len(http_posts) == 1 and tls_posts == [{"model": "mock model", "prompt": "Direct fixture", "seconds": "9", "size": "648x1152"}]
            assert tls_calls[-1] == ("GET", CONTENT_PATH)
            assert attached["outputPath"].endswith(".mov") and attached["outputInfo"] is None
            production = bridge(port, "movie:read", OWNER, film["id"])
            (shot,) = production["shots"]
            (take,) = shot["takes"]
            assert shot["selectedTakeId"] == take["id"] and production["cut"] == [{"shotId": "scene"}]
            assert take["author"]["name"] == "Video endpoint" and take["path"] == attached["outputPath"]
            assert [take[name] for name in ("width", "height", "seconds", "audio")] == [648, 1152, 9, True] and take.get("seed") is None
            assert video_response(port, "movie:take-video", OWNER, film["id"], "scene", take["id"]) == (200, mov)
            media_url = bridge(port, "movie:video-url", OWNER, film["id"], "scene", take["id"])
            assert request(port, "GET", media_url, headers={"Range": "bytes=0-31"}) == (206, mov[:32])
            assert bridge(port, "generators:binding", OWNER) == bindings[0]
            bind(https, "Next render", KEY_NAME)
        assert all(method in ("GET", "POST") for method, _ in http_calls + tls_calls + paused_calls)
        for path in (queue_path, binding_path):
            assert stat.S_IMODE(path.stat().st_mode) == 0o600 and SECRET.encode() not in path.read_bytes()
        assert KEY_NAME in binding_path.read_text() and KEY_NAME not in queue_path.read_text()

        observed = http_calls + tls_calls + paused_calls
        persisted = json.loads(queue_path.read_bytes())
        rows = [attached | {"state": "running"}, cancel | {"state": "queued"}]
        put_private(queue_path, json.dumps(persisted | {"jobs": rows}).encode())
        with application(package, private_dir(root / "second"), profile, extra_env=running_env) as (port, _):
            saved = bridge(port, "generators:bindings", OWNER)
            assert saved[2]["endpoint"] == https and saved[2]["credentialRef"] == KEY_NAME
            restored = bridge(port, "generators:jobs", OWNER)["jobs"]
            assert [(row["id"], row["state"]) for row in restored] == [(direct["id"], "failed"), (cancel["id"], "cancelled")]
            assert video_response(port, "movie:take-video", OWNER, film["id"], "scene", take["id"]) == (200, mov)
            assert observed == http_calls + tls_calls + paused_calls


if __name__ == "__main__":
    parser = ArgumentParser(description=__doc__)
    parser.add_argument("--package", type=Path, required=True)
    options = parser.parse_args()
    with TemporaryDirectory(prefix="antimatter-movie-video-endpoint-") as scratch:
        isolated = Path(scratch)
        test_fitting(isolated)
        test_package(options.package.resolve(strict=True), isolated)
    print("Movie generic endpoint settings, v55 fitting, loopback HTTP and TLS clips, scoped cancellation, and restart passed.")
