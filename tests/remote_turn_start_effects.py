"""Qualify paired Chat start identity after the ordinary receipt expires."""

from argparse import ArgumentParser
from concurrent.futures import ThreadPoolExecutor
from contextlib import contextmanager
from http.client import HTTPException
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
import json
from pathlib import Path
import signal
import subprocess
import sys
from tempfile import TemporaryDirectory
from threading import Thread

from desktop_window_actions import until
from elf_package import HOST, private_env
from keyring import keyring_daemon
from local_chat import MODEL, add_source
from movie_media import private_dir, put_private
from remote_creation_effects import CreationFixture
from remote_effect_fixtures import effect_record
from remote_metadata_receipts import STOP_AT_SELECTOR


@contextmanager
def provider():
    received = []

    class SyntheticModel(BaseHTTPRequestHandler):
        def log_message(self, *_):
            pass

        def send_json(self, body):
            raw = json.dumps(body).encode()
            self.send_response(200)
            self.send_header("Content-Type", "application/json")
            self.send_header("Content-Length", str(len(raw)))
            self.end_headers()
            self.wfile.write(raw)

        def do_GET(self):
            assert self.path == "/v1/models"
            self.send_json({"data": [{"id": MODEL, "name": "Fixture model"}]})

        def do_POST(self):
            assert self.path == "/v1/chat/completions"
            request = json.loads(self.rfile.read(int(self.headers["Content-Length"])))
            received.append(request["messages"][-1]["content"])
            self.send_json({"choices": [{"message": {"content": "Finished fixture answer"}, "finish_reason": "stop"}]})

    with ThreadingHTTPServer((HOST, 0), SyntheticModel) as server:
        worker = Thread(target=server.serve_forever, daemon=True)
        worker.start()
        try:
            yield f"http://{HOST}:{server.server_port}/v1", received
        finally:
            server.shutdown()
            worker.join(timeout=5)


def start_command(fixture, source, revision, prompt):
    return fixture.scope | {
        "commandId": "paired-start", "kind": "turn.start", "expectedThreadRevision": revision,
        "payload": {"threadId": "primary", "requestId": "paired-request", "userMessageId": "first-user",
                    "responseMessageId": "first-reply", "model": {"providerId": source["id"], "modelId": MODEL},
                    "content": prompt, "attachmentIds": [], "accessMode": "read"},
    }


def saved_turn(fixture, command):
    history = fixture.snapshot()["remoteThreadReceipts"]
    assert history["version"] == 4
    hot = next(row for row in history["hot"] if row["commandId"] == command["commandId"])
    receipt = hot["outcome"]["receipt"]
    stored = effect_record(fixture.profile, history, fixture.owner, command["commandId"])
    start = stored["turnStart"]
    assert start == {"fingerprint": hot["fingerprint"], "acceptedAt": receipt["acceptedAt"],
                     "requestId": receipt["requestId"], **hot["turnStart"]}
    assert all(start[key] == command["payload"][key] for key in ("requestId", "threadId", "userMessageId", "responseMessageId"))
    assert set(stored) == {"key", "appliedAt", "sequence", "turnStart"}
    return start


