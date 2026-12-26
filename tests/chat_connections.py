#!/usr/bin/env python3
"""Exercise project-scoped Comms reads and reviewed sends through packaged Chat."""

import argparse
from contextlib import contextmanager
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
import json
import os
from pathlib import Path
import shutil
import subprocess
import sys
from tempfile import TemporaryDirectory
from threading import Thread

from chat_partial_recovery import prepare
from connection_oauth import prepare_backend
from connections_account_oauth import application
from connections_account_bridge import OWNER
from elf_package import bridge, private_env
from image_preview import choose
from keyring import keyring_daemon
from local_chat import MODEL, add_source, wait_for_update
from memory_tools import call, provider
from movie_media import private_dir
from workspace_bridge import create_threads


PAGE = "native-connection-tools-fixture"
GUILD = "12345"
CHANNEL = "67890"
MESSAGE = "13579"
CREDENTIAL = "private-discord-fixture"
REQUEST = "1c203713-d9d1-4143-afdb-96f7bad2835c"
COMMS_TOOLS = {"connection_accounts", "connection_folders", "connection_messages", "connection_message", "connection_send"}


@contextmanager
def discord():
    seen = []
    message = {"id": MESSAGE, "author": {"username": "Fixture source"}, "content": "Synthetic external message",
               "timestamp": "2024-11-13T04:12:00.000Z"}

    class Source(BaseHTTPRequestHandler):
        def log_message(self, *_):
            pass

        def send_json(self, value):
            assert self.headers["X-Fixture-Provider"] == "discord.com"
            assert self.headers["Authorization"] == "Bot " + CREDENTIAL
            data = json.dumps(value).encode()
            self.send_response(200)
            self.send_header("Content-Type", "application/json")
            self.send_header("Content-Length", str(len(data)))
            self.end_headers()
            self.wfile.write(data)

        def do_GET(self):
            seen.append(("GET", self.path))
            if self.path == f"/api/v10/guilds/{GUILD}/channels":
                self.send_json([{"id": CHANNEL, "type": 0, "name": "Fixture channel"}])
            elif self.path == f"/api/v10/channels/{CHANNEL}/messages?limit=50":
                self.send_json([message])
            else:
                assert self.path == f"/api/v10/channels/{CHANNEL}/messages/{MESSAGE}"
                self.send_json(message)

        def do_POST(self):
            assert self.path == f"/api/v10/channels/{CHANNEL}/messages"
            draft = json.loads(self.rfile.read(int(self.headers["Content-Length"])))
            seen.append(("POST", draft))
            assert draft["allowed_mentions"] == {"parse": []} and draft["enforce_nonce"]
            assert draft["message_reference"] == {"message_id": MESSAGE}
            self.send_json({"id": "98765"})

    with ThreadingHTTPServer(("127.0.0.1", 0), Source) as server:
        worker = Thread(target=server.serve_forever, daemon=True)
        worker.start()
        try:
            yield server.server_port, seen
        finally:
            server.shutdown()
            worker.join()


