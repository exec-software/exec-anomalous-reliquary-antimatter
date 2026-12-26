#!/usr/bin/env python3
"""Observe ordinary desktop Chat turns over a disposable pinned Remote listener."""

from argparse import ArgumentParser
import json
import os
from pathlib import Path
import subprocess
import sys
from tempfile import TemporaryDirectory
from threading import Event
import time

from chat_partial_recovery import Run, prepare, provider
from elf_package import HOST, bridge, packaged_server, private_env, unused_port
from image_preview import choose
from keyring import keyring_daemon
from local_chat import MODEL, add_source
from movie_workbench import OWNER
from remote_readonly import pair
from remote_tls_host import network, wait_running
from workspace_bridge import create_threads


def verify(bundle, root, endpoint, plans, requests):
    profile = root / "profile"
    profile.mkdir(mode=0o700)
    exchange = root / "exchange"
    exchange.mkdir(mode=0o700)
    for name, value in {"window-authority": OWNER, "remote-pairing-window": "f" * 48}.items():
        path = exchange / name
        path.write_text(value)
        path.chmod(0o600)
    alpha, beta = (root / name for name in ("fixture Alpha", "fixture Beta"))
    alpha.mkdir()
    beta.mkdir()
    private = dict(os.environ) | {"ANTIMATTER_KEYRING": "on", "ANTIMATTER_STATE_DIR": str(profile),
                                  "ANTIMATTER_FOLDER_EXCHANGE": str(exchange)}
    tls = unused_port()
    with packaged_server(bundle, root, private, use_fixture_exchange=True) as port:
        create_threads(port, "idle", "alpha", "beta", "unbound", "browser")
        for thread, workspace in (("idle", alpha), ("alpha", alpha), ("beta", beta), ("browser", beta)):
            choose(port, exchange, thread, workspace)
        source = add_source(port, endpoint, MODEL)
        read_state = lambda: bridge(port, "remote:state", OWNER)
        bridge(port, "remote:configure", OWNER, {"enabled": True, "address": HOST, "port": tls})
        pin = wait_running(read_state)["certificatePin"]
        chat = pair(port, tls, pin, exchange, ["chat"])
        approved_only = pair(port, tls, pin, exchange, ["approvals"])

        def bootstrap(token=chat, status=200):
            return network(tls, "GET", "/v1/bootstrap?threadId=idle", pin=pin, status=status,
                           fields={"Authorization": f"Bearer {token}"})

        base = bootstrap()
        projects = {row["name"]: row["id"] for row in base["projects"]}
        assert base["activeTurns"] == []
        assert all("activeRequestId" not in row for row in base["conversations"])
        assert bootstrap(approved_only, 403)["error"]["code"] == "CAPABILITY_REQUIRED"

        assert bridge(port, "chat:renderer-ready", OWNER, "native-turn-page") is True
        fixture_prompts = {thread: f"PRIVATE-PROMPT-{thread}" for thread in ("alpha", "beta", "unbound", "browser")}
        for prompt in fixture_prompts.values():
            plans[prompt] = (Event(), "complete")
        before = time.time_ns() // 1_000_000
        runs = [Run(port, source, "native-turn-page", fixture_prompts[thread], f"desktop-{thread}", thread)
                for thread in ("alpha", "beta", "unbound")]
        browser = bridge(port, "chat:stream", prepare(port, source, fixture_prompts["browser"], "browser-run", "browser"))
        after = time.time_ns() // 1_000_000
        for turn in runs:
            turn.partial()
        assert bridge(port, "chat:drain", browser["id"], browser["receipt"], 0)["phase"] == "running"
        assert {prompt for prompt, _ in requests} == set(fixture_prompts.values())

        def observed(*expected):
            snapshot = bootstrap()
            active = {row["threadId"]: row for row in snapshot["activeTurns"]}
            assert set(active) == set(expected), active
            summaries = {row["id"]: row.get("activeRequestId") for row in snapshot["conversations"]}
            assert {thread for thread, request in summaries.items() if request is not None} == set(expected), summaries
            for thread in expected:
                request = f"desktop-{thread}"
                turn = active[thread].copy()
                assert before <= turn["startedAt"] <= after
                progress = turn.pop("inference")
                assert progress["phase"] == "streaming" and progress["round"] == 1
                assert progress["requestDurationMs"] >= progress["firstTokenMs"] >= 0
                assert turn == {"threadId": thread, "requestId": request, "responseMessageId": request,
                                "projectId": projects[f"fixture {thread.title()}"], "startedAt": turn["startedAt"],
                                "waiting": False, "cancellationRequested": False}
                assert summaries[thread] == request
            encoded = json.dumps(snapshot["activeTurns"])
            for sensitive in (*fixture_prompts.values(), str(alpha), str(beta), endpoint, browser["receipt"],
                              *(turn.token["receipt"] for turn in runs)):
                assert sensitive not in encoded
            return active

        initial = observed("alpha", "beta")
        assert bootstrap(approved_only, 403)["error"]["code"] == "CAPABILITY_REQUIRED"
        bridge(port, "remote:configure", OWNER, {"enabled": False})
        bridge(port, "remote:configure", OWNER, {"enabled": True})
        assert wait_running(read_state)["certificatePin"] == pin
        assert observed("alpha", "beta") == initial

        original = root / "original Alpha"
        alpha.rename(original)
        alpha.mkdir()
        assert observed("beta") == {"beta": initial["beta"]}
        alpha.rmdir()
        original.rename(alpha)
        assert observed("alpha", "beta") == initial

        def stop(command_id, request_id, project, *, token=chat, status=202):
            command = {"protocolVersion": 1, "workspaceId": base["workspace"]["id"], "projectId": projects[project],
                       "commandId": command_id, "kind": "turn.cancel", "payload": {"requestId": request_id}}
            return network(tls, "POST", "/v1/commands", pin=pin, body=command,
                           fields={"Authorization": f"Bearer {token}"}, status=status)

        duplicate = {"protocolVersion": 1, "workspaceId": base["workspace"]["id"], "projectId": projects["fixture Alpha"],
                     "commandId": "collide-with-desktop-id", "kind": "turn.start",
                     "expectedThreadRevision": next(row["revision"] for row in base["conversations"] if row["id"] == "idle"),
                     "payload": {"threadId": "idle", "requestId": "desktop-alpha", "userMessageId": "other-prompt",
                                 "responseMessageId": "other-answer", "model": {"providerId": source["id"], "modelId": MODEL},
                                 "content": "Paired fixture text", "attachmentIds": [], "accessMode": "read"}}
        rejected = network(tls, "POST", "/v1/commands", pin=pin, body=duplicate, status=409,
                           fields={"Authorization": f"Bearer {chat}"})
        assert rejected["error"]["code"] == "TURN_ACTIVE"
        assert stop("wrong-capability", "desktop-beta", "fixture Beta", token=approved_only, status=403)["error"]["code"] == "CAPABILITY_REQUIRED"
        assert stop("wrong-project", "desktop-beta", "fixture Alpha", status=404)["error"]["code"] == "TURN_NOT_FOUND"
        assert stop("browser", "browser-run", "fixture Beta", status=404)["error"]["code"] == "TURN_NOT_FOUND"
        assert stop("unbound", "desktop-unbound", "fixture Alpha", status=404)["error"]["code"] == "TURN_NOT_FOUND"
        observed("alpha", "beta")

        plans[fixture_prompts["alpha"]][0].set()
        runs[0].done("complete")
        assert observed("beta") == {"beta": initial["beta"]}
        accepted = stop("paired-stop", "desktop-beta", "fixture Beta")
        assert accepted["receipt"]["requestId"] == "desktop-beta" and accepted["outcome"]["state"] == "applied"
        runs[1].done("cancelled")
        transcript = network(tls, "GET", "/v1/threads/beta", pin=pin, fields={"Authorization": f"Bearer {chat}"})
        assert transcript["messages"][-1]["id"] == "desktop-beta" and transcript["messages"][-1]["content"] == runs[1].content
        assert stop("paired-stop", "desktop-beta", "fixture Beta") == accepted | {"replayed": True}
        assert stop("already-stopped", "desktop-beta", "fixture Beta", status=404)["error"]["code"] == "TURN_NOT_FOUND"
        observed()
        assert runs[2].invoke("chat:cancel") is True
        assert bridge(port, "chat:cancel", browser["id"], browser["receipt"]) is True
        for release, _ in plans.values():
            release.set()


def main():
    parser = ArgumentParser(description=__doc__)
    parser.add_argument("--package", required=True, type=lambda value: Path(value).resolve())
    parser.add_argument("--isolated", type=Path)
    args = parser.parse_args()
    if args.isolated:
        with keyring_daemon(), provider() as (endpoint, plans, requests):
            verify(args.package, args.isolated, endpoint, plans, requests)
        return
    with TemporaryDirectory(prefix="am-active-") as folder:
        root = Path(folder)
        subprocess.run(["dbus-run-session", "--", sys.executable, str(Path(__file__).resolve()),
                        "--package", args.package, "--isolated", root], check=True, env=private_env(root / "env"), timeout=100)
    print("Remote observed and stopped trusted desktop Chat in its confirmed project, preserved visible text, and denied unscoped controls.")


if __name__ == "__main__":
    main()
