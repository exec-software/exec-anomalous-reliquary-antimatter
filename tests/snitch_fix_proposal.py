#!/usr/bin/env python3
"""Verify reviewed Snitch proposals using a private project and numeric-loopback model."""

from argparse import ArgumentParser
from contextlib import contextmanager, suppress
from hashlib import sha256
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
import json
from pathlib import Path
from queue import Queue
import signal
from tempfile import TemporaryDirectory
from threading import Event, Thread

from agent_tasks import add_provider, application
from desktop_window_actions import reject, until
from elf_package import bridge
from image_preview import choose
from movie_media import private_dir
from movie_workbench import OWNER
from workspace_bridge import create_threads


BEFORE = b"The fixture colour is blue.\n"
AFTER = b"The fixture colour is green.\n"
MODEL = "snitch-model-fixture"
DESCRIPTION = "The text reports blue but the expected colour is green."


@contextmanager
def provider():
    scenarios, submissions = Queue(), Queue()

    class Synthetic(BaseHTTPRequestHandler):
        def log_message(self, *_):
            pass

        def do_POST(self):
            assert self.path == "/v1/chat/completions" and self.headers.get("Authorization") is None
            payload = json.loads(self.rfile.read(int(self.headers["Content-Length"])))
            assert set(payload) == {"model", "messages", "stream", "max_tokens"}
            assert payload["stream"] is False and payload["model"] == MODEL
            system, user = payload["messages"]
            assert system["role"] == "system" and user["role"] == "user"
            context = json.loads(user["content"])
            assert set(context) == {"path", "source", "issue"}
            assert context["source"].encode() == BEFORE
            assert DESCRIPTION in context["issue"] and "pipeline_next" not in context["issue"]
            scenario, release = scenarios.get(timeout=5)
            submissions.put(context)
            if not release.wait(8):
                return
            replacement = {"path": context["path"], "old_string": "blue", "new_string": "green"}
            if scenario == "outside":
                replacement["path"] = "../outside.txt"
            if scenario == "extra":
                replacement["replace_all"] = True
            message = {"role": "assistant", "content": json.dumps(replacement)}
            if scenario == "tool":
                message["tool_calls"] = [{"id": "tool-fixture", "function": {"name": "write_file", "arguments": "{}"}}]
            answer = json.dumps({"choices": [{"message": message, "finish_reason": "stop"}]}).encode()
            with suppress(BrokenPipeError, ConnectionResetError):
                self.send_response(200)
                self.send_header("Content-Type", "application/json")
                self.send_header("Content-Length", len(answer))
                self.end_headers()
                self.wfile.write(answer)

    with ThreadingHTTPServer(("127.0.0.1", 0), Synthetic) as server:
        thread = Thread(target=server.serve_forever, daemon=True)
        thread.start()
        try:
            yield f"http://127.0.0.1:{server.server_port}/v1", scenarios, submissions
        finally:
            server.shutdown()
            thread.join(timeout=5)


def document(port, item, owner=OWNER):
    return next(row for row in bridge(port, "snitch:local-documents", "issue", owner) if row["name"] == f"{item}.md")


def queue_item(port):
    item = bridge(port, "snitch:local-add", "issue", {"title": "Fixture colour", "description": DESCRIPTION}, OWNER)
    state = document(port, item)
    bridge(port, "snitch:local-pipeline", "issue", item, state["revision"], "queue", OWNER)
    return item


def request_for(port, item, workspace, provider_id, path="colour.txt"):
    return {"kind": "issue", "itemId": item, "revision": document(port, item)["revision"], "workspace": str(workspace),
            "threadId": "primary", "path": path, "providerId": provider_id, "modelId": MODEL}


def pending(port, body, scenarios, submissions, scenario="valid"):
    release = Event()
    scenarios.put((scenario, release))
    receipt = bridge(port, "snitch:fix-start", body, OWNER)
    assert len(receipt) == 48
    observed = submissions.get(timeout=8)
    assert observed["path"] == "colour.txt"
    return receipt, release