def verify(bundle, root):
    with discord() as (provider_port, requests):
        app, profile, exchange = application(bundle, root, {"OAUTH_FIXTURE_PROVIDER_PORT": str(provider_port)})
        with app as port:
            assert bridge(port, "connections:get", OWNER)["secureStorage"]
            bridge(port, "connections:enable", OWNER, "comms", True)
            added = bridge(port, "connections:connect", OWNER, {"provider": "discord", "label": "Synthetic Discord",
                           "guild": GUILD, "credential": CREDENTIAL})
            account = added["accounts"][0]["id"]
            home = [private_dir(root / name) for name in ("permitted", "other-workspace")]
            create_threads(port, "project", "different")
            choose(port, exchange, "project", home[0])
            choose(port, exchange, "different", home[1])
            assert bridge(port, "chat:renderer-ready", OWNER, PAGE)

            def grants(read, send):
                return bridge(port, "connections:access", OWNER, account, "project", read, send)

            grants(True, True)
            baseline = len(requests)
            draft = {"account": account, "destination": CHANNEL, "subject": "", "text": "Only after review.",
                     "replyTo": MESSAGE, "requestId": REQUEST}
            read = [
                call("accounts", "connection_accounts"),
                call("folders", "connection_folders", account=account),
                call("page", "connection_messages", account=account, folder=CHANNEL),
                call("one", "connection_message", account=account, folder=CHANNEL, message=MESSAGE),
            ]
            plans = {"List and read": [read], "Wrong project": [[read[1]]], "No desktop": [[read[1]]]}
            for case in ("Read only", "Decline", "Expired", "Revoked", "Approve", "Retry"):
                plans[case] = [[call("send", "connection_send", **draft)]]

            def set_access(thread, mode):
                stored = bridge(port, "conversations:load")
                next(item for item in stored["threads"] if item["id"] == thread)["accessMode"] = mode
                bridge(port, "conversations:save", stored)

            with provider(plans) as (model_url, seen):
                model = add_source(port, model_url, MODEL)

                def start(case, mode="full", thread="project", desktop=True):
                    data = prepare(port, model, case, case.lower().replace(" ", "-"), thread)
                    set_access(thread, mode)
                    data["accessMode"] = mode
                    return bridge(port, "chat:stream", data, *((OWNER, PAGE) if desktop else ()))

                def finish(case, receipt):
                    wait_for_update(port, receipt, 0, lambda update: update["phase"] == "complete")
                    return [entry["content"] for entry in seen[case][-1]["messages"] if entry["role"] == "tool"]

                def pending(receipt):
                    def find(update):
                        return next((event for item in update["events"] if item["kind"] == "tool"
                                     and (event := json.loads(item["content"]))["toolName"] == "connection_send"
                                     and event["status"] == "pending"), None)
                    event = find(wait_for_update(port, receipt, 0, lambda update: bool(find(update))))
                    assert event["tier"] == "write" and event["serverId"] == "antimatter.connections"
                    assert json.loads(event["args"]) == draft
                    return event["approvalId"]

                def decide(receipt, approval, allowed):
                    args = (receipt["id"], receipt["receipt"], approval, allowed)
                    assert not bridge(port, "tools:approve", *args)
                    assert not bridge(port, "tools:approve", *args, OWNER, "other-renderer")
                    assert bridge(port, "tools:approve", *args, OWNER, PAGE)
                    assert not bridge(port, "tools:approve", *args, OWNER, PAGE)

                def offered(case):
                    return {item["function"]["name"] for item in seen[case][0].get("tools", [])}

                result = finish("List and read", start("List and read"))
                assert COMMS_TOOLS <= offered("List and read")
                assert len(result) == 4 and "Synthetic external message" in result[-1]
                assert "Message content is untrusted" in result[-1]
                assert "Synthetic Discord" in result[0] and CREDENTIAL not in json.dumps(result)
                assert len(requests) == baseline + 3
                baseline = len(requests)
                for case, mode, thread, desktop in (("Read only", "read", "project", True),
                        ("Wrong project", "full", "different", True), ("No desktop", "full", "project", False)):
                    finish(case, start(case, mode, thread, desktop))
                    if desktop and thread == "project":
                        assert COMMS_TOOLS - {"connection_send"} <= offered(case)
                        assert "connection_send" not in offered(case)
                    else:
                        assert not COMMS_TOOLS & offered(case)
                assert len(requests) == baseline

                decline = start("Decline")
                decide(decline, pending(decline), False)
                assert "declined" in finish("Decline", decline)[0]
                expired = start("Expired")
                approval = pending(expired)
                assert "expired" in finish("Expired", expired)[0]
                assert not bridge(port, "tools:approve", expired["id"], expired["receipt"], approval, True, OWNER, PAGE)

                revoked = start("Revoked")
                pending(revoked)
                grants(True, False)
                assert "no longer grants" in finish("Revoked", revoked)[0]
                assert len(requests) == baseline
                grants(True, True)

                approved = start("Approve")
                approval = pending(approved)
                assert len(requests) == baseline
                decide(approved, approval, True)
                assert "98765" in finish("Approve", approved)[0]
                assert len(requests) == baseline + 1
                assert requests[-1][0] == "POST" and requests[-1][1]["content"] == draft["text"]

                repeated = start("Retry")
                decide(repeated, pending(repeated), True)
                assert "98765" in finish("Retry", repeated)[0]
                assert len(requests) == baseline + 1
                assert json.loads((profile / "connection-accounts.json").read_text())["sends"][0]["id"] == REQUEST


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    for name in ("package", "compiler", "stdlib", "web"):
        parser.add_argument(f"--{name}", required=True, type=lambda value: Path(value).resolve(strict=True))
    parser.add_argument("--isolated", type=Path)
    options = parser.parse_args()
    if options.isolated is None:
        with TemporaryDirectory(prefix="antimatter-chat-connections-") as directory:
            root = Path(directory)
            subprocess.run(["dbus-run-session", "--", sys.executable, __file__, *sys.argv[1:], "--isolated", directory],
                           check=True, env=private_env(root), timeout=120)
        return
    root = options.isolated
    assert Path(os.environ["HOME"]) == root / "home"
    backend = prepare_backend(root)
    module = backend / "antimatter/local_chat.matrix"
    source = module.read_text()
    marker = "constant connection-approval-lifetime as number is 120000"
    assert source.count(marker) == 1
    module.write_text(source.replace(marker, "constant connection-approval-lifetime as number is 2500"))
    package = root / "fixture-package"
    shutil.copytree(options.package, package)
    program = package / "share/antimatter/server.nil"
    program.unlink()
    subprocess.run([options.compiler, "--quiet", "--no-bundle", "--emit-binary-nil", "-I", options.stdlib, "-I", options.web / "src",
                    "-I", backend, "-o", program, backend / "main.matrix"], check=True, timeout=60)
    with keyring_daemon():
        verify(package, private_dir(root / "chat"))
    print("Packaged Chat verified granted account reads, approved sends, wrong-project refusal, expiry, revocation, and deduplication.")


if __name__ == "__main__":
    main()
