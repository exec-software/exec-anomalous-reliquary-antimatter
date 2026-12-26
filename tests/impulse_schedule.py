#!/usr/bin/env python3
"""Verify scheduled Impulse with a synthetic clock, private profiles and a loopback model."""

from argparse import ArgumentParser
from pathlib import Path
from tempfile import TemporaryDirectory
from threading import Event
import json
import stat
import time

from agent_tasks import add_provider, application
from chat_partial_recovery import Run, provider as chat_provider
from desktop_window_actions import until
from elf_package import bridge
from impulse_manual import OTHER_OWNER, MODEL, chosen, fixture_package, gate_model, journal
from local_chat import MODEL as CHAT_MODEL, add_source
from movie_media import private_dir, put_private
from movie_workbench import OWNER
from workspace_bridge import create_threads

PAGE = "fixture-impulse-native-page"
CHARGED = "Deliberation interrupted before a decision was saved."


class TestClock:
    def __init__(self, room):
        self.room = private_dir(room / "clock")
        self.wall = time.time_ns() // 1_000_000
        self.set(1000)

    def set(self, elapsed):
        candidate = self.room / "next"
        put_private(candidate, str(elapsed).encode())
        candidate.replace(self.room / "elapsed")

    def patch(self, source):
        header = "impulse-schedule-clock returns number begin paragraph\n"
        production = header + "    give nil.std.datetime::monotonic-milliseconds with nothing\nend paragraph"
        mock = (
            header + f'    value elapsed is (read-bounded-state with {json.dumps(str(self.room))}, "elapsed", "0", 20).unwrap-or with "0"\n'
            '    give (Convert.try-to-i64 with elapsed).unwrap-or with 0\nend paragraph'
        )
        assert source.count(production) == 1
        wall = "services.vitals, services.application-port, foreground, (nil.std.datetime::now with nothing),"
        assert source.count(wall) == 1
        return source.replace(production, mock).replace(
            wall, f"services.vitals, services.application-port, foreground, ({self.wall} plus (impulse-schedule-clock with nothing)),"
        )


def schedule(port, owner=OWNER):
    return bridge(port, "impulse:schedule", owner)


def set_schedule(port, requested):
    return bridge(port, "impulse:set-schedule", OWNER, requested)


def phase(port, expected, *, owner=OWNER):
    def ready():
        state = schedule(port, owner)
        return state if state["phase"] == expected else None

    return until(ready, f"Impulse schedule {expected}")


def no_new_work(port, seen, count, *, expect):
    # Two ordinary server pump intervals after advancing the synthetic clock.
    for _ in range(3):
        assert schedule(port)["phase"] == expect
        assert len(seen) == count
        time.sleep(0.075)


