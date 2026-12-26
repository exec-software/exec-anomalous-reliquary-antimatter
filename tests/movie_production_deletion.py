#!/usr/bin/env python3
"""Delete a Movie with saved media using only a private standalone profile."""

from argparse import ArgumentParser
from concurrent.futures import ThreadPoolExecutor
from http.client import HTTPException
import json
from pathlib import Path
import signal
import subprocess
from tempfile import TemporaryDirectory

from desktop_window_actions import reject, until
from elf_package import HOST, bridge, packaged_server, private_env, request
from movie_media import OTHER, PRODUCTION, SHOT, TAKE, make_video, private_dir, put_private, seeded_movie
from movie_playback_ranges import media, mint
from movie_video_endpoint import CONTENT_PATH, endpoint
from movie_wan_streaming import settled, wait_for_stage
from movie_workbench import OWNER
from remote_metadata_receipts import STOP_AT_SELECTOR, running


STOP_DURING_REMOVAL = r'''
int unlinkat(int fd, const char *name, int flags) {
    int (*real)(int, const char *, int) = dlsym(RTLD_NEXT, "unlinkat");
    const char *phase = getenv("AM_RECEIPT_TEST_PHASE");
    const char *armed = getenv("AM_RECEIPT_TEST_ARMED");
    if (phase && armed && strcmp(phase, "during") == 0 && strcmp(name, "clip.webm") == 0 && access(armed, F_OK) == 0) stopped();
    return real(fd, name, flags);
}
'''


def seed(room):
    env = private_env(room / "runtime")
    video = make_video(room, env)
    profile, queue, outside, original, one_off = seeded_movie(room, video)
    exchange = private_dir(room / "exchange")
    put_private(exchange / "window-authority", OWNER.encode())
    env |= {"ANTIMATTER_STATE_DIR": str(profile), "ANTIMATTER_FOLDER_EXCHANGE": str(exchange)}
    return env, profile / "universes/movie", queue, outside, video, original, one_off


def verify(package, room, baseline=False):
    env, movies, queue, outside, video, original, one_off = seed(room)
    queued = queue.read_bytes()
    document = movies / "productions" / f"{PRODUCTION}.json"
    owned = movies / "assets" / PRODUCTION
    other = movies / "assets" / OTHER / "clip.webm"

    with packaged_server(package, room, env, use_fixture_exchange=True) as port:
        assert bridge(port, "movie:read", OWNER, PRODUCTION) == original
        clip = mint(port, PRODUCTION, SHOT, TAKE)
        standalone = mint(port)
        with media(port, clip, Range="bytes=0-15") as reply:
            assert reply.status == 206 and reply.read() == video[:16]
        reject(port, "movie:remove", 403, "b" * 48, PRODUCTION)

        if baseline:
            status, raw = request(port, "POST", "/api/bridge", headers={"Origin": f"http://{HOST}:{port}",
                "Content-Type": "application/json"}, body=json.dumps({"channel": "movie:remove", "args": [OWNER, PRODUCTION]}))
            assert status == 422 and "owns a media directory" in json.loads(raw)["error"]
            assert owned.is_dir() and document.is_file()
            with media(port, clip, Range="bytes=0-15") as reply:
                assert reply.status == 206 and reply.read() == video[:16]
            return

        parked = owned.with_name("parked")
        owned.rename(parked)
        owned.symlink_to(other.parent)
        reject(port, "movie:remove", 422, OWNER, PRODUCTION)
        assert document.is_file() and other.read_bytes() == video
        owned.unlink()
        parked.rename(owned)
        clip = mint(port, PRODUCTION, SHOT, TAKE)

        assert [row["id"] for row in bridge(port, "movie:remove", OWNER, PRODUCTION)] == [OTHER]
        assert not document.exists() and not owned.exists()
        assert other.read_bytes() == outside.read_bytes() == video
        reject(port, "movie:read", 422, OWNER, PRODUCTION)
        reject(port, "movie:edit", 422, OWNER, PRODUCTION, [{"op": "set", "patch": {"title": "Deleted movie"}}])
        mint(port, PRODUCTION, SHOT, TAKE, status=404)
        with media(port, clip, Range="bytes=0-15") as reply:
            assert reply.status == 404
        with media(port, standalone, Range="bytes=0-15") as reply:
            assert reply.status == 206 and reply.read() == video[:16]
        assert bridge(port, "movie:one-offs", OWNER)["oneOffs"] == [one_off]
        assert queue.read_bytes() == queued

    with packaged_server(package, room, env, use_fixture_exchange=True) as port:
        assert [row["id"] for row in bridge(port, "movie:list", OWNER)] == [OTHER]
        assert not document.exists() and not owned.exists()


