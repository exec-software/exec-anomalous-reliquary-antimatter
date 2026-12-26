#!/usr/bin/env python3
"""Verify native scheduled alerts using a private notification bus and model."""

from argparse import ArgumentParser
from pathlib import Path
from tempfile import TemporaryDirectory
from time import sleep

from agent_schedules import MINUTE, START, PrivateClock, once
from agent_tasks import application, add_provider, create_agent, provider, transcript, wait_for
from desktop_window_actions import reject, until
from elf_package import bridge
from movie_workbench import OWNER
from notifications import alerts, notification_bus, notify_event


def verify(package, root):
    clock = PrivateClock(root / "clock")
    profile = root / "profile"
    profile.mkdir(mode=0o700)
    with (provider("primary-fixture", optional_progress=True) as (origin, _, release),
          notification_bus(root) as (bus, environment)):
        (bus / "hold").touch()
        stamp = START
        with application(package, root / "server", profile, extra_env=clock.env | environment) as (port, _):
            source = add_provider(port, "notice-source", "primary-fixture", origin)
            create_agent(port, "notice-agent", provider=source, model="primary-fixture")
            baseline = {"agentId": "notice-agent", "prompt": "Fixture", "source": "schedule", "spec": once(stamp + MINUTE)}
            for mode in ("custom", True):
                reject(port, "agents:dispatch", 422, OWNER, baseline | {"notify": mode}, None)
            reject(port, "notifications:pollActivate", 403, "_" * 48)

            def schedule(prompt, policy="never", *, title=None):
                nonlocal stamp
                stamp += MINUTE
                return bridge(port, "agents:dispatch", OWNER, {
                    "agentId": "notice-agent", "prompt": prompt, "title": title or prompt, "source": "schedule",
                    "spec": once(stamp), "notify": policy,
                }, None)

            def deliver(count):
                return until(lambda: seen if len(seen := alerts(bus)) == count else None, f"{count} synthetic notifications", timeout=4)[-1]

            def quiet(count):
                sleep(0.35)
                assert len(alerts(bus)) == count
                assert bridge(port, "notifications:pollActivate", OWNER) is None

            suppressed = schedule("Never on success")
            clock.move(stamp)
            assert not wait_for(port, suppressed["id"], "done")["runs"][0]["notable"]
            quiet(0)

            completed = schedule("PRIVATE_SYNTHETIC_PROMPT", "always")
            assert completed["notify"] == "always"
            clock.move(stamp)
            row = wait_for(port, completed["id"], "done")
            assert row["runs"][0]["notable"]
            report_id = row["runs"][0]["carbonId"]
            assert "Synthetic report." in bridge(port, "agents:runTranscript", OWNER, report_id)["markdown"]
            shown = deliver(1)
            assert shown["title"] == "Scheduled Agent", shown
            assert shown["body"] == "The scheduled Agent task completed."
            assert shown["actions"] == ["default", "Open task"] and shown["silent"] and shown["urgency"] == 1
            assert shown["expires"] == 90000 and shown["app"] == "Antimatter"
            assert "PRIVATE_SYNTHETIC_PROMPT" not in str(shown) and report_id not in str(shown)
            notify_event(environment, "Click", shown["id"], "default")
            activated = until(lambda: bridge(port, "notifications:pollActivate", OWNER), "the Scheduled action", timeout=4)
            assert activated == {"taskId": completed["id"]}
            presentation = root / "server/exchange/window-present"
            assert presentation.is_file()
            assert bridge(port, "notifications:pollActivate", OWNER) is None

            failed = schedule("Unsolicited tool", "always", title="Failed scheduled fixture")
            clock.move(stamp)
            row = wait_for(port, failed["id"], "failed")
            assert "tool call" in row["error"].lower() and row["runs"][0]["notable"]
            shown = deliver(2)
            assert shown["body"] == "The scheduled Agent task failed." and shown["silent"]
            assert row["error"] not in shown["body"]
            remembered = presentation.read_bytes()
            bridge(port, "agents:removeTask", OWNER, failed["id"])
            notify_event(environment, "Click", shown["id"], "default")
            quiet(2)
            assert presentation.read_bytes() == remembered

            never_failed = schedule("Unsolicited tool", title="Never on failure")
            clock.move(stamp)
            wait_for(port, never_failed["id"], "failed")
            quiet(2)

            bridge(port, "notifications:update", {"desktop": False})
            disabled = schedule("Desktop disabled", "always")
            clock.move(stamp)
            wait_for(port, disabled["id"], "done")
            quiet(2)
            bridge(port, "notifications:update", {"desktop": True})

            edited = schedule("Edit the alert policy")
            reject(port, "agents:reschedule", 422, OWNER, edited["id"], {"notify": "custom"})
            updated = bridge(port, "agents:reschedule", OWNER, edited["id"], {"notify": "always"})
            assert updated["notify"] == "always" and updated["dueAt"] == edited["dueAt"]
            clock.move(stamp)
            wait_for(port, edited["id"], "done")
            deliver(3)

            cancelled = schedule("Hold first", "always")
            clock.move(stamp)
            until(lambda: transcript(port, cancelled["id"]).startswith("primary-fixture started"), "active scheduled response")
            bridge(port, "agents:cancelTask", OWNER, cancelled["id"])
            release["Hold first"].set()
            quiet(3)

        with application(package, root / "restarted", profile, extra_env=clock.env | environment) as (port, _):
            quiet(3)
            row = wait_for(port, completed["id"], "done")
            assert bridge(port, "agents:runTranscript", OWNER, row["runs"][0]["carbonId"])["markdown"]


if __name__ == "__main__":
    parser = ArgumentParser(description=__doc__)
    parser.add_argument("--package", type=Path, required=True)
    options = parser.parse_args()
    with TemporaryDirectory(prefix="antimatter-agent-notice-") as scratch:
        verify(options.package.resolve(strict=True), Path(scratch))
    print("Private native D-Bus verified scheduled success/failure alerts, Never, global off, cancellation, durable reports, click scope and restart.")