def verify_authority_and_timing(stock, seeded, root, clock, url, requests, reply):
    profile = private_dir(root / "profile")
    consent = profile / "impulse-schedule.json"
    with application(stock, root / "stock", profile) as (port, _):
        bridge(port, "impulse:schedule", status=403)
        bridge(port, "impulse:schedule", OTHER_OWNER, status=403)
        bridge(port, "impulse:set-schedule", OTHER_OWNER, True, status=403)
        bridge(port, "impulse:set-schedule", OWNER, "true", status=400)
        bridge(port, "impulse:set-schedule", OWNER, True, status=422)
        configured = chosen(port, url)
        configured = bridge(port, "impulse:set-settings", OWNER, configured | {"tickSeconds": 15})
        assert schedule(port) == {"enabled": False, "phase": "off", "reason": ""}
        assert not consent.exists()

    released = reply()
    first = root / "first"
    with application(seeded, first, profile) as (port, _):
        clock.set(100000)
        no_new_work(port, requests, 0, expect="off")
        assert not (profile / "impulse.json").exists()
        assert set_schedule(port, True) == {"enabled": True, "phase": "waiting", "reason": ""}
        opened = json.loads(consent.read_bytes())
        assert opened.keys() == {"version", "source"} and opened["version"] == 1 and len(opened["source"]) == 64
        assert stat.S_IMODE(consent.stat().st_mode) == 0o600
        assert bridge(port, "chat:renderer-ready", OWNER, PAGE)
        clock.set(114999)
        bridge(port, "idle-compaction:activity", OWNER, PAGE, None)
        no_new_work(port, requests, 0, expect="waiting")
        clock.set(115000)
        assert phase(port, "paused")["reason"] == "Paused for foreground activity."
        assert not requests
        # The same native authority survives the minimized window and the idle grace expires.
        put_private(first / "exchange/window-state", b'{"customChrome":true,"minimized":true}')
        assert bridge(port, "desktop:window-state", OWNER)["minimized"] is True
        clock.set(145000)
        phase(port, "thinking")
        until(lambda: len(requests) == 1, "first scheduled loopback request")
        route, authorization, payload = requests[0]
        assert route == "/v1/chat/completions" and authorization is None
        assert payload["model"] == MODEL and "Permitted actions: sleep, note" in payload["messages"][1]["content"]
        assert payload["max_tokens"] == 256 and "tools" not in payload
        reserved, = journal(profile)
        assert reserved["reason"] == CHARGED
        assert set_schedule(port, True)["phase"] == "thinking"
        bridge(port, "impulse:run-beat", OWNER, status=409)
        clock.set(220000)
        no_new_work(port, requests, 1, expect="thinking")
        released.set()
        phase(port, "recorded")
        recorded, = journal(profile)
        assert recorded["id"] == reserved["id"] and recorded["action"] == "note" and recorded["intended"] == "speak"
        assert not (profile / "tasks.json").exists()

        # The next interval starts at completion. Manual beats share the budget and their receipt remains available.
        manual = bridge(port, "impulse:run-beat", OWNER)
        assert manual["phase"] == "quiet" and "Hourly budget spent (1/1)" in manual["reason"]
        clock.set(234999)
        no_new_work(port, requests, 1, expect="recorded")
        clock.set(235000)
        assert "Hourly budget spent (1/1)" in phase(port, "quiet")["reason"]
        assert bridge(port, "impulse:poll-beat", OWNER, manual["id"]) == manual
        assert len(requests) == 1 and journal(profile) == [recorded]

    # Crossing the old elapsed deadline during shutdown cannot replay missed beats. Authority rotation
    # also begins a new full interval.
    clock.set(450000)
    restarted = root / "restarted"
    with application(seeded, restarted, profile) as (port, _):
        assert bridge(port, "impulse:settings", OWNER) == configured
        no_new_work(port, requests, 1, expect="waiting")
        clock.set(464999)
        no_new_work(port, requests, 1, expect="waiting")
        put_private(restarted / "exchange/window-authority", OTHER_OWNER.encode())
        bridge(port, "impulse:schedule", OWNER, status=403)
        clock.set(465000)
        phase(port, "waiting", owner=OTHER_OWNER)
        clock.set(480000)
        assert "Hourly budget spent (1/1)" in phase(port, "quiet", owner=OTHER_OWNER)["reason"]
        assert len(requests) == 1
        assert bridge(port, "impulse:set-schedule", OTHER_OWNER, False)["phase"] == "off"
        assert not json.loads(consent.read_bytes())["source"]

    clock.set(700000)
    with application(seeded, root / "restart-off", profile) as (port, _):
        no_new_work(port, requests, 1, expect="off")
        assert journal(profile) == [recorded]


