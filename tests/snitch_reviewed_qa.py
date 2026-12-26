#!/usr/bin/env python3
"""Run reviewed Fix and independent read-only QA against private ELF model fixtures."""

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
from snitch_fix_proposal import AFTER, BEFORE, DESCRIPTION, MODEL, document, pending, provider, queue_item, request_for, review_for
from workspace_bridge import create_threads


@contextmanager
def qa_provider():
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
            assert system["role"] == "system" and "You have no tools" in system["content"]
            assert "Do not rewrite the code or claim to have run tests" in system["content"]
            context = json.loads(user["content"])
            assert set(context) == {"path", "source", "issue", "beforeSha256", "afterSha256"}
            assert context["path"] == "colour.txt" and context["source"].encode() == AFTER
            assert context["beforeSha256"] == sha256(BEFORE).hexdigest()
            assert context["afterSha256"] == sha256(AFTER).hexdigest()
            assert DESCRIPTION in context["issue"] and "pipeline_next" not in context["issue"]
            answer, release, tools = scenarios.get(timeout=5)
            submissions.put(context)
            if not release.wait(12):
                return
            message = {"role": "assistant", "content": answer}
            if tools:
                message["tool_calls"] = [{"id": "qa-fixture", "function": {"name": "write_file", "arguments": "{}"}}]
            body = json.dumps({"choices": [{"message": message, "finish_reason": "stop"}]}).encode()
            with suppress(BrokenPipeError, ConnectionResetError):
                self.send_response(200)
                self.send_header("Content-Type", "application/json")
                self.send_header("Content-Length", len(body))
                self.end_headers()
                self.wfile.write(body)

    with ThreadingHTTPServer(("127.0.0.1", 0), Synthetic) as server:
        thread = Thread(target=server.serve_forever, daemon=True)
        thread.start()
        try:
            yield f"http://127.0.0.1:{server.server_port}/v1", scenarios, submissions
        finally:
            server.shutdown()
            thread.join(timeout=5)


def ready_qa(port, body, model, answer, *, tools=False):
    scenarios, submissions = model
    release = Event()
    scenarios.put((answer, release, tools))
    receipt = bridge(port, "snitch:qa-start", body, OWNER)
    assert len(receipt) == 48
    assert submissions.get(timeout=8)["path"] == "colour.txt"
    return receipt, release


def verdict(port, receipt, label):
    result = until(lambda: bridge(port, "snitch:qa-poll", receipt, OWNER), f"observed model QA verdict {label}")
    assert result == {"verdict": label}
    reject(port, "snitch:qa-poll", 422, receipt, OWNER)


def qa_error(port, receipt, expected):
    def failed():
        try:
            bridge(port, "snitch:qa-poll", receipt, OWNER)
        except AssertionError as failure:
            status, raw = failure.args[0][1:]
            assert status == 422 and expected in json.loads(raw)["error"], failure
            return True
    until(failed, "QA failed without settling a verdict")


