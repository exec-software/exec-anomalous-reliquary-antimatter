#!/usr/bin/env python3
"""Check several individually valid Chat attachments through save, send, and restart."""

from argparse import ArgumentParser
from contextlib import contextmanager
from hashlib import sha256
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
import json
from pathlib import Path
import stat
from tempfile import TemporaryDirectory
from threading import Thread

from agent_tasks import application
from desktop_window_actions import until
from elf_package import request
from local_chat import MODEL, add_source, start_payload
from movie_media import private_dir
from movie_workbench import OWNER

MIB = 1024 * 1024
THREAD = "attachments"
PROMPT = "Compare these private synthetic text sources."
REPLY = "All sources reached the private model fixture."


def attachments(count=6):
    unit = "Aé 🧪\n".encode()
    content = (unit * (250 * 1024 // len(unit))).decode()
    return [
        {"id": f"attachment-{index}", "name": f"input-{index}.txt",
         "size": len(content.encode()) + len(str(index)) + 1, "content": f"{index}\n{content}"}
        for index in range(count)
    ]


def visible_prompt(files):
    return "\n\n".join([PROMPT, *(f'<file name="{file["name"]}">\n{file["content"]}\n</file>' for file in files)])


@contextmanager
def provider():
    seen = []

    class Fixture(BaseHTTPRequestHandler):
        protocol_version = "HTTP/1.1"

        def log_message(self, *_):
            pass

        def send_value(self, value):
            body = json.dumps(value).encode()
            self.send_response(200)
            self.send_header("Content-Type", "application/json")
            self.send_header("Content-Length", str(len(body)))
            self.end_headers()
            self.wfile.write(body)

        def do_GET(self):
            assert self.path == "/v1/models"
            self.send_value({"data": [{"id": MODEL}]})

        def do_POST(self):
            assert self.path == "/v1/chat/completions"
            assert self.headers.get("Authorization") is None
            incoming = self.rfile.read(int(self.headers["Content-Length"]))
            sent = json.loads(incoming)
            seen.append(sent)
            self.send_value({"choices": [
                {"message": {"content": REPLY}, "finish_reason": "stop"},
            ]})

    with ThreadingHTTPServer(("127.0.0.1", 0), Fixture) as server:
        worker = Thread(target=server.serve_forever, daemon=True)
        worker.start()
        try:
            yield f"http://127.0.0.1:{server.server_port}/v1", seen
        finally:
            server.shutdown()
            worker.join(timeout=4)


def bridge(port, channel, *args, path="/api/bridge", origin=None, code=200):
    payload = json.dumps({"channel": channel, "args": args}, ensure_ascii=False).encode()
    status, raw = request(port, "POST", path, headers={
        "Origin": f"http://127.0.0.1:{port}" if origin is None else origin,
        "Content-Type": "application/json",
    }, body=payload, timeout=35)
    assert status == code, (channel, len(payload), status, raw[:300])
    if status == 413:
        return None
    response = json.loads(raw)
    assert response["ok"] is (code == 200), (channel, response)
    return response.get("result", response.get("error"))


def check_draft(snapshot, files):
    assert snapshot["activeThreadId"] == THREAD
    assert snapshot["drafts"][THREAD] == {"text": PROMPT, "attachments": files}
    assert [thread["id"] for thread in snapshot["threads"]] == [THREAD, "other"]


def verify(package, room):
    profile = private_dir(room / "profile")
    files = attachments()
    prompt = visible_prompt(files)
    assert len(prompt.encode()) > MIB and all(f["size"] < 256 * 1024 for f in files)
    large = "/api/chat-payload"
    with provider() as (url, sent):
        with application(package, room / "start", profile) as (port, _):
            source = add_source(port, url, MODEL)
            document = bridge(port, "conversations:load")
            document["activeThreadId"] = THREAD
            document["threads"] = [
                {"id": THREAD, "title": "Attached sources", "createdAt": 1, "messages": []},
                {"id": "other", "title": "An existing chat", "createdAt": 2, "messages": [
                    {"id": "readable", "role": "user", "content": "Keep this saved row."},
                ]},
            ]
            document["drafts"][THREAD] = {"text": PROMPT, "attachments": files}
            bridge(port, "conversations:save", document, code=413)
            bridge(port, "setup:complete", path=large, code=404)
            bridge(port, "conversations:save", document, path=large, origin="https://elsewhere.invalid", code=403)
            check_draft(bridge(port, "conversations:save", document, path=large), files)
            check_draft(bridge(port, "conversations:load"), files)
            stored = profile / "conversations.json"
            assert stored.stat().st_size > MIB and stat.S_IMODE(stored.stat().st_mode) == 0o600

        with application(package, room / "reopen", profile) as (port, _):
            restored = bridge(port, "conversations:load")
            check_draft(restored, files)
            restored["threads"][0]["messages"] = [
                {"id": "attachments-user", "role": "user", "content": PROMPT, "attachments": files},
                {"id": "attachments-answer", "role": "assistant", "content": ""},
            ]
            del restored["drafts"][THREAD]
            bridge(port, "conversations:save", restored, path=large)
            bridge(port, "chat:renderer-ready", OWNER, "attachment-page")
            chat = start_payload(source, "attachments-answer", prompt)
            chat.update(threadId=THREAD, responseMessageId="attachments-answer",
                        messages=[{"id": "attachments-user", "role": "user", "content": prompt}],
                        useTools=False)
            bridge(port, "chat:stream", chat, "0" * 48, "attachment-page", path=large, code=403)
            assert not sent
            ticket = bridge(port, "chat:stream", chat, OWNER, "attachment-page", path=large)
            cursor = 0
            prose = []

            def finished():
                nonlocal cursor
                result = bridge(port, "chat:drain", ticket["id"], ticket["receipt"], cursor)
                cursor = result["cursor"]
                assert result["phase"] != "failed", result
                prose.extend(event["content"] for event in result["events"] if event["kind"] == "content")
                return result["phase"] == "complete"

            until(finished, "large attachment turn finished")
            assert "".join(prose) == REPLY
            assert len(sent) == 1
            prompt_sent = [row["content"] for row in sent[0]["messages"] if row["role"] == "user"]
            assert len(prompt_sent) == 1 and sha256(prompt_sent[0].encode()).digest() == sha256(prompt.encode()).digest()
            assert bridge(port, "chat:renderer-close", OWNER, "attachment-page")
            settled = bridge(port, "conversations:load")
            assert settled["threads"][0]["messages"][0]["attachments"] == files
            assert settled["threads"][0]["messages"][1]["content"] == REPLY
            assert settled["threads"][1]["messages"][0]["content"] == "Keep this saved row."
            assert not settled["drafts"] and "remoteThreadReceipts" not in settled

        with application(package, room / "finished", profile) as (port, _):
            assert bridge(port, "conversations:load") == settled


def verify_snapshot_limit(package, room):
    profile = private_dir(room / "capacity-profile")
    large = "/api/chat-payload"
    with application(package, room / "capacity", profile) as (port, _):
        value = {
            "version": 1, "activeThreadId": THREAD, "drafts": {},
            "threads": [{
                "id": THREAD, "title": "Large synthetic history", "createdAt": 1, "messages": [
                    {"id": "history-user", "role": "user", "content": "q" * (12 * MIB)},
                    {"id": "history-answer", "role": "assistant", "content": "a" * (10 * MIB)},
                ],
            }],
        }
        saved = bridge(port, "conversations:save", value, path=large)
        path = profile / "conversations.json"
        original = sha256(path.read_bytes()).digest()
        assert path.stat().st_size > 22 * MIB and stat.S_IMODE(path.stat().st_mode) == 0o600
        assert bridge(port, "conversations:load") == saved
        assert bridge(port, "conversations:save", {"revision": saved["revision"]}) == saved
        assert sha256(path.read_bytes()).digest() == original

        before = saved["threads"][0]["revision"]
        saved["threads"][0]["title"] = "Renamed large synthetic history"
        saved = bridge(port, "conversations:save", saved, path=large)
        assert saved["threads"][0]["revision"] == before + 1
        original = sha256(path.read_bytes()).digest()
        saved["drafts"][THREAD] = {"text": "d" * (2 * MIB), "attachments": []}
        refused = bridge(port, "conversations:save", saved, path=large, code=422)
        assert "exceeds 24 MiB" in refused
        assert sha256(path.read_bytes()).digest() == original
    with application(package, room / "capacity-reopen", profile) as (port, _):
        restored = bridge(port, "conversations:load")
        assert restored["drafts"] == {}
        assert restored["threads"][0]["title"] == "Renamed large synthetic history"
        assert [len(row["content"]) for row in restored["threads"][0]["messages"]] == [12 * MIB, 10 * MIB]


if __name__ == "__main__":
    parser = ArgumentParser(description=__doc__)
    parser.add_argument("--package", type=Path, required=True)
    parser.add_argument("--capacity", action="store_true", help="Also exercise a 22 MiB snapshot and the 24 MiB durable limit.")
    args = parser.parse_args()
    with TemporaryDirectory(prefix="antimatter-chat-attachment-capacity-") as folder:
        package = args.package.resolve(strict=True)
        verify(package, Path(folder))
        if args.capacity:
            verify_snapshot_limit(package, Path(folder))
            print("A 22 MiB snapshot reopened; over-capacity save kept the original file byte for byte.")
    print("Private ELF round-tripped six text attachments beyond 1 MiB, forwarded exact prompt text, and reopened the reply.")