def verify_stop_and_backoff(seeded, root, clock, url, requests, reply):
    profile = private_dir(root / "retry-profile")
    bad = reply(unsolicited=True)
    bad.set()
    waiting = reply("act")
    clock.set(1000)
    with application(seeded, root / "retry", profile) as (port, _):
        original = chosen(port, url, budget=8)
        # An interval greater than the v55 deliberation gap lets the next attempt reach the provider.
        assert bridge(port, "impulse:set-settings", OWNER, original | {"tickSeconds": 120})["tickSeconds"] == 120
        set_schedule(port, True)
        clock.set(121000)
        assert "local model" in phase(port, "retry")["reason"]
        assert len(requests) == 2
        assert journal(profile)[0]["action"] == "sleep"

        clock.set(360999)
        no_new_work(port, requests, 2, expect="retry")
        clock.set(361000)
        phase(port, "thinking")
        until(lambda: len(requests) == 3, "retry after bounded delay")
        charged = journal(profile)[0]
        assert charged["reason"] == CHARGED
        assert set_schedule(port, False) == {"enabled": False, "phase": "off", "reason": ""}
        waiting.set()
        clock.set(500000)
        no_new_work(port, requests, 3, expect="off")
        assert journal(profile)[0] == charged

        set_schedule(port, True)
        assert bridge(port, "impulse:set-settings", OWNER, original | {"enabled": False})["enabled"] is False
        assert schedule(port)["enabled"] is False
        bridge(port, "impulse:set-settings", OWNER, original)
        clock.set(600000)
        no_new_work(port, requests, 3, expect="off")

        set_schedule(port, True)
        bridge(port, "impulse:set-settings", OWNER, original | {"gateModel": None})
        bridge(port, "impulse:set-settings", OWNER, original)
        clock.set(700000)
        no_new_work(port, requests, 3, expect="off")

        set_schedule(port, True)
        bridge(port, "providers:delete", original["gateProvider"])
        clock.set(701001)
        assert "source or model changed" in phase(port, "off")["reason"]
        assert len(requests) == 3


def verify_foreground_and_crash(seeded, root, clock, url, requests, reply):
    foreground = private_dir(root / "foreground-profile")
    held = reply()
    clock.set(1000)
    with application(seeded, root / "foreground", foreground) as (port, _):
        configured = chosen(port, url)
        bridge(port, "impulse:set-settings", OWNER, configured | {"tickSeconds": 15})
        set_schedule(port, True)
        assert bridge(port, "chat:renderer-ready", OWNER, PAGE)
        clock.set(16000)
        until(lambda: len(requests) == 4, "pending scheduled request before foreground activity")
        charged, = journal(foreground)
        bridge(port, "idle-compaction:activity", OWNER, PAGE, None)
        phase(port, "paused")
        held.set()
        clock.set(47000)
        assert "Hourly budget spent (1/1)" in phase(port, "quiet")["reason"]
        assert len(requests) == 4 and journal(foreground) == [charged] and charged["reason"] == CHARGED

    crashed = private_dir(root / "crash-profile")
    held = reply()
    clock.set(1000)
    with application(seeded, root / "crash", crashed) as (port, process):
        configured = chosen(port, url)
        bridge(port, "impulse:set-settings", OWNER, configured | {"tickSeconds": 15})
        set_schedule(port, True)
        clock.set(16000)
        until(lambda: len(requests) == 5, "pending scheduled request before process exit")
        charged, = journal(crashed)
        process.kill()
        assert process.wait(timeout=5) != 0
    held.set()
    clock.set(200000)
    with application(seeded, root / "crash-restart", crashed) as (port, _):
        no_new_work(port, requests, 5, expect="waiting")
        clock.set(215000)
        assert "Hourly budget spent (1/1)" in phase(port, "quiet")["reason"]
        assert len(requests) == 5 and journal(crashed) == [charged] and charged["reason"] == CHARGED


def verify(seed, stock, root, clock):
    with gate_model() as (url, requests, reply):
        verify_authority_and_timing(stock, seed, root, clock, url, requests, reply)
        verify_stop_and_backoff(seed, root, clock, url, requests, reply)
        verify_foreground_and_crash(seed, root, clock, url, requests, reply)