def verify_interruption(package, room, probe, phase):
    env, movies, _, outside, video, _, _ = seed(room)
    document = movies / "productions" / f"{PRODUCTION}.json"
    assets = movies / "assets"
    owned = assets / PRODUCTION
    before = owned.stat().st_ino
    armed, reached = room / "armed", room / "reached"
    fault = {"LD_PRELOAD": str(probe), "AM_RECEIPT_TEST_PHASE": phase,
             "AM_RECEIPT_TEST_ARMED": str(armed), "AM_RECEIPT_TEST_REACHED": str(reached)}
    with running(package, room, env | fault) as (port, process):
        put_private(armed, b"")
        with ThreadPoolExecutor(max_workers=1) as caller:
            attempted = caller.submit(bridge, port, "movie:remove", OWNER, PRODUCTION, timeout=20)
            until(reached.is_file, f"production deletion {phase} publication", timeout=18)
            marker = json.loads(document.read_bytes())
            assert marker["deleted"] and marker["id"] == PRODUCTION
            stage = assets / marker["stage"]
            detached = stage / PRODUCTION
            held = owned if phase == "after" else detached
            assert held.stat().st_ino == before and stage.is_dir()
            process.kill()
            assert process.wait(timeout=5) == -signal.SIGKILL
            try:
                attempted.result(timeout=5)
            except (OSError, HTTPException):
                pass
            else:
                raise AssertionError("Deletion completed before the interrupted operation")

    parked = assets / "parked"
    if phase == "after":
        owned.rename(parked)
    private_dir(owned)
    unrelated = b"Private replacement media"
    put_private(owned / "replacement", unrelated)
    with running(package, room, env) as (port, _):
        assert [row["id"] for row in bridge(port, "movie:list", OWNER)] == [OTHER]
        reject(port, "movie:read", 422, OWNER, PRODUCTION)
        mint(port, PRODUCTION, SHOT, TAKE, status=404)
        assert (owned / "replacement").read_bytes() == unrelated
        assert outside.read_bytes() == video
        assert (assets / OTHER / "clip.webm").read_bytes() == video
        if phase == "during":
            assert not stage.exists() and not document.exists()
        else:
            assert json.loads(document.read_bytes()) == marker and parked.stat().st_ino == before
            (owned / "replacement").unlink()
            owned.rmdir()
            parked.rename(owned)
            assert [row["id"] for row in bridge(port, "movie:list", OWNER)] == [OTHER]
            assert not owned.exists() and not document.exists() and not stage.exists()


def verify_render_cancellation(package, room):
    env, movies, _, _, video, _, _ = seed(room)
    generator = "video-endpoint"
    with (endpoint("cancel-download", video, "video/webm") as (held, held_calls, held_posts),
          endpoint("instant", video, "video/webm") as (independent, _, independent_posts),
          running(package, room, env) as (port, process)):
        def bind(url):
            bridge(port, "universes:bindGenerator", OWNER, generator, {"enabled": True, "endpoint": url})

        def render(prompt, **scope):
            order = {"generatorId": generator, "prompt": prompt, **scope}
            return bridge(port, "generators:queue", OWNER, order)["jobs"][0]["id"]

        bind(held)
        scope = {"productionId": PRODUCTION, "shotId": SHOT}
        active = render("This production is rendering", **scope)
        wait_for_stage(process.pid, movies)
        assert held_calls[-1] == ("GET", CONTENT_PATH)
        queued = render("This production is waiting", **scope)
        bind(independent)
        unrelated = render("Independent one-off")
        assert [row["id"] for row in bridge(port, "movie:remove", OWNER, PRODUCTION)] == [OTHER]
        settled(port, active, "cancelled")
        settled(port, queued, "cancelled")
        settled(port, unrelated, "done")
        assert [row["prompt"] for row in held_posts] == ["This production is rendering"]
        assert [row["prompt"] for row in independent_posts] == ["Independent one-off"]
        assert not (movies / "assets" / PRODUCTION).exists()


if __name__ == "__main__":
    parser = ArgumentParser(description=__doc__)
    parser.add_argument("--package", type=Path, required=True)
    parser.add_argument("--baseline", action="store_true")
    options = parser.parse_args()
    with TemporaryDirectory(prefix="am-movie-production-deletion-") as folder:
        room = Path(folder)
        package = options.package.resolve(strict=True)
        verify(package, private_dir(room / "normal"), options.baseline)
        if not options.baseline:
            source, probe = room / "stop.c", room / "stop.so"
            source.write_text(STOP_AT_SELECTOR.replace("conversations.json", PRODUCTION + ".json") + STOP_DURING_REMOVAL)
            subprocess.run(["cc", "-shared", "-fPIC", "-o", probe, source, "-ldl"], check=True, timeout=20)
            for phase in ("after", "during"):
                verify_interruption(package, private_dir(room / phase), probe, phase)
            verify_render_cancellation(package, private_dir(room / "rendering"))
    print("The baseline rejects deletion as soon as a production owns media." if options.baseline else
          "Movie deletion preserved other media and renders, cancelled its queue, and resumed across interrupted cleanup.")
