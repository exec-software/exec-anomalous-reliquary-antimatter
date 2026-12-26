#!/usr/bin/env python3
"""Exercise live manual Agent guidance through the packaged main-window route."""

from argparse import ArgumentParser
import json
from pathlib import Path
import signal
import stat
from tempfile import TemporaryDirectory
from threading import Event

from agent_tasks import add_provider, application, create_agent, dispatch, find_task, provider, transcript, wait_for
from desktop_window_actions import reject, until
from elf_package import bridge
from movie_media import private_dir
from movie_workbench import OWNER


def verify(package, room):
    profile = private_dir(room / "profile")
    state_path = profile / "tasks.json"
    first_note = "Review café 🧪."
    second_note = "Include the second detail."
    crash_note = "This guidance reached the model before the crash."
    cancelled_note = "Still pending when the user stopped the task."
    unconfirmed_note = "Still pending during the crash."

    def guide(port, task, text):
        assert bridge(port, "agents:sendMessage", OWNER, task, text, False) is None

    def owned_state(task):
        return next(row for row in json.loads(state_path.read_text())["tasks"] if row["id"] == task)

    def report(port, task):
        return bridge(port, "agents:session", OWNER, task)

    with provider("guide-fixture") as (endpoint, submitted, releases):
        initial_crash = "Hold through crash"
        initial_cancel = "Hold before cancelling"
        releases[initial_cancel] = Event()
        releases[crash_note] = Event()
        with application(package, room / "first", profile) as (port, process):
            source = add_provider(port, "guide-source", "guide-fixture", endpoint)
            create_agent(port, "manual-guide", provider=source, model="guide-fixture")
            active = dispatch(port, "manual-guide", "Hold first")
            assert wait_for(port, active, "running")["canGuide"] is True
            until(lambda: transcript(port, active) == "guide-fixture started. ", "first model response held")
            assert [row["content"] for row in submitted[0]["messages"] if row["role"] == "user"] == ["Hold first"]
            reject(port, "agents:sendMessage", 403, "f" * 48, active, first_note, False)
            reject(port, "agents:sendMessage", 422, OWNER, "another-task", first_note, False)
            reject(port, "agents:sendMessage", 422, OWNER, active, "  \n ", False)
            reject(port, "agents:sendMessage", 422, OWNER, active, "🧪" * 6001, False)
            reject(port, "agents:sendMessage", 422, OWNER, active, first_note, True)
            guide(port, active, f"  {first_note}  ")
            guide(port, active, second_note)
            assert len(submitted) == 1 and "deliveredGuidance" not in owned_state(active)
            releases["Hold first"].set()
            outcome = wait_for(port, active, "done")
            assert outcome["summary"] == "2 rounds, 0 tool calls" and not outcome.get("canGuide")
            assert "deliveredGuidance" not in outcome and "guidanceRounds" not in outcome
            assert len(submitted) == 2 and "tools" not in submitted[1]
            assert submitted[1]["messages"][1:] == [
                {"role": "user", "content": "Hold first"},
                {"role": "assistant", "content": "guide-fixture started. Synthetic report."},
                {"role": "user", "content": first_note + "\n\n" + second_note},
            ]
            normal_report = report(port, active)
            assert normal_report["markdown"].count(first_note) == 1
            assert normal_report["markdown"].count(second_note) == 1
            assert normal_report["markdown"].index(first_note) < normal_report["markdown"].index(second_note)
            assert normal_report["transcript"]["content"] == "guide-fixture started. Synthetic report.\n\nguide-fixture started. Synthetic report."
            reject(port, "agents:sendMessage", 422, OWNER, active, "Too late", False)

            cancelled = dispatch(port, "manual-guide", initial_cancel)
            until(lambda: transcript(port, cancelled).startswith("guide-fixture started"), "cancellable response held")
            guide(port, cancelled, cancelled_note)
            bridge(port, "agents:cancelTask", OWNER, cancelled)
            wait_for(port, cancelled, "cancelled")
            releases[initial_cancel].set()
            cancelled_report = report(port, cancelled)
            assert cancelled_note not in cancelled_report["markdown"] and len(submitted) == 3

            interrupted = dispatch(port, "manual-guide", initial_crash)
            until(lambda: transcript(port, interrupted).startswith("guide-fixture started"), "crash response held")
            guide(port, interrupted, crash_note)
            releases[initial_crash].set()
            until(lambda: len(submitted) == 5 and owned_state(interrupted).get("deliveredGuidance") == crash_note,
                  "delivered guidance checkpointed while continuation is held")
            guide(port, interrupted, unconfirmed_note)
            process.kill()
            assert process.wait(timeout=6) == -signal.SIGKILL
        releases[crash_note].set()

        with application(package, room / "reopened", profile) as (port, _):
            assert report(port, active) == normal_report
            assert report(port, cancelled) == cancelled_report
            row = wait_for(port, interrupted, "failed")
            assert "stopped during" in row["error"] and "deliveredGuidance" not in row
            interrupted_report = report(port, interrupted)["markdown"]
            assert crash_note in interrupted_report and unconfirmed_note not in interrupted_report
            reject(port, "agents:sendMessage", 422, OWNER, interrupted, "Still too late", False)
            assert len(submitted) == 5
        assert stat.S_IMODE(state_path.stat().st_mode) == 0o600
        assert unconfirmed_note not in state_path.read_text()


