#!/usr/bin/env python3
"""Verify scheduled Impulse desktop notifications with private loopback and D-Bus fixtures."""

from argparse import ArgumentParser
from pathlib import Path
from tempfile import TemporaryDirectory
from time import sleep
import json

from agent_tasks import application
from desktop_window_actions import until
from elf_package import bridge
from impulse_manual import OTHER_OWNER, chosen, fixture_package, gate_model, journal
from impulse_schedule import PAGE, TestClock, phase, set_schedule
from movie_media import private_dir, put_private
from movie_workbench import OWNER
from notifications import alerts, notification_bus, notify_event


def set_notifications(port, enabled):
    return bridge(port, "impulse:set-notifications", OWNER, enabled)


def setup(port, url, *, budget=1, speech=2):
    configured = chosen(port, url, budget=budget)
    bridge(port, "impulse:set-settings", OWNER,
           configured | {"tickSeconds": 15, "budget": configured["budget"] | {"speechPerHour": speech}})


def without_activation(port, box, count):
    sleep(0.35)
    assert len(alerts(box)) == count
    assert bridge(port, "notifications:pollActivate", OWNER) is None


def inject_notification_expiry(source, clock, flag):
    patched = clock.patch(source)
    marker = "    value notification-now is nil.std.datetime::monotonic-milliseconds with nothing"
    assert patched.count(marker) == 1
    return patched.replace(
        marker, "    value notification-now is (nil.std.datetime::monotonic-milliseconds with nothing)"
        + f' plus (when (nil.std.io::exists with {json.dumps(str(flag))}) give 30000 otherwise give 0 end when)'
    )


def verify_delivery(package, root, clock, url, seen, reply):
    profile = private_dir(root / "notify-profile")
    with notification_bus(root, journal=profile / "impulse.json") as (bus, env):
        (bus / "hold").touch()
        response = reply(message='A <i>literal notification</i> & more')
        with application(package, root / "notify", profile, extra_env=env) as (port, _):
            bridge(port, "impulse:notifications", status=403)
            bridge(port, "impulse:set-notifications", OTHER_OWNER, True, status=403)
            bridge(port, "impulse:set-notifications", OWNER, True, status=422)
            setup(port, url)
            set_schedule(port, True)
            assert bridge(port, "impulse:notifications", OWNER) is False
            assert set_notifications(port, True) is True
            # The persisted v55 maySpeak flag never supplied this opt-in.
            assert json.loads((profile / "impulse-schedule.json").read_bytes())["notifications"] is True
            clock.set(16000)
            phase(port, "thinking")
            until(lambda: len(seen) == 1, "one scheduled model request")
            assert "Permitted actions: sleep, note, speak" in seen[0][2]["messages"][1]["content"]
            assert not alerts(bus)
            response.set()
            alert, = until(lambda: alerts(bus), "one disposable desktop notification")
            assert alert["title"] == "Antimatter" and alert["silent"] and alert["urgency"] == 0
            assert alert["actions"] == ["default", "Open decision"]
            assert alert["body"] == 'A &lt;i&gt;literal notification&lt;/i&gt; &amp; more'
            at_notify, = (bus / "journal.jsonl").read_text().splitlines()
            staged, = json.loads(at_notify)["journal"]
            assert staged["action"] == "note" and staged["intended"] == "speak"
            assert "notification delivery was not confirmed" in staged["reason"]
            phase(port, "recorded")
            spoken, = journal(profile)
            assert spoken["id"] == staged["id"] and spoken["action"] == "speak" and spoken["reason"] == "Synthetic judgment"
            assert spoken["tokens"] == 12 and not (profile / "tasks.json").exists()
            bridge(port, "impulse:decision", OTHER_OWNER, spoken["id"], status=403)
            assert bridge(port, "impulse:decision", OWNER, spoken["id"])["action"] == "speak"

            notify_event(env, "Click", alert["id"], "default")
            activated = until(lambda: bridge(port, "notifications:pollActivate", OWNER), "saved Impulse activation")
            assert activated == {"impulseId": spoken["id"]}
            assert (root / "notify/exchange/window-present").is_file()
            notify_event(env, "Click", alert["id"], "default")
            without_activation(port, bus, 1)

        clock.set(300000)
        with application(package, root / "notify-restart", profile, extra_env=env) as (port, _):
            assert bridge(port, "impulse:notifications", OWNER) is True
            clock.set(315000)
            assert "Hourly budget spent" in phase(port, "quiet")["reason"]
            without_activation(port, bus, 1)
            assert len(seen) == 1