def review_for(port, receipt):
    return until(lambda: bridge(port, "snitch:fix-poll", receipt, OWNER), "real model proposal")


def wait_for_fix_error(port, receipt):
    def error():
        try:
            bridge(port, "snitch:fix-poll", receipt, OWNER)
        except AssertionError as failure:
            assert failure.args[0][1] == 422, failure
            return json.loads(failure.args[0][2])["error"]
    return until(error, "local proposal to fail without mutation")


def verify(package, root):
    profile = private_dir(root / "profile")
    workspace = root / "project"
    workspace.mkdir()
    target = workspace / "colour.txt"
    outside = root / "outside.txt"
    target.write_bytes(BEFORE)
    outside.write_bytes(BEFORE)
    (workspace / "linked.txt").symlink_to(outside)
    (workspace / "oversized.txt").write_bytes(b" " * 32769)
    (workspace / "binary.txt").write_bytes(b"binary\x00input")
    (workspace / ".git").mkdir()
    (workspace / ".git/config").write_bytes(BEFORE)
    with provider() as (origin, scenarios, submissions):
        with application(package, root / "first", profile) as (port, process):
            create_threads(port, "primary", "unknown")
            choose(port, root / "first/exchange", "primary", workspace)
            source = add_provider(port, "local-fixture", MODEL, origin)
            hosted = add_provider(port, "synthetic-hosted", MODEL, "https://fixture.invalid/v1")
            initial = queue_item(port)
            body = request_for(port, initial, workspace, source)
            before = document(port, initial)
            reject(port, "snitch:fix-start", 403, body, "a" * 48)
            reject(port, "snitch:fix-start", 422, body | {"providerId": hosted}, OWNER)
            reject(port, "snitch:fix-start", 422, body | {"threadId": "unknown"}, OWNER)
            for path in ("../outside.txt", str(outside), "linked.txt", "oversized.txt", "binary.txt", ".git/config"):
                reject(port, "snitch:fix-start", 422, body | {"path": path}, OWNER)
            assert document(port, initial) == before and submissions.empty()

            receipt, release = pending(port, body, scenarios, submissions)
            assert "pipeline: fixing" in document(port, initial)["source"]
            assert bridge(port, "snitch:fix-poll", receipt, OWNER) is None
            reject(port, "snitch:fix-start", 422, body, OWNER)
            reject(port, "snitch:fix-apply", 422, receipt, "f" * 48, OWNER)
            reject(port, "snitch:fix-poll", 403, receipt, "a" * 48)
            reject(port, "snitch:fix-stop", 403, receipt, "a" * 48)
            assert bridge(port, "snitch:fix-stop", receipt, OWNER)
            release.set()
            assert "pipeline_next_receipt" not in document(port, initial)["source"] and target.read_bytes() == BEFORE
            reject(port, "snitch:fix-poll", 422, receipt, OWNER)

            for bad in ("outside", "extra", "tool"):
                item = queue_item(port)
                receipt, release = pending(port, request_for(port, item, workspace, source), scenarios, submissions, bad)
                release.set()
                assert wait_for_fix_error(port, receipt)
                assert target.read_bytes() == outside.read_bytes() == BEFORE
                assert "pipeline_next_receipt" not in document(port, item)["source"]

            item = queue_item(port)
            receipt, release = pending(port, request_for(port, item, workspace, source), scenarios, submissions)
            substitute = target.with_suffix(".replacement")
            substitute.write_bytes(BEFORE)
            substitute.replace(target)
            release.set()
            assert "file changed" in wait_for_fix_error(port, receipt)

            item = queue_item(port)
            receipt, release = pending(port, request_for(port, item, workspace, source), scenarios, submissions)
            moved = root / "another-workspace"
            moved.mkdir()
            (moved / target.name).write_bytes(BEFORE)
            choose(port, root / "first/exchange", "primary", moved)
            release.set()
            assert "folder changed" in wait_for_fix_error(port, receipt)
            assert target.read_bytes() == (moved / target.name).read_bytes() == BEFORE
            choose(port, root / "first/exchange", "primary", workspace)

            item = queue_item(port)
            receipt, release = pending(port, request_for(port, item, workspace, source), scenarios, submissions)
            release.set()
            checked = review_for(port, receipt)
            substitute.write_bytes(BEFORE)
            substitute.replace(target)
            reject(port, "snitch:fix-apply", 422, receipt, checked["id"], OWNER)
            assert target.read_bytes() == BEFORE

            item = queue_item(port)
            receipt, release = pending(port, request_for(port, item, workspace, source), scenarios, submissions)
            release.set()
            checked = review_for(port, receipt)
            record = profile / "snitch-local" / "issues" / f"{item}.md"
            record.write_bytes(record.read_bytes() + b"New issue detail.\n")
            reject(port, "snitch:fix-apply", 422, receipt, checked["id"], OWNER)
            stale = document(port, item)
            assert "pipeline_next_receipt" in stale["source"] and "New issue detail." in stale["source"]
            bridge(port, "snitch:local-pipeline", "issue", item, stale["revision"], "stop", OWNER)
            assert target.read_bytes() == BEFORE

            item = queue_item(port)
            receipt, release = pending(port, request_for(port, item, workspace, source), scenarios, submissions)
            release.set()
            checked = review_for(port, receipt)
            assert {key: checked[key] for key in ("path", "before", "after")} == {"path": "colour.txt", "before": "blue", "after": "green"}
            assert checked["beforeSha256"] == sha256(BEFORE).hexdigest() and checked["afterSha256"] == sha256(AFTER).hexdigest()
            assert target.read_bytes() == BEFORE
            reject(port, "snitch:fix-apply", 422, receipt, "a" * 48, OWNER)
            assert bridge(port, "snitch:fix-apply", receipt, checked["id"], OWNER) == {"advanced": True, "complaint": ""}
            assert target.read_bytes() == AFTER and outside.read_bytes() == BEFORE
            updated = document(port, item)["source"]
            assert "pipeline: qa" in updated and "status: in_progress" in updated
            assert "pipeline_next_receipt" not in updated and sha256(AFTER).hexdigest() in updated
            reject(port, "snitch:fix-apply", 422, receipt, checked["id"], OWNER)
            assert submissions.empty()
            completed_item = item

            target.write_bytes(BEFORE)
            item = queue_item(port)
            receipt, release = pending(port, request_for(port, item, workspace, source), scenarios, submissions)
            release.set()
            checked = review_for(port, receipt)
            process.kill()
            assert process.wait(timeout=6) == -signal.SIGKILL

        with application(package, root / "restart", profile) as (port, _):
            reject(port, "snitch:fix-apply", 422, receipt, checked["id"], OWNER)
            assert target.read_bytes() == BEFORE and submissions.empty()
            held = document(port, item)
            assert "pipeline_next_receipt" in held["source"]
            bridge(port, "snitch:local-pipeline", "issue", item, held["revision"], "stop", OWNER)
            assert "pipeline: idle" in document(port, item)["source"]
            assert document(port, completed_item)["source"] == updated
            graceful = queue_item(port)
            receipt, release = pending(port, request_for(port, graceful, workspace, source), scenarios, submissions)
            assert bridge(port, "snitch:fix-poll", receipt, OWNER) is None
        release.set()
        stopped = (profile / "snitch-local" / "issues" / f"{graceful}.md").read_text()
        assert "pipeline: fixing" in stopped and "pipeline_next_receipt" not in stopped
        assert target.read_bytes() == BEFORE


if __name__ == "__main__":
    parser = ArgumentParser(description=__doc__)
    parser.add_argument("--package", type=Path, required=True)
    args = parser.parse_args()
    with TemporaryDirectory(prefix="antimatter-snitch-fix-") as scratch:
        verify(args.package.resolve(strict=True), Path(scratch))
    print("Packaged Snitch proposed one reviewed edit, refused drift and forgery, and persisted the verified QA handoff.")
