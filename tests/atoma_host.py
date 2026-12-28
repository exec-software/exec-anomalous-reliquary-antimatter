#!/usr/bin/env python3
"""Qualify the Linux Atoma Host launcher with a disposable paired phone and keyring."""

from argparse import ArgumentParser
from contextlib import contextmanager
from pathlib import Path
from tempfile import TemporaryDirectory
import json
import os
import signal
import socket
import subprocess
import sys
import time

from agent_schedules import once, order
from agent_tasks import add_provider, create_agent, provider
from assistant_setup import BOUNDARY
from chat_partial_recovery import stored_thread
from chat_steering import Reply, fixture as model_fixture
from desktop_window_actions import authority, until
from elf_package import HOST, bridge, launch, packaged_server, private_env, require_port_closed, unused_port
from image_preview import choose
from keyring import keyring_daemon
from local_chat import MODEL, add_source
from movie_media import private_dir, put_private
from movie_workbench import OWNER
from remote_readonly import pair
from remote_tls_host import authenticate_events, closed, network, wait_running
from workspace_bridge import create_threads


READY = b"[atoma-host] Ready"
ASSISTANT = {"name": "Nova", "personality": "Private host style fixture."}
THREAD = "paired-atoma-conversation"
PROMPT = "Resume this conversation from my phone."
ANSWER = "Paired conversation resumed."
SCHEDULE = "Host scheduled check"
IDENTITY = (
    'Your name is "Nova". You are the user\'s main assistant in Antimatter.\n'
    "The user has chosen this personality and working style for you:\n" + ASSISTANT["personality"] + "\n" + BOUNDARY
)


def output(log):
    # Read without seeking the launcher's shared output descriptor.
    return os.pread(log.fileno(), 65536, 0)


def reject(bundle, root, env, reason):
    with launch([bundle / "antimatter", "--atoma-host"], root, env) as (process, log):
        status = process.wait(timeout=65)
        report = output(log)
        assert status > 0 and READY not in report, (reason, status)
        assert reason in report.lower(), f"Missing failure diagnostic for {reason!r}"