def verify_revocations(package, root, clock, url, seen, reply, expire):
    separate = private_dir(root / "isolated")
    with notification_bus(separate) as (bus, env):
        scenarios = ("legacy", "manual", "opt-out", "global-off", "foreground", "ownership", "precommit", "spent", "refused", "expired")
        for index, scenario in enumerate(scenarios, 2):
            profile = private_dir(separate / f"profile-{scenario}")
            directory = separate / scenario
            clock.set(1000)
            response = reply()
            if scenario == "spent":
                previous = {"id": "previous-speech", "at": clock.wall - 100000, "action": "speak",
                            "reason": "Already spoke", "deliberated": True}
                put_private(profile / "impulse.json", json.dumps({"version": 1, "journal": [previous]}).encode())
            with application(package, directory, profile, extra_env=env) as (port, _):
                setup(port, url, budget=2 if scenario == "spent" else 1, speech=1)
                set_schedule(port, True)
                if scenario != "legacy":
                    assert set_notifications(port, True) is True
                if scenario == "manual":
                    receipt = bridge(port, "impulse:run-beat", OWNER)
                    assert receipt["phase"] == "pending"
                else:
                    clock.set(16000)
                    phase(port, "thinking")
                until(lambda: len(seen) == index, scenario)
                prompt = seen[-1][2]["messages"][1]["content"]
                if scenario in ("legacy", "manual", "spent"):
                    assert "Permitted actions: sleep, note\n" in prompt
                else:
                    assert "Permitted actions: sleep, note, speak" in prompt
                if scenario == "opt-out":
                    assert set_notifications(port, False) is False
                    assert set_notifications(port, True) is True
                if scenario == "global-off":
                    bridge(port, "notifications:update", {"desktop": False})
                if scenario == "foreground":
                    assert bridge(port, "chat:renderer-ready", OWNER, PAGE)
                    bridge(port, "idle-compaction:activity", OWNER, PAGE, None)
                    phase(port, "paused")
                if scenario == "ownership":
                    put_private(directory / "exchange/window-authority", OTHER_OWNER.encode())
                    bridge(port, "impulse:notifications", OWNER, status=403)
                if scenario == "precommit":
                    prepaid = (profile / "impulse.json").read_bytes()
                    put_private(directory / "exchange/fixture-impulse-owner", OTHER_OWNER.encode())
                if scenario == "expired":
                    expire.touch()
                if scenario == "refused":
                    (bus / "fail").touch()
                response.set()
                if scenario == "precommit":
                    until(lambda: (directory / "exchange/window-authority").read_text() == OTHER_OWNER,
                          "owner rotation before notification staging")
                    phase(port, "waiting", owner=OTHER_OWNER)
                    assert (profile / "impulse.json").read_bytes() == prepaid, journal(profile)
                elif scenario not in ("foreground", "ownership"):
                    if scenario == "manual":
                        until(lambda: bridge(port, "impulse:poll-beat", OWNER, receipt["id"])["phase"] == "recorded",
                              "one-shot completed with notifications enabled")
                    else:
                        phase(port, "recorded")
                    assert journal(profile)[0]["action"] == "note"
                    if scenario == "expired":
                        assert "decision expired" in journal(profile)[0]["reason"]
                    if scenario == "refused":
                        assert "could not be delivered" in journal(profile)[0]["reason"]
                        (bus / "fail").unlink()
                assert not alerts(bus)
                observer = OTHER_OWNER if scenario in ("ownership", "precommit") else OWNER
                assert bridge(port, "notifications:pollActivate", observer) is None


if __name__ == "__main__":
    parser = ArgumentParser(description=__doc__)
    for name in ("package", "compiler", "stdlib", "web"):
        parser.add_argument(f"--{name}", required=True, type=lambda path: Path(path).resolve(strict=True))
    opts = parser.parse_args()
    with TemporaryDirectory(prefix="antimatter-impulse-notify-") as folder:
        room = Path(folder)
        clock = TestClock(room)
        expire = room / "expire-notification"
        source = fixture_package(opts.package, room, opts.compiler, opts.stdlib, opts.web,
                                 transform=lambda code: inject_notification_expiry(code, clock, expire),
                                 precommit_revocation=True)
        with gate_model() as (url, seen, reply):
            verify_delivery(source, room, clock, url, seen, reply)
            verify_revocations(source, room, clock, url, seen, reply, expire)
    print("Scheduled Impulse verified durable low-priority notifications, activation, restart, explicit consent, and cancellation.")