def verify_hosted(package, room):
    certificates = private_dir(room / "certificates")
    profile = private_dir(room / "profile")
    model = "hosted-guidance-fixture"
    key = "synthetic-hosted-guidance-session-key"
    first = "Hold first"
    follow_up = "Keep the original brief and add the new detail."
    with provider(model, certificates=certificates, authorization=f"Bearer {key}") as (endpoint, requests, releases):
        with application(package, room / "first", profile,
                         extra_env={"ANTIMATTER_CA_FILE": str(certificates / "root.pem")}) as (port, _):
            source = bridge(port, "providers:add", {
                "id": "hosted-guidance", "name": "Hosted guidance", "baseUrl": endpoint, "apiKey": key,
                "kind": "openai-compatible", "protocol": "openai-chat", "models": [{"id": model, "name": model}],
            })
            assert source["credentialConfigured"] and "apiKey" not in source
            create_agent(port, "hosted-guide", provider=source["id"], model=model)
            task = dispatch(port, "hosted-guide", first)
            until(lambda: transcript(port, task) == f"{model} started. ", "held hosted Agent reply")
            running = wait_for(port, task, "running")
            assert running.get("canGuide") is True, running
            reject(port, "agents:sendMessage", 403, "f" * 48, task, follow_up, False)
            assert bridge(port, "agents:sendMessage", OWNER, task, follow_up, False) is None
            assert len(requests) == 1
            releases[first].set()
            finished = wait_for(port, task, "done")
            assert finished["summary"] == "2 rounds, 0 tool calls" and not finished.get("canGuide")
            assert len(requests) == 2 and "tools" not in requests[1]
            assert requests[1]["messages"][-3:] == [
                {"role": "user", "content": first},
                {"role": "assistant", "content": f"{model} started. Synthetic report."},
                {"role": "user", "content": follow_up},
            ]
            report = bridge(port, "agents:session", OWNER, task)
            assert report["markdown"].count(follow_up) == 1 and key not in json.dumps(report)
            assert key not in (profile / "tasks.json").read_text()
            reject(port, "agents:sendMessage", 422, OWNER, task, "This run finished", False)


def main():
    parser = ArgumentParser(description=__doc__)
    parser.add_argument("--package", type=lambda value: Path(value).resolve(strict=True), required=True)
    parser.add_argument("--hosted-only", action="store_true")
    args = parser.parse_args()
    with TemporaryDirectory(prefix="antimatter-agent-guidance-") as folder:
        root = Path(folder)
        if not args.hosted_only:
            verify(args.package, private_dir(root / "loopback"))
            print("Packaged Agent guidance preserved order and scoped it to live manual tasks. Delivered notes reopened and pending notes were discarded on Stop and crash.")
        verify_hosted(args.package, private_dir(root / "hosted"))
        print("Packaged manual Agent guidance reached the original hosted model over verified TLS and appeared in the saved report.")


if __name__ == "__main__":
    main()
