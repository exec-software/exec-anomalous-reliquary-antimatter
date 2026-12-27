#!/usr/bin/env python3
"""Exercise the packaged desktop renderer against a paired, held loopback chat."""

from argparse import ArgumentParser
from contextlib import contextmanager
import json
import os
from pathlib import Path
from shutil import which
import subprocess
import sys
from tempfile import TemporaryDirectory
import time
from urllib.request import urlopen

from elf_package import HOST, bridge, packaged_server, private_env, unused_port
from image_preview import choose
from keyring import keyring_daemon
from local_chat import MODEL
from movie_workbench import OWNER
from remote_readonly import pair
from remote_tls_host import authenticate_events, network, wait_running
from remote_turn_cancel import PREFIX, PRIVATE_REASONING, held_provider
from workspace_bridge import create_threads


CONTINUED = "Second visible reply after desktop steering."
CANCELLED_NOTE = "This cancelled synthetic note must stay out of inference."
STEERING_NOTE = "Keep the second synthetic reply concise."


def wait_for(predicate, label, timeout=12):
    end = time.monotonic() + timeout
    while time.monotonic() < end:
        result = predicate()
        if result:
            return result
        time.sleep(.05)
    raise AssertionError(f"Timed out waiting for {label}")


@contextmanager
def chromium(root, chrome):
    account = root / "chrome"
    marker = account / "DevToolsActivePort"
    with subprocess.Popen([
        chrome, "--headless", "--no-sandbox", "--disable-background-networking", "--disable-component-update",
        "--no-first-run", "--no-proxy-server", "--host-resolver-rules=EXCLUDE 127.0.0.1, MAP * ~NOTFOUND",
        "--window-size=1440,1000", "--remote-debugging-port=0", f"--user-data-dir={account}", "about:blank",
    ], stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL) as process:
        try:
            wait_for(marker.is_file, "private Chromium debugger")
            port = marker.read_text().splitlines()[0]
            with urlopen(f"http://{HOST}:{port}/json/list", timeout=5) as result:
                page = next(target for target in json.load(result) if target["type"] == "page")
            yield page["webSocketDebuggerUrl"]
        finally:
            process.terminate()


