#!/usr/bin/env python3
"""Verify opt-in private Workspace History through the installed ELF bridge."""

from argparse import ArgumentParser
from contextlib import contextmanager
from fcntl import LOCK_EX, flock
from hashlib import sha256
from pathlib import Path
from tempfile import TemporaryDirectory
import json
import stat
import zlib

from agent_tasks import application
from elf_package import bridge
from image_preview import choose
from local_chat import MODEL, add_source
from memory_tools import Turn, call, provider, tool_results
from movie_workbench import OWNER
from workspace_bridge import create_threads


@contextmanager
def file_lock(path):
    with path.open("rb") as locked:
        flock(locked, LOCK_EX)
        yield


def lines(path):
    return [json.loads(line) for line in path.read_text().splitlines()]


def bucket_at(profile, workspace):
    info = workspace.stat()
    workspace_key = sha256(f"{info.st_dev}:{info.st_ino}\n{workspace}".encode()).hexdigest()
    return profile / "workspace-history" / workspace_key


def blob_at(bucket, digest):
    return bucket / "blobs" / digest[:2] / digest[2:]


def verify(bundle, room):
    profile = room / "profile"
    profile.mkdir(mode=0o700)
    project = room / "workspace"
    project.mkdir()
    second = room / "other"
    second.mkdir()
    outside = room / "untouched"
    outside.mkdir()
    original = "private original 😀\r\n".encode()
    (project / "sample.txt").write_bytes(original)
    (project / "same.txt").write_bytes(original)
    (project / "empty.txt").touch()
    (project / "locked.txt").write_bytes(b"unique locked content")
    (project / "journal.txt").write_bytes(b"unique journal recovery content")
    (project / ".antimatter").mkdir()
    (second / "sample.txt").write_text("second project")
    history = bucket_at(profile, project)
    timeline = history / "timeline.jsonl"
    pending = history / "pending"
    scenarios = {}

    with provider(scenarios) as (url, sent):
        def start(port, source, case, file, content, *, thread="primary", old=None, **mode):
            tool = "write_file" if old is None else "edit_file"
            args = {"path": file, "content": content} if old is None else {"path": file, "old_string": old, "new_string": content}
            scenarios[case] = [[call(case, tool, **args)]]
            return Turn(port, source, case, owner=OWNER, thread=thread, **mode)

        def approve(turn, tool="write_file", answer=True):
            ticket = turn.approval(tool)
            assert turn.invoke("tools:approve", ticket["approvalId"], answer)
            turn.finish()

        def result(case):
            return tool_results(sent[case][-1])[-1]["content"]

        with application(bundle, room / "server", profile) as (port, _):
            source = add_source(port, url, MODEL)
            create_threads(port, "primary", "other", "enclosing")
            for name, root in (("primary", project), ("other", second), ("enclosing", room)):
                choose(port, room / "server/exchange", name, root)
            assert bridge(port, "file-history:settings", OWNER) == {"enabled": False}
            bridge(port, "file-history:set-enabled", "bogus", True, status=403)
            bridge(port, "file-history:set-enabled", OWNER, "true", status=422)
            approve(start(port, source, "default-off", "off.txt", "no history"))
            assert not history.exists() and not (profile / "file-history.json").exists()
            assert bridge(port, "file-history:set-enabled", OWNER, True) == {"enabled": True}
            assert not history.exists()

            waiting = start(port, source, "edit", "sample.txt", "new", old="original")
            waiting.approval("edit_file")
            assert not history.exists() and (project / "sample.txt").read_bytes() == original
            approve(waiting, "edit_file")
            entry = lines(timeline)[0]
            digest = sha256(original).hexdigest()
            payload = blob_at(history, digest)
            assert entry["path"] == "sample.txt" and entry["thread"] == "primary" and entry["tool"] == "edit_file"
            assert entry["turn"] == waiting.token["id"] and entry["at"].endswith("Z")
            assert entry["blob"] == digest and entry["bytes"] == len(original)
            assert entry["storedBytes"] == payload.stat().st_size and zlib.decompress(payload.read_bytes()) == original
            assert stat.S_IMODE(history.stat().st_mode) == 0o700
            for item in (timeline, payload, profile / "file-history.json"):
                assert stat.S_IMODE(item.stat().st_mode) == 0o600

            approve(start(port, source, "deduplicate", "same.txt", "new contents"))
            assert lines(timeline)[1]["blob"] == digest
            assert list((history / "blobs").glob("*/*")) == [payload]
            approve(start(port, source, "empty", "empty.txt", "original was empty"))
            approve(start(port, source, "created", "nested/file.txt", "new file"))
            assert lines(timeline)[2]["bytes"] == 0
            assert lines(timeline)[3]["skipped"] == "created" and "blob" not in lines(timeline)[3]
            assert not list(pending.iterdir())

            before = timeline.read_bytes()
            approve(start(port, source, "decline", "denied.txt", "unused"), answer=False)
            start(port, source, "read", "readonly.txt", "unused", mode="read").finish()
            approve(start(port, source, "scratch", ".antimatter/scratch.txt", "disposable"))
            conflict = start(port, source, "stale", "sample.txt", "requested text")
            conflict.approval("write_file")
            (project / "sample.txt").write_text("external change")
            approve(conflict)
            assert "reviewed file or its path changed" in result("stale") and (project / "sample.txt").read_text() == "external change"
            with file_lock(project / "locked.txt"):
                approve(start(port, source, "cas-conflict", "locked.txt", "refuse at publication"))
            assert (project / "locked.txt").read_text() == "unique locked content" and not list(pending.iterdir())
            assert not blob_at(history, sha256(b"unique locked content").hexdigest()).exists()
            assert timeline.read_bytes() == before

            # A conflicting history finalization happens after the write. The
            # confirmed result must be safe to report and its preimage kept.
            with file_lock(timeline):
                approve(start(port, source, "journal", "journal.txt", "workspace applied"))
            assert result("journal").startswith("Wrote") and "pending Workspace History" in result("journal")
            assert timeline.read_bytes() == before and (project / "journal.txt").read_text() == "workspace applied"
            receipts = list(pending.iterdir())
            assert len(receipts) == 1
            preserved = json.loads(receipts[0].read_text())
            assert zlib.decompress(blob_at(history, preserved["blob"]).read_bytes()) == b"unique journal recovery content"

            # Same digest with unreadable stored bytes prevents another write.
            (project / "duplicate.txt").write_bytes(original)
            good = payload.read_bytes()
            payload.write_bytes(b"corrupted private blob")
            approve(start(port, source, "corrupt", "duplicate.txt", "must refuse"))
            assert "could not safely save" in result("corrupt").lower()
            assert (project / "duplicate.txt").read_bytes() == original
            payload.write_bytes(good)
            target = start(port, source, "profile-path", "profile/file-history.json", "forbidden", thread="enclosing")
            target.finish()
            assert "private profile" in result("profile-path")

            other = bucket_at(profile, second)
            other.symlink_to(outside, target_is_directory=True)
            approve(start(port, source, "linked-store", "sample.txt", "must refuse", thread="other"))
            assert "could not safely save" in result("linked-store").lower() and not list(outside.iterdir())
            assert (second / "sample.txt").read_text() == "second project"
            other.unlink()
            approve(start(port, source, "other-root", "sample.txt", "independent", thread="other"))
            assert lines(other / "timeline.jsonl")[0]["thread"] == "other" and timeline.read_bytes() == before

        with application(bundle, room / "reopened", profile) as (port, _):
            assert bridge(port, "file-history:settings", OWNER) == {"enabled": True}
            approve(start(port, source, "after-restart", "sample.txt", "after restart"))
            assert len(lines(timeline)) == 5 and list(pending.iterdir()) == receipts
            assert bridge(port, "file-history:set-enabled", OWNER, False) == {"enabled": False}
            before = timeline.read_bytes()
            approve(start(port, source, "off-again", "sample.txt", "off again"))
            assert timeline.read_bytes() == before and list(pending.iterdir()) == receipts


if __name__ == "__main__":
    parser = ArgumentParser(description=__doc__)
    parser.add_argument("--package", type=Path, required=True)
    args = parser.parse_args()
    with TemporaryDirectory(prefix="antimatter-workspace-history-") as temporary:
        verify(args.package.resolve(strict=True), Path(temporary))
    print("ELF Workspace History preserved exact prior bytes, approval, rooted private scope, hard failures, and pending recovery metadata.")