def provision(bundle, root, env, tls, endpoint, scheduled_url):
    exchange = private_dir(root / "pairing")
    put_private(exchange / "window-authority", OWNER.encode())
    put_private(exchange / "remote-pairing-window", b"f" * 48)
    fixture = env | {"ANTIMATTER_FOLDER_EXCHANGE": str(exchange)}
    with packaged_server(bundle, root, fixture, use_fixture_exchange=True) as port:
        assert bridge(port, "setup:assistant", ASSISTANT)["assistant"] == ASSISTANT
        bridge(port, "setup:complete")
        source = add_source(port, endpoint, MODEL, kind="openai-compatible")
        create_threads(port, THREAD)
        choose(port, exchange, THREAD, private_dir(root / "Confirmed workspace"))
        state = bridge(port, "remote:state", OWNER)
        assert not state["enabled"] and not state["running"]
        bridge(port, "remote:configure", OWNER, {"address": HOST, "port": tls, "enabled": True})
        running = wait_running(lambda: bridge(port, "remote:state", OWNER))
        pin = running["certificatePin"]
        device = pair(port, tls, pin, exchange, ["chat"])
        authenticate_events(tls, pin, device)
        source_id = add_provider(port, "scheduled-source", "primary-fixture", scheduled_url)
        create_agent(port, "scheduled-agent", provider=source_id, model="primary-fixture")
        # Persist the job before quitting the desktop. Only a ready host may run it.
        order(port, SCHEDULE, once(time.time_ns() // 1_000_000 + 5000))
    require_port_closed(tls)
    return fixture, pin, device, {"providerId": source["id"], "modelId": MODEL}


def check_phone(tls, pin, device):
    network(tls, "GET", "/v1/bootstrap", pin=pin, status=401)
    state = network(tls, "GET", "/v1/bootstrap", pin=pin, fields={"Authorization": "Bearer " + device})
    assert state["capabilities"] == ["chat"]
    assert state["assistant"] == {"name": ASSISTANT["name"]}
    assert state["selectedThread"]["id"] == THREAD
    encoded = json.dumps(state)
    assert ASSISTANT["personality"] not in encoded and '"personality"' not in encoded
    assert device not in encoded
    authenticate_events(tls, pin, device)
    return state


def check_transcript(thread):
    assert thread["id"] == THREAD
    assert [(row["id"], row["role"], row["content"]) for row in thread["messages"]] == [
        ("phone-user", "user", PROMPT), ("phone-answer", "assistant", ANSWER),
    ]
    assert ASSISTANT["personality"] not in json.dumps(thread)


def send_turn(tls, pin, device, state, model, seen):
    headers = {"Authorization": "Bearer " + device}
    thread, = state["conversations"]
    assert thread["id"] == THREAD and not state["selectedThread"]["messages"]
    command = {
        "protocolVersion": 1, "workspaceId": state["workspace"]["id"], "projectId": thread["projectId"],
        "commandId": "phone-start", "kind": "turn.start", "expectedThreadRevision": thread["revision"],
        "payload": {
            "threadId": THREAD, "requestId": "phone-request", "userMessageId": "phone-user",
            "responseMessageId": "phone-answer", "model": model, "content": PROMPT,
            "attachmentIds": [], "accessMode": "read",
        },
    }
    accepted = network(tls, "POST", "/v1/commands", pin=pin, fields=headers, body=command, status=202)
    assert accepted["receipt"]["requestId"] == "phone-request" and accepted["outcome"]["state"] == "applied"
    cursor = state["cursor"]
    deltas = []
    for _ in range(8):
        page = authenticate_events(tls, pin, device, epoch=cursor["epoch"], after=cursor["sequence"], wait=2500)
        cursor = page["cursor"]
        assert ASSISTANT["personality"] not in json.dumps(page)
        events = [row["event"] for row in page["events"]]
        for event in events:
            if event["kind"] == "text.delta":
                delta = event["payload"]
                assert delta["requestId"] == "phone-request" and delta["responseMessageId"] == "phone-answer"
                deltas.append(delta["content"])
        assert not any(event["kind"] == "turn.failed" for event in events)
        if any(event["kind"] == "turn.finished" and event["payload"]["finishReason"] == "finished" for event in events):
            break
    else:
        raise AssertionError("The paired turn never finished")
    assert "".join(deltas) == ANSWER
    check_transcript(network(tls, "GET", "/v1/threads/" + THREAD, pin=pin, fields=headers))
    assert set(seen) == {PROMPT}
    request, = seen[PROMPT]
    assert request["model"] == MODEL, request["model"]
    system, user = request["messages"]
    assert user == {"role": "user", "content": PROMPT}
    # The host appends its steering and workspace instructions after identity.
    assert system["role"] == "system" and system["content"].partition("\n\n")[0] == IDENTITY
    assert system["content"].count('Your name is "Nova".') == 1
    assert json.dumps(request).count(ASSISTANT["personality"]) == 1


@contextmanager
def headless_host(bundle, root, env, tls, device):
    # Leave the ordinary profile selection to the launcher. Reserve the local
    # HTTP port without listening so any attempt to start a browser bridge fails.
    with socket.socket() as reserved:
        reserved.bind((HOST, 0))
        http = reserved.getsockname()[1]
        headless = env | {"ANTIMATTER_PORT": str(http)}
        with launch([bundle / "antimatter", "--atoma-host"], root, headless) as (process, log):
            def ready():
                assert process.poll() is None, "Atoma Host exited before readiness"
                return READY in output(log)

            until(ready, "Atoma Host readiness", timeout=70)
            closed(http)
            assert authority(Path(env["TMPDIR"])) is None
            yield
            assert device.encode() not in output(log) and ASSISTANT["personality"].encode() not in output(log)
            process.terminate()
            assert process.wait(timeout=15) in (0, -signal.SIGTERM, 128 + signal.SIGTERM)
            # Check before launch() performs its process-group cleanup.
            require_port_closed(tls)
            closed(http)


def check_schedule(profile, calls):
    def completed():
        rows = json.loads((profile / "tasks.json").read_bytes())["tasks"]
        return next((row for row in rows if row["state"] == "done" and row["title"] == SCHEDULE), None)

    task = until(completed, "one-shot host task", timeout=20)
    run, = task["runs"]
    assert task["dueAt"] is None and run["ok"]
    request, = calls
    assert request["messages"][-1]["content"] == SCHEDULE
    assert ASSISTANT["personality"] not in json.dumps(request)
    report = profile / "agent-run-reports" / (run["carbonId"] + ".md")
    assert report.read_text().endswith("Synthetic report.\n")


def verify(bundle, root, endpoint, seen, scheduled_url, calls):
    profile = private_dir(Path(os.environ["XDG_DATA_HOME"]) / "antimatter-next")
    env = dict(os.environ) | {"ANTIMATTER_KEYRING": "on"}
    explicit = env | {"ANTIMATTER_STATE_DIR": str(profile)}
    tls = unused_port()
    fixture, pin, device, model = provision(bundle, root, explicit, tls, endpoint, scheduled_url)
    settings = profile / "remote/settings.json"
    configured = json.loads(settings.read_bytes())
    assert configured["enabled"] is True

    # Supply an otherwise valid, enabled profile for each negative case.
    for override, reason in (
        ({"ANTIMATTER_INSTANCE": "Other"}, b"ordinary"),
        ({"ANTIMATTER_KEYRING": "off"}, b"keyring"),
        ({"DBUS_SESSION_BUS_ADDRESS": "unix:path=" + str(root / "absent-bus")}, b"keyring"),
    ):
        reject(bundle, root, explicit | override, reason)
        closed(tls)
        assert json.loads(settings.read_bytes()) == configured

    assert not calls
    with headless_host(bundle, root, env, tls, device):
        check_phone(tls, pin, device)
        check_schedule(profile, calls)
        # A second host must fail on the profile lock, not a network bind.
        reject(bundle, root, explicit | {"ANTIMATTER_PORT": str(unused_port())}, b"cannot open antimatter state")
        check_phone(tls, pin, device)
        assert not seen

    # Reuse the original device, TLS pin, model, and conversation across a
    # complete host restart. No renderer participates in this turn.
    with headless_host(bundle, root, env, tls, device):
        state = check_phone(tls, pin, device)
        send_turn(tls, pin, device, state, model, seen)
        settled = check_phone(tls, pin, device)
        assert settled["activeTurns"] == []
        check_transcript(settled["selectedThread"])
        check_schedule(profile, calls)

    # The ordinary server can own the profile again. A desktop decision to
    # disable Remote must survive both the shutdown and a later host attempt.
    with packaged_server(bundle, root, fixture, use_fixture_exchange=True) as port:
        assert bridge(port, "setup:get")["assistant"] == ASSISTANT
        check_transcript(stored_thread(port, THREAD))
        assert not bridge(port, "remote:state", OWNER)["running"]
        disabled = bridge(port, "remote:configure", OWNER, {"enabled": False})
        assert not disabled["enabled"] and not disabled["running"]
    reject(bundle, root, env, b"remote")
    closed(tls)
    assert json.loads(settings.read_bytes())["enabled"] is False


def main():
    parser = ArgumentParser(description=__doc__)
    parser.add_argument("--package", type=Path, required=True)
    parser.add_argument("--isolated", type=Path, help="internal disposable session", metavar="ROOT")
    args = parser.parse_args()
    bundle = args.package.resolve(strict=True)
    if args.isolated:
        root = args.isolated
        assert os.environ["HOME"] == str(root / "home")
        assert os.environ["XDG_RUNTIME_DIR"] == str(root / "runtime")
        assert os.environ["XDG_DATA_HOME"] == str(root / "home/data")
        assert os.environ["DBUS_SESSION_BUS_ADDRESS"] and "DISPLAY" not in os.environ and "WAYLAND_DISPLAY" not in os.environ
        with (keyring_daemon(), model_fixture({PROMPT: [Reply.ready(ANSWER)]}) as (endpoint, seen),
              provider("primary-fixture") as (scheduled_url, calls, _)):
            verify(bundle, root, endpoint, seen, scheduled_url, calls)
        return
    with TemporaryDirectory(prefix="antimatter-atoma-") as temp:
        root = Path(temp)
        subprocess.run(["dbus-run-session", "--", sys.executable, "-B", Path(__file__).resolve(),
                        "--package", bundle, "--isolated", root], env=private_env(root), check=True, timeout=540)
    print("Atoma Host resumed a paired chat after restart, delivered one personalized model request and saved the reply.")


if __name__ == "__main__":
    main()
