#!/usr/bin/env python3
"""Verify authenticated replay and live snapshots of ordinary desktop text on a packaged ELF."""

from argparse import ArgumentParser
from concurrent.futures import ThreadPoolExecutor
import json
import os
from pathlib import Path
import subprocess
import sys
from tempfile import TemporaryDirectory
from threading import Event
import time

from chat_attachment_capacity import attachments, bridge as chat_bridge
from chat_partial_recovery import PREFIX, REASONING, Run, prepare, provider
from elf_package import HOST, bridge, packaged_server, private_env, unused_port
from image_preview import choose
from keyring import keyring_daemon
from local_chat import MODEL, add_source
from movie_workbench import OWNER
from remote_readonly import pair
from remote_tls_host import authenticate_events, network, wait_running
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
    workspace = root / "confirmed"
    workspace.mkdir()
    env = dict(os.environ) | {"ANTIMATTER_KEYRING": "on", "ANTIMATTER_STATE_DIR": str(profile),
                              "ANTIMATTER_FOLDER_EXCHANGE": str(exchange)}
    tls = unused_port()
    with packaged_server(bundle, root, env, use_fixture_exchange=True) as port:
        threads = ("idle", "before", "after", "browser", "unbound", "stale")
        create_threads(port, *threads)
        for thread in ("idle", "before", "after", "browser", "stale"):
            choose(port, exchange, thread, workspace)
        source = add_source(port, endpoint, MODEL)
        assert bridge(port, "chat:renderer-ready", OWNER, "native-text-page") is True
        for thread in threads[1:]:
            plans[f"PRIVATE-PROMPT-{thread}"] = (Event(), "complete")

        def desktop(thread, *, provider_prompt=None):
            prompt = f"PRIVATE-PROMPT-{thread}"
            if provider_prompt:
                plans[provider_prompt] = plans[prompt]
            return Run(port, source, "native-text-page", prompt, f"native-{thread}", thread, provider_prompt=provider_prompt)

        attachment = "Synthetic attachment content for the provider only."
        before = desktop("before", provider_prompt=f'PRIVATE-PROMPT-before\n\n<file name="fixture.txt">\n{attachment}\n</file>')
        before.partial()
        read_state = lambda: bridge(port, "remote:state", OWNER)
        bridge(port, "remote:configure", OWNER, {"enabled": True, "address": HOST, "port": tls})
        pin = wait_running(read_state)["certificatePin"]
        chat = pair(port, tls, pin, exchange, ["chat"])
        peer = pair(port, tls, pin, exchange, ["chat"])
        approvals = pair(port, tls, pin, exchange, ["approvals"])

        def read(token, path, status=200):
            return network(tls, "GET", path, pin=pin, fields={"Authorization": f"Bearer {token}"}, status=status)

        def bootstrap(token, thread="idle"):
            return read(token, f"/v1/bootstrap?threadId={thread}")

        def transcript(token, thread, status=200):
            return read(token, f"/v1/threads/{thread}", status)

        def answer(snapshot, thread):
            return next(row for row in snapshot["messages"] if row["id"] == f"native-{thread}")

        def checkpoint(thread, content, *, finished=False, prompt=None):
            stored = bridge(port, "conversations:load")
            messages = next(row for row in stored["threads"] if row["id"] == thread)["messages"]
            reply = next(row for row in messages if row["id"] == f"native-{thread}")
            reply["content"] = content
            if finished:
                reply["meta"].update({"finishedAt": 456, "failed": True})
            if prompt is not None:
                next(row for row in messages if row["id"] == f"native-{thread}-user")["content"] = prompt
            bridge(port, "conversations:save", stored)

        first = bootstrap(chat)
        cursor = first["cursor"]
        peer_cursor = bootstrap(peer)["cursor"]
        identity = first["workspace"]["id"]
        project = first["projects"][0]["id"]

        def events(token, after, wait=0, status=200):
            return authenticate_events(tls, pin, token, epoch=after["epoch"], after=after["sequence"], wait=wait, status=status)

        def events_through_delta(token, after, thread, wait):
            accumulated = []
            for _ in range(4):
                response = events(token, after, wait)
                accumulated.extend(response["events"])
                if any(row["event"]["threadId"] == thread and row["event"]["kind"] == "text.delta" for row in accumulated):
                    return response | {"events": accumulated}
                after = response["cursor"]
            raise AssertionError(f"Remote did not publish the visible reply for {thread}")

        def delta(replay, thread, content):
            assert replay["kind"] == "events"
            row, = (record for record in replay["events"] if record["event"]["kind"] == "text.delta")
            assert row["workspaceId"] == identity and row["cursor"]["epoch"] == replay["cursor"]["epoch"] and row["occurredAt"] > 0
            assert row["cursor"]["sequence"] <= replay["cursor"]["sequence"]
            assert row["event"] == {"protocolVersion": 1, "hostId": identity, "projectId": project, "threadId": thread,
                                    "kind": "text.delta", "payload": {"requestId": f"native-{thread}",
                                     "responseMessageId": f"native-{thread}", "content": content}}
            encoded = json.dumps(replay)
            assert all(private not in encoded for private in (REASONING, "PRIVATE-PROMPT", str(workspace), endpoint, before.token["receipt"]))

        assert cursor["sequence"] == peer_cursor["sequence"] == 0
        assert events(chat, cursor)["events"] == []   # Pre-host chunks never enter its journal.
        assert events(approvals, cursor, status=403)["error"]["code"] == "CAPABILITY_REQUIRED"
        before_snapshot = bootstrap(chat, "before")["selectedThread"]
        assert answer(before_snapshot, "before")["content"] == PREFIX
        assert attachment not in json.dumps(before_snapshot)
        assert answer(transcript(chat, "before"), "before")["content"] == PREFIX
        assert transcript(approvals, "before", status=403)["error"]["code"] == "CAPABILITY_REQUIRED"
        with ThreadPoolExecutor(max_workers=2) as waiters:
            one = waiters.submit(events_through_delta, chat, cursor, "before", 5000)
            two = waiters.submit(events_through_delta, peer, peer_cursor, "before", 5000)
            time.sleep(.22)
            assert not one.done() and not two.done()
            plans["PRIVATE-PROMPT-before"][0].set()
            reply, second = one.result(timeout=4), two.result(timeout=4)
        for batch in (reply, second):
            delta(batch, "before", "finished")
        assert events(chat, cursor) == reply
        cursor, peer_cursor = reply["cursor"], second["cursor"]
        before.done("complete")

        after = desktop("after")
        # The desktop renderer has not polled or acknowledged this turn.
        reply = events_through_delta(chat, cursor, "after", 6000)
        delta(reply, "after", PREFIX)
        progress = [row["event"]["payload"] for row in reply["events"] if row["event"]["kind"] == "context.updated"]
        assert any(item.get("contextLimit", 0) > item.get("inputTokens", -1) >= 0 for item in progress)
        assert any(item.get("inference", {}).get("phase") == "streaming" for item in progress)
        assert all(item["requestId"] == "native-after" for item in progress)
        assert not {"providerId", "model", "firstTokenKind", "reasoningTokens"} & set(json.dumps(progress).split('"'))
        assert after.cursor == 0 and after.content == ""
        peer_reply = events(peer, peer_cursor)
        delta(peer_reply, "after", PREFIX)
        cursor, peer_cursor = reply["cursor"], peer_reply["cursor"]
        reconnect = bootstrap(chat, "after")
        assert reconnect["cursor"] == cursor and events(chat, cursor)["events"] == []
        live = answer(reconnect["selectedThread"], "after")
        assert live["content"] == PREFIX and live["failed"] is False
        active_reply = next(turn for turn in reconnect["activeTurns"] if turn["requestId"] == "native-after")
        assert active_reply["inference"]["phase"] == "streaming"
        assert answer(transcript(chat, "after"), "after") == live
        assert after.cursor == 0 and after.content == ""
        stored = next(row for row in bridge(port, "conversations:load")["threads"] if row["id"] == "after")
        assert answer(stored, "after")["content"] == ""
        checkpoint("after", PREFIX[:10])
        assert answer(transcript(chat, "after"), "after") == live
        checkpoint("after", "", prompt="A changed durable prompt with the same ID")
        assert answer(transcript(chat, "after"), "after")["content"] == ""
        checkpoint("after", "", prompt="PRIVATE-PROMPT-after")
        assert answer(bootstrap(chat, "after")["selectedThread"], "after") == live
        assert REASONING not in json.dumps(reconnect) and after.token["receipt"] not in json.dumps(reconnect)
        with ThreadPoolExecutor(max_workers=2) as waiters:
            revoked = waiters.submit(events, peer, peer_cursor, 6000, 401)
            active = waiters.submit(events_through_delta, chat, cursor, "after", 6000)
            time.sleep(.22)
            assert not revoked.done() and not active.done()
            bridge(port, "remote:device-revoke", OWNER, peer.split(".", 1)[0])
            assert revoked.result(timeout=4)["error"]["code"] == "UNAUTHORIZED"
            plans["PRIVATE-PROMPT-after"][0].set()
            reply = active.result(timeout=4)
        delta(reply, "after", "finished")
        cursor = reply["cursor"]
        assert answer(transcript(chat, "after"), "after")["content"] == PREFIX + "finished"
        after.done("complete")
        assert after.content == PREFIX + "finished"

        def completed(row):
            event = row["event"]
            return (event["threadId"] == "after" and event["kind"] == "context.updated"
                    and event["payload"]["requestId"] == "native-after"
                    and event["payload"]["inference"]["phase"] == "complete")

        # The final text and completion telemetry can land in separate polls.
        already_complete = any(completed(row) for row in reply["events"])
        following = events(chat, cursor, 0 if already_complete else 2600)
        assert all(completed(row) and row["cursor"]["sequence"] > cursor["sequence"]
                   for row in following["events"]), following["events"]
        completion, = [row for row in reply["events"] + following["events"] if completed(row)]
        assert set(completion["event"]["payload"]) == {"requestId", "inference"}
        cursor = following["cursor"]
        assert events(chat, cursor)["events"] == []

        final_copy = after.content + "\nRenderer final explanation"
        checkpoint("after", final_copy, finished=True)
        kept = answer(transcript(chat, "after"), "after")
        assert kept["content"] == final_copy and kept["failed"] is True

        browser = bridge(port, "chat:stream", prepare(port, source, "PRIVATE-PROMPT-browser", "browser", "browser"))
        unbound = desktop("unbound")
        unbound.partial()
        assert any(prompt == "PRIVATE-PROMPT-browser" for prompt, _ in requests)
        assert events(chat, cursor, 270)["events"] == []
        browser_snapshot = transcript(chat, "browser")
        assert next(row for row in browser_snapshot["messages"] if row["id"] == "browser")["content"] == ""
        assert transcript(chat, "unbound", status=404)["error"]["code"] == "NOT_FOUND"
        for thread in ("browser", "unbound"):
            plans[f"PRIVATE-PROMPT-{thread}"][0].set()
        unbound.done("complete")
        bridge(port, "chat:drain", browser["id"], browser["receipt"], 0)
        assert events(chat, cursor, 270)["events"] == []

        stale = desktop("stale")
        visible = events_through_delta(chat, cursor, "stale", 6000)
        delta(visible, "stale", PREFIX)
        # Preserve a large attachment on the live thread, then verify that
        # bounded transcript reads still match the saved prompt without its bytes.
        saved = bridge(port, "conversations:load")
        saved_user = next(row for row in saved["threads"] if row["id"] == "stale")["messages"][0]
        files = attachments()
        assert sum(item["size"] for item in files) > 1024 * 1024
        saved_user["attachments"] = files
        chat_bridge(port, "conversations:save", saved, path="/api/chat-payload")
        expected_files = [{key: item[key] for key in ("id", "name", "size")} for item in files]
        for snapshot in (bootstrap(chat, "stale")["selectedThread"], transcript(chat, "stale")):
            assert snapshot["messages"][0]["attachments"] == expected_files
            assert snapshot["messages"][0]["content"] == "PRIVATE-PROMPT-stale"
            assert answer(snapshot, "stale")["content"] == PREFIX
        original = root / "original"
        workspace.rename(original)
        workspace.mkdir()
        hidden = events(chat, cursor)
        assert hidden["events"] == [] and hidden["cursor"] == visible["cursor"]
        assert transcript(chat, "stale", status=404)["error"]["code"] == "NOT_FOUND"
        assert "selectedThread" not in bootstrap(chat, "stale")
        plans["PRIVATE-PROMPT-stale"][0].set()
        stale.done("complete")
        assert events(chat, visible["cursor"], 270)["events"] == []
        workspace.rmdir()
        original.rename(workspace)
        assert events(chat, cursor) == visible
        assert events(chat, visible["cursor"])["events"] == []


def main():
    parser = ArgumentParser(description=__doc__)
    parser.add_argument("--package", type=lambda value: Path(value).resolve(), required=True)
    parser.add_argument("--isolated", type=Path)
    args = parser.parse_args()
    if args.isolated:
        with keyring_daemon(), provider() as (endpoint, plans, requests):
            verify(args.package, args.isolated, endpoint, plans, requests)
        return
    with TemporaryDirectory(prefix="am-delta-") as temporary:
        root = Path(temporary)
        subprocess.run(["dbus-run-session", "--", sys.executable, str(Path(__file__).resolve()),
                        "--package", args.package, "--isolated", root], env=private_env(root / "env"), check=True, timeout=100)
    print("Packaged Remote resumes ordinary desktop replies at the current cursor and replays only visible text for confirmed scopes.")


if __name__ == "__main__":
    main()