def verify(package, room, legacy=None):
    fixture = CreationFixture(legacy or package, room)
    receipt = "/v1/commands/paired-start"
    original_prompt = "Original synthetic turn"
    another_prompt = "Independent synthetic turn"

    def thread():
        return fixture.api("GET", "/v1/threads/primary")

    def finished(count):
        messages = thread()["messages"]
        return len(messages) == count and messages[-1]["content"] == "Finished fixture answer"

    with provider() as (url, starts):
        with fixture.run() as (main, _):
            source = add_source(main, url, MODEL)
            if legacy:
                fixture.rename("legacy-metadata")
            original = start_command(fixture, source, thread()["revision"], original_prompt)
            accepted = fixture.submit(original)
            assert accepted["outcome"]["state"] == "applied" and not accepted["replayed"]
            assert fixture.submit(original) == accepted | {"replayed": True}
            changed = original | {"payload": original["payload"] | {"content": another_prompt}}
            assert fixture.submit(changed, status=409)["error"]["code"] == "IDEMPOTENCY_CONFLICT"
            assert fixture.api("GET", receipt, status=404, device=fixture.other)["error"]["code"] == "NOT_FOUND"
            until(lambda: finished(2), "first paired response", timeout=25)
            assert starts == [original_prompt]
            revision = thread()["revision"]
            request_reuse = changed | {"commandId": "separate-hot-command", "expectedThreadRevision": revision,
                "payload": changed["payload"] | {"userMessageId": "new-user", "responseMessageId": "new-reply"}}
            assert fixture.submit(request_reuse, status=409)["error"]["code"] == "TURN_ACTIVE"
            if not legacy:
                saved_turn(fixture, original)
            else:
                assert fixture.snapshot()["remoteThreadReceipts"]["version"] == 3

        expired = fixture.expire(original["commandId"])
        assert expired["turnStart"]["threadId"] == "primary"
        assert expired["turnStart"]["userMessageId"] == "first-user"
        assert expired["turnStart"]["responseMessageId"] == "first-reply"
        assert expired["outcome"]["receipt"]["requestId"] == "paired-request"
        with fixture.run(package):
            before = thread()
            assert before["revision"] == revision
            assert fixture.api("GET", receipt, status=404)["error"]["code"] == "NOT_FOUND"
            assert fixture.api("GET", receipt, status=404, device=fixture.other)["error"]["code"] == "NOT_FOUND"
            assert fixture.submit(original, status=409)["error"]["code"] == "REVISION_CONFLICT"
            # Try the original command identity with a current revision and unused message
            # identities. The durable command effect is the only duplicate protection here.
            amended = request_reuse | {"commandId": original["commandId"]}
            unrelated_project = amended | {"projectId": "unrelated-project"}
            assert fixture.submit(unrelated_project, status=403)["error"]["code"] == "PROJECT_MISMATCH"
            assert fixture.submit(amended, status=409)["error"]["code"] == "IDEMPOTENCY_CONFLICT"
            assert fixture.submit(changed, status=409)["error"]["code"] == "REVISION_CONFLICT"
            refreshed = original | {"expectedThreadRevision": revision}
            assert fixture.submit(refreshed, status=409)["error"]["code"] == "MESSAGE_CONFLICT"
            assert fixture.api("GET", receipt, status=404)["error"]["code"] == "NOT_FOUND"
            assert thread() == before and starts == [original_prompt]

            fresh = amended | {"commandId": "new-command", "payload": amended["payload"] | {"requestId": "new-request"}}
            result = fixture.submit(fresh)
            assert result["outcome"]["state"] == "applied" and not result["replayed"]
            until(lambda: finished(4), "independent paired response", timeout=25)
            assert starts == [original_prompt, another_prompt]
            assert fixture.submit(fresh) == result | {"replayed": True}
            saved_turn(fixture, fresh)
            store = fixture.snapshot()["remoteThreadReceipts"]
            assert all(row["commandId"] != original["commandId"] for row in store["hot"])
            restored = effect_record(fixture.profile, store, fixture.owner, original["commandId"])["turnStart"]
            assert restored["fingerprint"] == expired["fingerprint"]
            assert set(restored) == {"fingerprint", "acceptedAt", "requestId", "threadId", "userMessageId", "responseMessageId"}
            # A second write pruned the old receipt. Its durable identity survives without affecting another device.
            other = amended | {"expectedThreadRevision": thread()["revision"], "payload": amended["payload"] | {
                "requestId": "other-request", "userMessageId": "other-user", "responseMessageId": "other-reply",
                "content": "Other device’s synthetic turn",
            }}
            assert fixture.submit(other, status=409)["error"]["code"] == "IDEMPOTENCY_CONFLICT"
            assert not fixture.submit(other, device=fixture.other)["replayed"]
            until(lambda: finished(6), "second device paired response", timeout=25)
            assert starts == [original_prompt, another_prompt, other["payload"]["content"]]
            assert fixture.api("GET", receipt, status=404)["error"]["code"] == "NOT_FOUND"