def verify_preemption(seed, root, clock):
    profile = private_dir(root / "preemption-profile")
    clock.set(1000)
    with gate_model() as (gate_url, seen, reply), chat_provider() as (chat_url, plans, chats), \
            application(seed, root / "preemption", profile) as (port, _):
        first_closed, second_closed, third_closed = Event(), Event(), Event()
        first = reply("speak", closed=first_closed)
        second = reply("act", closed=second_closed)
        third = reply("note", closed=third_closed)
        finished = reply("note")
        configured = chosen(port, gate_url, budget=4) | {"tickSeconds": 15}
        bridge(port, "impulse:set-settings", OWNER, configured)
        chat = add_source(port, chat_url, CHAT_MODEL)
        alias = "gate-same-origin-alias"
        add_provider(port, alias, MODEL, gate_url.removesuffix("/v1"))
        bridge(port, "model:set", alias, MODEL)
        set_schedule(port, True)
        assert bridge(port, "chat:renderer-ready", OWNER, PAGE)
        create_threads(port, "primary")

        clock.set(16000)
        assert "different endpoint" in phase(port, "paused")["reason"]
        no_new_work(port, seen, 0, expect="paused")
        assert not (profile / "impulse.json").exists()
        bridge(port, "model:set", chat["id"], CHAT_MODEL)
        clock.set(21000)
        phase(port, "thinking")
        until(lambda: len(seen) == 1, "first independent gate request")
        charged = (profile / "impulse.json").read_bytes()

        # Sending from the current desktop page preempts the gate directly,
        # even before the renderer sends its separate activity notification.
        contact = "Synthetic foreground Chat has priority"
        release_chat = Event()
        plans[contact] = (release_chat, "complete")
        turn = Run(port, chat, PAGE, contact, "impulse-native-contact")
        assert schedule(port)["phase"] == "paused"
        assert first_closed.wait(5) and not first.is_set()
        turn.partial()
        assert len(chats) == 1
        first.set()
        assert (profile / "impulse.json").read_bytes() == charged
        clock.set(51000)
        no_new_work(port, seen, 1, expect="paused")
        release_chat.set()
        turn.done("complete")

        clock.set(111000)
        phase(port, "thinking")
        until(lambda: len(seen) == 2, "next gate request after Chat")
        assert bridge(port, "impulse:set-settings", OWNER, configured) == configured
        assert schedule(port)["phase"] == "thinking"
        edited = configured | {"tickSeconds": 120}
        charged = (profile / "impulse.json").read_bytes()
        assert bridge(port, "impulse:set-settings", OWNER, edited) == edited
        assert schedule(port)["phase"] == "waiting"
        assert second_closed.wait(5) and not second.is_set()
        second.set()
        clock.set(230999)
        no_new_work(port, seen, 2, expect="waiting")
        assert (profile / "impulse.json").read_bytes() == charged

        clock.set(231000)
        phase(port, "thinking")
        until(lambda: len(seen) == 3, "request on the edited full interval")
        charged = (profile / "impulse.json").read_bytes()
        bridge(port, "model:set", alias, MODEL)
        assert "different endpoint" in phase(port, "paused")["reason"]
        assert third_closed.wait(5) and not third.is_set()
        third.set()
        assert (profile / "impulse.json").read_bytes() == charged
        assert not (profile / "tasks.json").exists()

        bridge(port, "model:set", chat["id"], CHAT_MODEL)
        # Beyond the deliberation gap, the same saved grant can run again.
        clock.set(321000)
        phase(port, "thinking")
        until(lambda: len(seen) == 4, "resumed independent gate request")
        finished.set()
        phase(port, "recorded")
        entries = journal(profile)
        assert len(entries) == 4 and entries[0]["reason"] == "Synthetic judgment"
        assert all(entry["reason"] == CHARGED for entry in entries[1:])


if __name__ == "__main__":
    parser = ArgumentParser(description=__doc__)
    for name in ("package", "compiler", "stdlib", "web"):
        parser.add_argument(f"--{name}", required=True, type=lambda path: Path(path).resolve(strict=True))
    opts = parser.parse_args()
    with TemporaryDirectory(prefix="antimatter-impulse-schedule-") as folder:
        room = Path(folder)
        clock = TestClock(room)
        seeded = fixture_package(opts.package, room, opts.compiler, opts.stdlib, opts.web, transform=clock.patch)
        verify(seeded, opts.package, room, clock)
        verify_preemption(seeded, room, clock)
    print("Scheduled Impulse verified native opt-in, foreground and settings preemption, dedicated endpoints, restart timing, and accounting.")