def verify(package, root):
    profile = private_dir(root / "profile")
    workspace = private_dir(root / "project")
    alternate = private_dir(root / "other-project")
    target = workspace / "colour.txt"
    (alternate / target.name).write_bytes(AFTER)
    with provider() as (fix_url, fixes, fixed), qa_provider() as (qa_url, scenarios, submissions):
        model = scenarios, submissions
        with application(package, root / "first", profile) as (port, process):
            create_threads(port, "primary", "alternate")
            choose(port, root / "first/exchange", "primary", workspace)
            choose(port, root / "first/exchange", "alternate", alternate)
            fix_source = add_provider(port, "fix-model", MODEL, fix_url)
            qa_source = add_provider(port, "qa-model", MODEL, qa_url)
            hosted = add_provider(port, "hosted-model", MODEL, "https://fixture.invalid/v1")

            def reviewed():
                target.write_bytes(BEFORE)
                item = queue_item(port)
                receipt, release = pending(port, request_for(port, item, workspace, fix_source), fixes, fixed)
                release.set()
                proof = review_for(port, receipt)
                assert bridge(port, "snitch:fix-apply", receipt, proof["id"], OWNER)["advanced"]
                assert target.read_bytes() == AFTER and submissions.empty()
                state = document(port, item)
                assert "pipeline: qa" in state["source"] and "pipeline_next_receipt" not in state["source"]
                fields = next(line for line in state["source"].splitlines() if line.startswith("pipeline_next_fix: "))
                evidence = json.loads(fields.split(": ", 1)[1])
                assert evidence["workspace"] == str(workspace) and evidence["workspaceIdentity"] and evidence["fileRevision"]
                return item, request_for(port, item, workspace, qa_source)

            item, body = reviewed()
            untouched = document(port, item)
            reject(port, "snitch:qa-start", 403, body, "b" * 48)
            reject(port, "snitch:qa-start", 422, body | {"providerId": hosted}, OWNER)
            reject(port, "snitch:qa-start", 422, body | {"revision": "a" * 64}, OWNER)
            reject(port, "snitch:qa-start", 422, body | {"workspace": str(alternate), "threadId": "alternate"}, OWNER)
            assert document(port, item) == untouched and submissions.empty()

            receipt, release = ready_qa(port, body | {"path": "../unexpected", "verdict": "pass"}, model, "Draft QA: FAIL\r\n`QA: PASS`\r\n")
            assert bridge(port, "snitch:qa-poll", receipt, OWNER) is None
            reject(port, "snitch:qa-poll", 403, receipt, "b" * 48)
            reject(port, "snitch:qa-stop", 403, receipt, "b" * 48)
            reject(port, "snitch:fix-poll", 422, receipt, OWNER)
            reject(port, "snitch:fix-stop", 422, receipt, OWNER)
            reject(port, "snitch:fix-apply", 422, receipt, "b" * 48, OWNER)
            assert "status: in_progress" in document(port, item)["source"] and target.read_bytes() == AFTER
            release.set()
            verdict(port, receipt, "pass")
            source = document(port, item)["source"]
            assert "pipeline: verified" in source and "status: resolved" in source and "QA passed." in source
            assert "Draft QA" not in source and target.read_bytes() == AFTER

            item, body = reviewed()
            receipt, release = ready_qa(port, body, model, "QA: PASS\nEarlier draft.\nqa: FAIL — The expected value was still wrong.")
            release.set()
            verdict(port, receipt, "fail")
            source = document(port, item)["source"]
            assert "pipeline: fixing" in source and "pipeline_attempt: 1" in source
            assert "QA failed. The expected value was still wrong." in source and "Earlier draft." not in source
            assert target.read_bytes() == AFTER

            item, body = reviewed()
            receipt, release = ready_qa(port, body, model, "QA: PASS\nThis discussion is not a verdict.")
            release.set()
            verdict(port, receipt, "missing")
            source = document(port, item)["source"]
            assert "pipeline: qa" in source and "pipeline_attempt: 0" in source and "pipeline_failures: 1" in source
            assert "QA ended without a final PASS or FAIL verdict." in source

            receipt, release = ready_qa(port, request_for(port, item, workspace, qa_source), model, "QA: PASS", tools=True)
            release.set()
            qa_error(port, receipt, "text-only QA response")
            assert "pipeline: qa" in document(port, item)["source"]

            item, body = reviewed()
            receipt, release = ready_qa(port, body, model, "QA: PASS")
            assert bridge(port, "snitch:qa-stop", receipt, OWNER)
            release.set()
            assert "pipeline_next_receipt" not in document(port, item)["source"]
            reject(port, "snitch:qa-poll", 422, receipt, OWNER)
            assert "pipeline: qa" in document(port, item)["source"]

            item, body = reviewed()
            replacement = target.with_suffix(".new")
            replacement.write_bytes(AFTER)
            replacement.replace(target)
            reject(port, "snitch:qa-start", 422, body, OWNER)
            assert "pipeline_next_receipt" not in document(port, item)["source"] and submissions.empty()

            item, body = reviewed()
            receipt, release = ready_qa(port, body, model, "QA: PASS")
            replacement.write_bytes(AFTER)
            replacement.replace(target)
            release.set()
            qa_error(port, receipt, "reviewed file or its path changed")
            assert "pipeline: qa" in document(port, item)["source"] and target.read_bytes() == AFTER

            item, body = reviewed()
            receipt, release = ready_qa(port, body, model, "QA: PASS")
            record = profile / "snitch-local" / "issues" / f"{item}.md"
            record.write_text(record.read_text() + "\nIssue edited independently.\n")
            release.set()
            qa_error(port, receipt, "item changed")
            changed = document(port, item)
            assert "Issue edited independently." in changed["source"] and "pipeline: qa" in changed["source"]
            bridge(port, "snitch:local-pipeline", "issue", item, changed["revision"], "stop", OWNER)

            item, body = reviewed()
            record = profile / "snitch-local" / "issues" / f"{item}.md"
            lines = record.read_text().splitlines()
            prefix = "pipeline_next_fix: "
            for offset, line in enumerate(lines):
                if line.startswith(prefix):
                    evidence = json.loads(line[len(prefix):])
                    lines[offset] = prefix + json.dumps({key: evidence[key] for key in ("path", "beforeSha256", "afterSha256")})
                    break
            record.write_text("\n".join(lines) + "\n")
            legacy = document(port, item)
            reject(port, "snitch:qa-start", 422, request_for(port, item, workspace, qa_source), OWNER)
            assert document(port, item) == legacy and submissions.empty()

            item, body = reviewed()
            receipt, release = ready_qa(port, body, model, "QA: PASS")
            process.kill()
            assert process.wait(timeout=6) == -signal.SIGKILL
            release.set()

        with application(package, root / "restart", profile) as (port, _):
            reject(port, "snitch:qa-poll", 422, receipt, OWNER)
            reject(port, "snitch:qa-stop", 422, receipt, OWNER)
            interrupted = document(port, item)
            assert "pipeline: qa" in interrupted["source"] and "pipeline_next_receipt" in interrupted["source"]
            assert "QA passed." not in interrupted["source"] and target.read_bytes() == AFTER and submissions.empty()
            bridge(port, "snitch:local-pipeline", "issue", item, interrupted["revision"], "stop", OWNER)
            assert "pipeline: idle" in document(port, item)["source"]


if __name__ == "__main__":
    parser = ArgumentParser(description=__doc__)
    parser.add_argument("--package", type=Path, required=True)
    args = parser.parse_args()
    with TemporaryDirectory(prefix="antimatter-snitch-reviewed-qa-") as scratch:
        verify(args.package.resolve(strict=True), Path(scratch))
    print("Explicit Snitch QA verified real final model verdicts, held no-verdict and cancellation, rooted evidence, and restart without replay.")