def verify_crash(package, room, phase, probe):
    fixture = CreationFixture(package, room)
    armed, reached = room / "armed", room / "reached"
    fault = {"LD_PRELOAD": str(probe), "AM_RECEIPT_TEST_PHASE": phase,
             "AM_RECEIPT_TEST_ARMED": str(armed), "AM_RECEIPT_TEST_REACHED": str(reached)}
    prompt = "Synthetic turn at the publication boundary"
    with provider() as (url, starts):
        with fixture.run() as (main, _):
            source = add_source(main, url, MODEL)
            revision = fixture.bootstrap()["selectedThread"]["revision"]
            command = start_command(fixture, source, revision, prompt)
        previous = fixture.snapshot()
        with fixture.run(extra=fault) as (_, process):
            put_private(armed, b"")
            with ThreadPoolExecutor(max_workers=1) as caller:
                attempted = caller.submit(fixture.submit, command)
                until(reached.is_file, f"paired turn start publication {phase}", timeout=20)
                assert not starts
                state = fixture.snapshot()
                if phase == "before":
                    assert state == previous
                    assert list((fixture.profile / "remote-effect-index").glob("*.json"))
                else:
                    saved_turn(fixture, command)
                    messages = next(row["messages"] for row in state["threads"] if row["id"] == "primary")
                    assert [row["id"] for row in messages] == ["first-user", "first-reply"]
                    assert messages[0]["content"] == prompt and not messages[1]["content"]
                process.kill()
                assert process.wait(timeout=5) == -signal.SIGKILL
                try:
                    attempted.result(timeout=5)
                except (OSError, HTTPException):
                    pass
                else:
                    raise AssertionError("Start replied before the interrupted publication completed")

        with fixture.run():
            resumed = fixture.submit(command)
            assert resumed["replayed"] == (phase == "after")
            saved_turn(fixture, command)
            route = "/v1/threads/primary"
            if phase == "before":
                until(lambda: fixture.api("GET", route)["messages"][-1]["content"] == "Finished fixture answer",
                      "start after unpublished reply", timeout=25)
                assert starts == [prompt]
            else:
                before = fixture.api("GET", route)
                assert len(before["messages"]) == 2 and not starts
                stale = command | {"expectedThreadRevision": before["revision"], "payload": command["payload"] | {
                    "requestId": "changed-request", "userMessageId": "changed-user", "responseMessageId": "changed-reply",
                }}
        if phase == "after":
            fixture.expire(command["commandId"])
            with fixture.run():
                assert fixture.submit(stale, status=409)["error"]["code"] == "IDEMPOTENCY_CONFLICT"
                assert fixture.api("GET", route) == before and not starts


if __name__ == "__main__":
    parser = ArgumentParser(description=__doc__)
    parser.add_argument("--package", type=Path, required=True)
    parser.add_argument("--legacy-package", type=Path)
    parser.add_argument("--isolated", type=Path)
    args = parser.parse_args()
    bundle = args.package.resolve(strict=True)
    legacy_bundle = args.legacy_package.resolve(strict=True) if args.legacy_package else None
    if args.isolated:
        source, probe = args.isolated / "selector.c", args.isolated / "selector.so"
        source.write_text(STOP_AT_SELECTOR)
        subprocess.run(["cc", "-shared", "-fPIC", "-o", probe, source, "-ldl"], check=True, timeout=20)
        with keyring_daemon():
            verify(bundle, private_dir(args.isolated / "turn-start"))
            for phase in ("before", "after"):
                verify_crash(bundle, private_dir(args.isolated / phase), phase, probe)
            if legacy_bundle:
                verify(bundle, private_dir(args.isolated / "legacy"), legacy_bundle)
        print("Verified Remote Chat duplicate protection after receipt expiry and interruption at the snapshot commit.")
    else:
        with TemporaryDirectory(prefix="am-remote-turn-start-effects-") as temporary:
            room = Path(temporary)
            command = ["dbus-run-session", "--", sys.executable, Path(__file__).resolve(), "--package", bundle, "--isolated", room]
            if legacy_bundle:
                command.extend(["--legacy-package", legacy_bundle])
            subprocess.run(command, env=private_env(room / "env"), check=True, timeout=210)