def verify(bundle, root, chrome, node, voice=False, surface="lambda"):
    profile, exchange, project = root / "profile", root / "exchange", root / "Confirmed project"
    for path in (profile, exchange, project):
        path.mkdir(mode=0o700)
    exchange_files = {"window-authority": OWNER, "remote-pairing-window": "f" * 48}
    if voice:
        exchange_files["voice-window"] = f"{OWNER}:{'a' * 48}"
    for name, value in exchange_files.items():
        target = exchange / name
        target.write_text(value)
        target.chmod(0o600)
    env = dict(os.environ) | {"ANTIMATTER_KEYRING": "on", "ANTIMATTER_STATE_DIR": str(profile),
                              "ANTIMATTER_FOLDER_EXCHANGE": str(exchange)}
    tls = unused_port()
    with held_provider(CONTINUED) as (endpoint, started, disconnected, requests), \
            packaged_server(bundle, root, env, use_fixture_exchange=True, startup_timeout=60) as port, chromium(root, chrome) as debug:
        create_threads(port, "owned", "unrelated")
        choose(port, exchange, "owned", project)
        initial = bridge(port, "conversations:load")
        owned = next(thread for thread in initial["threads"] if thread["id"] == "owned")
        owned["messages"] = [{"id": "saved-prompt", "role": "user", "content": "A previously saved synthetic prompt."}]
        bridge(port, "conversations:save", initial)
        bridge(port, "setup:complete")
        model = {"providerId": "paired-source", "modelId": MODEL}
        bridge(port, "providers:add", {"id": model["providerId"], "name": "Disposable paired source",
                                       "kind": "openai-compatible", "protocol": "openai-chat", "baseUrl": endpoint,
                                       "apiKey": "", "models": [{"id": MODEL, "name": "Disposable model"}]})
        bridge(port, "remote:configure", OWNER, {"address": HOST, "port": tls, "enabled": True})
        pin = wait_running(lambda: bridge(port, "remote:state", OWNER))["certificatePin"]
        auth = {"Authorization": f"Bearer {pair(port, tls, pin, exchange, ['chat'])}"}

        def paired(method, route, *, body=None, status=200):
            return network(tls, method, route, pin=pin, fields=auth, body=body, status=status)

        bootstrap = paired("GET", "/v1/bootstrap")
        thread = next(row for row in bootstrap["conversations"] if row["id"] == "owned")
        incoming = {
            "protocolVersion": 1, "workspaceId": bootstrap["workspace"]["id"], "projectId": thread["projectId"],
            "commandId": "start-paired", "kind": "turn.start", "expectedThreadRevision": thread["revision"],
            "payload": {"threadId": "owned", "requestId": "paired-run", "userMessageId": "paired-user",
                        "responseMessageId": "paired-answer", "model": model, "content": "Synthetic paired prompt",
                        "attachmentIds": [], "accessMode": "read"},
        }
        marker = root / "renderer-ready"
        with subprocess.Popen([node, str(Path(__file__).with_suffix(".mjs")), debug, f"http://{HOST}:{port}/",
                               OWNER, marker, PREFIX, PRIVATE_REASONING, CONTINUED, CANCELLED_NOTE, STEERING_NOTE, surface]) as renderer:
            try:
                def renderer_ready():
                    assert renderer.poll() is None, "The renderer exited before mounting the chat"
                    return marker.is_file()

                wait_for(renderer_ready, "the renderer to mount the ordinary composer")
                assert paired("POST", "/v1/commands", body=incoming, status=202)["outcome"]["state"] == "applied"
                assert started.wait(5)
                offered = {tool["function"]["name"] for tool in requests[0]["tools"]}
                assert "read_file" in offered and not offered & {"write_file", "ask_user", "run_command"}
                bridge(port, "chat:remote-turns-get", status=403)
                bridge(port, "chat:remote-turns-get", "foreign", status=403)
                bridge(port, "chat:remote-turns-stop", "foreign", "owned", "paired-run", "paired-answer", status=403)
                for ids in [("unrelated", "paired-run", "paired-answer"), ("owned", "wrong", "paired-answer"),
                            ("owned", "paired-run", "old-answer")]:
                    assert bridge(port, "chat:remote-turns-stop", OWNER, *ids) is False
                    assert bridge(port, "chat:remote-turns-steer", OWNER, *ids, "1" * 32, "queue", "Wrong scope") is False
                scope = ("owned", "paired-run", "paired-answer")
                bridge(port, "chat:remote-turns-steer", "foreign", *scope, "1" * 32, "queue", "Wrong owner", status=403)
                bridge(port, "chat:remote-turns-steer", OWNER, *scope, "invalid", "queue", "Invalid note ID", status=400)
                assert bridge(port, "chat:remote-turns-steer", OWNER, *scope, "1" * 32, "send", "") is False
                assert bridge(port, "chat:remote-turns-steer", OWNER, *scope, "1" * 32, "cancel", "") is False
                bridge(port, "chat:remote-turns-voice-guide", OWNER, *scope, "2" * 32, "queue",
                       "No authorized microphone session", "3" * 32, "4" * 32, status=403)
                assert not disconnected.is_set()
                if voice:
                    page_path = marker.with_suffix(".page")
                    page = wait_for(lambda: page_path.is_file() and page_path.read_text(),
                                    "the reloaded renderer's registered desktop page")
                    assert page != "c" * 32
                    bridge(port, "dictation:configure", OWNER,
                           {"sourceId": model["providerId"], "model": model["modelId"]})
                    session = bridge(port, "dictation:conversation-begin", OWNER, "owned", False, False)["sessionId"]
                    note = "2" * 32
                    guide = "chat:remote-turns-voice-guide"
                    bridge(port, guide, OWNER, *scope, note, "queue", STEERING_NOTE, "c" * 32, session, status=403)
                    bridge(port, guide, OWNER, "unrelated", *scope[1:], note, "queue", STEERING_NOTE,
                           page, session, status=403)
                    assert bridge(port, guide, OWNER, *scope, note, "queue", STEERING_NOTE, page, session) is True
                    wait_for(lambda: bridge(port, "chat:remote-turns-get", OWNER)["turns"][0].get("steering") ==
                             {"id": note, "state": "queued"}, "the scoped Voice guidance receipt")
                    marker.with_suffix(".voice").write_text(note)
                marker.with_suffix(".checked").touch()
                assert renderer.wait(timeout=28) == 0
            finally:
                if renderer.poll() is None:
                    renderer.terminate()

        assert disconnected.wait(5), "The synthetic provider did not observe desktop Stop"
        assert len(requests) == 2
        assert STEERING_NOTE in json.dumps(requests[1])
        assert CANCELLED_NOTE not in json.dumps(requests)
        assert bridge(port, "chat:remote-turns-stop", OWNER, "owned", "paired-run", "paired-answer") is False
        assert bridge(port, "chat:remote-turns-steer", OWNER, "owned", "paired-run", "paired-answer",
                      "1" * 32, "queue", "Already finished") is False
        transcript = paired("GET", "/v1/threads/owned")["messages"]
        assert STEERING_NOTE not in json.dumps(transcript) and CANCELLED_NOTE not in json.dumps(transcript)
        assert [row["content"] for row in transcript] == [
            "A previously saved synthetic prompt.", "Synthetic paired prompt", f"{PREFIX}\n\n{CONTINUED}",
        ]
        cursor = bootstrap["cursor"]
        replay = authenticate_events(tls, pin, auth["Authorization"].removeprefix("Bearer "),
                                     epoch=cursor["epoch"], after=cursor["sequence"])
        events = [row["event"] for row in replay["events"]]
        assert STEERING_NOTE not in json.dumps(events)
        assert CANCELLED_NOTE not in json.dumps(events)
        terminal, = [event["payload"] for event in events if event["kind"] in ("turn.finished", "turn.failed")]
        assert terminal == {"requestId": "paired-run", "responseMessageId": "paired-answer", "finishReason": "cancelled"}
        final = bridge(port, "chat:remote-turns-get", OWNER)
        if voice:
            assert final["finished"]["steering"] == {"id": note, "state": "delivered"}
            assert bridge(port, "dictation:voice-end", OWNER, session) is True
        local = bridge(port, "chat:stream", {
            "requestId": "local-answer", "threadId": "unrelated", "model": MODEL, "providerId": model["providerId"],
            "messages": [{"role": "user", "content": "Synthetic local prompt"}], "useTools": False,
        }, OWNER)
        assert bridge(port, "chat:remote-turns-stop", OWNER, "unrelated", "local-answer", "local-answer") is False
        assert bridge(port, "chat:remote-turns-get", OWNER) == final
        assert bridge(port, "chat:cancel", local["id"], local["receipt"]) is True
        bridge(port, "remote:configure", OWNER, {"enabled": False})
        assert bridge(port, "chat:remote-turns-get", OWNER) == final


def main():
    parser = ArgumentParser(description=__doc__)
    parser.add_argument("--package", required=True, type=lambda value: Path(value).resolve())
    parser.add_argument("--chrome", default="/usr/bin/google-chrome")
    parser.add_argument("--node", default=which("node"), help="Node 22 executable")
    parser.add_argument("--isolated", type=Path)
    parser.add_argument("--voice", action="store_true")
    parser.add_argument("--surface", choices=("lambda", "legacy"), default="lambda")
    args = parser.parse_args()
    if args.isolated:
        with keyring_daemon():
            verify(args.package, args.isolated, args.chrome, args.node, args.voice, args.surface)
        return
    with TemporaryDirectory(prefix="am-paired-desktop-") as directory:
        root = Path(directory)
        subprocess.run(["dbus-run-session", "--", sys.executable, str(Path(__file__).resolve()),
                        "--package", args.package, "--chrome", args.chrome, "--node", args.node, "--isolated", root, "--surface", args.surface,
                        *(["--voice"] if args.voice else [])],
                       env=private_env(root / "env"), check=True, timeout=125)
    print("Desktop queue, cancel, immediate steering and Stop used the leased paired turn without exposing desktop notes to the paired client.")


if __name__ == "__main__":
    main()
