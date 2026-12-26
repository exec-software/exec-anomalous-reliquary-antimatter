"""Project a desktop Chat Agent wait over paired TLS without draining its events."""

from argparse import ArgumentParser
import os
from pathlib import Path
import re
import subprocess
import sys
from tempfile import TemporaryDirectory
from threading import Event
from urllib.parse import urlencode

from agent_tasks import create_agent
from chat_agent_reply import Turn
from desktop_window_actions import until
from elf_package import HOST, bridge, packaged_server, private_env, unused_port
from image_preview import choose
from keyring import keyring_daemon
from local_chat import MODEL, add_source
from memory_tools import call, provider, tool_results
from movie_media import private_dir, put_private
from movie_workbench import OWNER
from remote_readonly import pair
from remote_tls_host import network, wait_running
from workspace_bridge import create_threads


PARENT = "Review the synthetic notes"
CHILD = "Private child fixture request"
REPLY = "Synthetic desktop review finished."
HANDLE = re.compile(r"\bas task ([0-9a-f-]{36})\b")


def verify(bundle, room):
    profile = private_dir(room / "profile")
    exchange = private_dir(room / "exchange")
    workspace = private_dir(room / "workspace")
    put_private(exchange / "window-authority", OWNER.encode())
    put_private(exchange / "remote-pairing-window", b"f" * 48)
    env = os.environ | {"ANTIMATTER_KEYRING": "on", "ANTIMATTER_STATE_DIR": str(profile), "ANTIMATTER_FOLDER_EXCHANGE": str(exchange)}
    barriers = {key: (Event(), Event()) for key in ("initial", "child", "resumed")}
    responses = {
        PARENT: [[call("start", "start_agent", agent="wait-reader", task=CHILD)], [],
                 {"choices": [{"message": {"content": REPLY}, "finish_reason": "stop"}]}],
        CHILD: [],
    }

    def before_response(prompt, turn):
        if prompt == PARENT and turn == 1:
            result, = tool_results(requests[PARENT][-1])
            task_id = HANDLE.search(result["content"]).group(1)
            responses[PARENT][turn] = [call("wait", "wait_for_agents", agents=[task_id])]
            return
        key = "child" if prompt == CHILD else "initial" if turn == 0 else "resumed"
        entered, release = barriers[key]
        entered.set()
        assert release.wait(20)

    with provider(responses, before_response=before_response) as (url, requests), \
            packaged_server(bundle, room, env, use_fixture_exchange=True) as port:
        tls = unused_port()
        create_threads(port, "primary")
        choose(port, exchange, "primary", workspace)
        source = add_source(port, url, MODEL)
        create_agent(port, "wait-reader", brief="Read these synthetic notes.")
        bridge(port, "remote:configure", OWNER, {"address": HOST, "port": tls, "enabled": True})
        pin = wait_running(lambda: bridge(port, "remote:state", OWNER))["certificatePin"]
        device = pair(port, tls, pin, exchange, ["chat"])
        observer = pair(port, tls, pin, exchange, ["chat"])
        assert bridge(port, "chat:renderer-ready", OWNER, "page-agent")

        def get(route, bearer=device):
            return network(tls, "GET", route, pin=pin, fields={"Authorization": "Bearer " + bearer})

        def snapshot(bearer=device):
            return get("/v1/bootstrap?threadId=primary", bearer)

        def liveness(cursor, bearer=device):
            query = urlencode({"epoch": cursor["epoch"], "after": cursor["sequence"], "waitMs": 0})
            replay = get("/v1/events?" + query, bearer)
            assert replay["kind"] == "events", replay
            return [entry["event"] for entry in replay["events"] if entry["event"]["kind"] == "turn.liveness"]

        base = snapshot()
        assert base["activeTurns"] == []
        project_id = base["projects"][0]["id"]
        desktop = Turn(port, source, PARENT, "primary", "desktop-wait-response")
        try:
            assert barriers["initial"][0].wait(10)
            initial, = snapshot()["activeTurns"]
            assert initial["requestId"] == initial["responseMessageId"] == "desktop-wait-response"
            assert initial["waiting"] is False and initial["cancellationRequested"] is False
            assert liveness(base["cursor"]) == []

            barriers["initial"][1].set()
            assert barriers["child"][0].wait(10)
            onset, = until(lambda: liveness(base["cursor"]), "the first paired wait event", timeout=12)
            assert onset["threadId"] == "primary" and onset["projectId"] == project_id
            assert onset["payload"] == {"requestId": "desktop-wait-response",
                                        "responseMessageId": "desktop-wait-response", "waiting": True}
            reconnected = snapshot(observer)
            [held] = reconnected["activeTurns"]
            assert held["waiting"] is True and held["cancellationRequested"] is False
            for identifier in ("threadId", "projectId", "requestId", "responseMessageId", "startedAt"):
                assert held[identifier] == initial[identifier]
            assert liveness(reconnected["cursor"], observer) == []

            barriers["child"][1].set()
            assert barriers["resumed"][0].wait(10)
            ended, = until(lambda: liveness(reconnected["cursor"], observer), "the paired wait ending", timeout=12)
            assert ended["payload"] == onset["payload"] | {"waiting": False}
            [working] = snapshot(observer)["activeTurns"]
            assert working["waiting"] is False
            assert [event["payload"]["waiting"] for event in liveness(base["cursor"])] == [True, False]
        finally:
            for _, release in barriers.values():
                release.set()

        desktop.finish()
        desktop_waits = [event["content"] for event in desktop.events if event["kind"] == "agents-waiting"]
        assert desktop_waits == ["true", "false"]
        assert any(event["kind"] == "content" and REPLY in event["content"] for event in desktop.events)
        assert snapshot()["activeTurns"] == []


if __name__ == "__main__":
    parser = ArgumentParser(description=__doc__)
    parser.add_argument("--package", type=Path, required=True)
    parser.add_argument("--isolated", type=Path)
    options = parser.parse_args()
    bundle = options.package.resolve(strict=True)
    if options.isolated:
        with keyring_daemon():
            verify(bundle, options.isolated)
    else:
        with TemporaryDirectory(prefix="antimatter-remote-agent-wait-") as directory:
            room = Path(directory)
            subprocess.run(["dbus-run-session", "--", sys.executable, Path(__file__).resolve(),
                            "--package", bundle, "--isolated", room], env=private_env(room / "env"),
                           check=True, timeout=100)
        print("Paired snapshots and replay showed both desktop Agent wait transitions without consuming the desktop stream.")
