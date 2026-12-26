#!/usr/bin/env python3
"""Verify settled tool-card eligibility and title/source fences in a private ELF."""

from argparse import ArgumentParser
from concurrent.futures import ThreadPoolExecutor
from copy import deepcopy
from hashlib import sha256
import json
from pathlib import Path
from tempfile import TemporaryDirectory

from agent_tasks import application
from desktop_window_actions import until
from elf_package import bridge
from idle_compaction import PAGE, SUMMARY, inference, send
from local_chat import MODEL, add_source
from movie_media import private_dir, put_private
from movie_workbench import OWNER
from workspace_bridge import create_threads

TOOL_ARG = "PRIVATE-SYNTHETIC-TOOL-ARGUMENT"
TOOL_RESULT = "PRIVATE-SYNTHETIC-TOOL-RESULT"
OTHER_METADATA = "PRIVATE-SYNTHETIC-METADATA"
ATTACHMENT = "PRIVATE-SYNTHETIC-ATTACHMENT"
WORKLOAD = "Exact configured loopback fixture workload"


def history():
    earlier = [("DROPPED-MIDDLE-%d " % index) * 135 for index in range(4)]
    portions = ["OPENING-KEEP", "Opening answer.", *earlier,
                "LATEST-KEEP-ONE", "Keep first answer.", "LATEST-KEEP-TWO", "Keep second answer."]
    rows = [{"id": f"history-{i}", "content": text, "role": "user" if i % 2 == 0 else "assistant"}
            for i, text in enumerate(portions)]
    for index, status in ((3, "done"), (5, "failed"), (9, "denied")):
        rows[index]["meta"] = {"createdAt": 1, "finishedAt": 2, "diagnostic": OTHER_METADATA,
                               "tools": [{"callId": f"fixture-{index}", "requestId": rows[index]["id"],
                                          "toolName": "read_file", "tier": "read", "serverId": "workspace",
                                          "serverName": "Workspace", "args": TOOL_ARG, "result": TOOL_RESULT,
                                          "awaitingApproval": False, "status": status}]}
    return rows


def wire_rows(rows):
    return [{key: row[key] for key in ("id", "role", "content")} for row in rows if row["content"]]


def assert_private(seen):
    raw = json.dumps(seen)
    assert all(ignored not in raw for ignored in (TOOL_ARG, TOOL_RESULT, OTHER_METADATA, ATTACHMENT))
    assert all("toolCalls" not in row and "meta" not in row and "tool_call_id" not in row
               for request in seen for row in request["messages"])


def set_thread(port, **updates):
    snapshot = bridge(port, "conversations:load")
    thread = next(row for row in snapshot["threads"] if row["id"] == "primary")
    thread.update(updates)
    bridge(port, "conversations:save", snapshot)
    return next(row for row in bridge(port, "conversations:load")["threads"] if row["id"] == "primary")


def eligible(port, url, rows):
    source = add_source(port, url, MODEL)
    create_threads(port, "primary")
    assert bridge(port, "chat:renderer-ready", OWNER, PAGE)
    default = bridge(port, "idle-compaction:get", OWNER)
    assert default["phase"] == "off"
    assert default["preferences"] == {"enabled": False, "idleMinutes": 5, "minimumTokens": 8192}
    named = bridge(port, "model-workloads:create", source["id"], MODEL, {
        "name": "Named idle test", "settings": {"instructions": WORKLOAD},
    })
    assert bridge(port, "model-workloads:activate", source["id"], MODEL, named["defaultId"])["workloadId"] == named["defaultId"]
    set_thread(port, providerId=source["id"], modelId=MODEL, messages=rows)
    bridge(port, "idle-compaction:update", OWNER, {"enabled": True, "idleMinutes": 1, "minimumTokens": 2048})
    bridge(port, "idle-compaction:activity", OWNER, PAGE, "primary")
    return source


def background_state(port):
    return bridge(port, "idle-compaction:get", OWNER)


def held_fold(profile):
    return profile / ("idle-compaction-" + sha256(b"primary").hexdigest() + ".json")


def saved_correction(profile, prompt, answer, correction):
    """A delivered steer at the very end of the last compacted assistant response."""
    bucket = private_dir(private_dir(profile / "chat-steering") / sha256(b"primary").hexdigest())
    body = answer["content"].encode()
    digest = sha256(body).hexdigest()
    record = {"version": 1, "threadId": "primary", "userId": prompt["id"], "responseId": answer["id"],
              "promptSha": sha256(prompt["content"].encode()).hexdigest(),
              "finalBytes": len(body), "finalSha": digest,
              "notes": [{"offset": len(body), "prefixSha": digest, "gap": 0, "text": correction}]}
    put_private(bucket / (answer["id"] + ".json"), json.dumps(record).encode())


def completed_rename(package, room):
    profile = private_dir(room / "profile")
    before = history()
    wire = wire_rows(before)
    correction = "Hold live testing through the migration."
    saved_correction(profile, before[4], before[5], correction)
    with inference() as (url, seen, entered, release):
        with application(package, room / "server", profile) as (port, _):
            source = eligible(port, url, before)
            assert entered.wait(75), (background_state(port), seen)
            assert background_state(port)["phase"] == "running"
            assert_private(seen)
            assert len(seen) == 1 and not seen[0].get("tools")
            assert any(row["role"] == "system" and WORKLOAD in row["content"] for row in seen[0]["messages"]), seen[0]
            release.set()
            completed = until(lambda: background_state(port)["phase"] == "complete", "settled history summary", timeout=20)
            assert completed and background_state(port)["lastCompactedMessages"] == 5
            previous = set_thread(port)
            assert previous["messages"] == before
            updated = set_thread(port, title="Renamed after summarizing")
            assert updated["revision"] > previous["revision"] and updated["messages"] == before
            text = send(port, source, seen, "TITLE-ONLY-FOLLOW-UP", "folded-title", True, wire)
            assert SUMMARY in text and "DROPPED-MIDDLE" not in text
            assert text.count(correction) == 1 and "Human instructions from the compacted conversation" in text
            assert all(marker in text for marker in ("OPENING-KEEP", "LATEST-KEEP-ONE", "LATEST-KEEP-TWO"))
            assert held_fold(profile).is_file()
            saved = held_fold(profile).read_bytes()
            assert held_fold(profile).stat().st_mode & 0o777 == 0o600
            assert all(ignored.encode() not in saved for ignored in (TOOL_ARG, TOOL_RESULT, OTHER_METADATA, correction))
            bridge(port, "idle-compaction:update", OWNER, {"enabled": False})

        with application(package, room / "restart", profile) as (port, _):
            assert bridge(port, "chat:renderer-ready", OWNER, PAGE)
            text = send(port, source, seen, "REOPENED-FOLLOW-UP", "folded-reopened", True, wire)
            assert SUMMARY in text and "DROPPED-MIDDLE" not in text
            assert text.count(correction) == 1 and "Human instructions from the compacted conversation" in text
            snapshots = {}
            pending = deepcopy(before)
            pending[3]["meta"]["tools"][0]["status"] = "running"
            snapshots["pending"] = pending
            approval = deepcopy(before)
            approval[3]["meta"]["tools"][0]["awaitingApproval"] = True
            snapshots["approval"] = approval
            raw_tool = deepcopy(before)
            raw_tool[3]["toolCalls"] = [{"id": "fixture", "type": "function",
                                         "function": {"name": "read_file", "arguments": TOOL_ARG}}]
            snapshots["raw"] = raw_tool
            raster = deepcopy(before)
            raster.append({"id": "attachment-only", "role": "user", "content": "",
                           "attachments": [{"id": "private", "name": "Private.txt", "size": 28, "content": ATTACHMENT}]})
            snapshots["attachment"] = raster
            for name, rows in snapshots.items():
                assert set_thread(port, messages=rows)["messages"] == rows
                text = send(port, source, seen, name, f"skip-{name}", True, wire)
                assert SUMMARY not in text and "DROPPED-MIDDLE" in text, name
            assert held_fold(profile).read_bytes() == saved
            assert_private(seen)


def changed_while_running(package, room, mode):
    profile = private_dir(room / "profile")
    before = history()
    with inference() as (url, seen, entered, release):
        with application(package, room / "server", profile) as (port, _):
            source = eligible(port, url, before)
            assert entered.wait(75), (mode, background_state(port), seen)
            assert background_state(port)["phase"] == "running"
            if mode == "rename":
                prior = set_thread(port)
                changed = set_thread(port, title="Renamed during summarization")
                assert changed["revision"] > prior["revision"]
            elif mode == "source":
                bridge(port, "providers:model-update", source["id"], MODEL, {"name": "Revised fixture model catalog"})
            else:
                revised = deepcopy(before)
                revised[3]["content"] += " This visible text changed."
                assert set_thread(port, messages=revised)["messages"] == revised
            release.set()
            until(lambda: background_state(port)["phase"] == "waiting", f"the stale {mode} result was discarded", timeout=20)
            assert background_state(port)["lastCompletedAt"] is None and not held_fold(profile).exists()
            assert_private(seen)


if __name__ == "__main__":
    parser = ArgumentParser(description=__doc__)
    parser.add_argument("--package", type=Path, required=True)
    args = parser.parse_args()
    package = args.package.resolve(strict=True)
    with TemporaryDirectory(prefix="antimatter-idle-tool-cards-") as directory, ThreadPoolExecutor(max_workers=4) as workers:
        root = Path(directory)
        jobs = [workers.submit(completed_rename, package, private_dir(root / "completed"))]
        jobs += [workers.submit(changed_while_running, package, private_dir(root / mode), mode)
                 for mode in ("rename", "source", "history")]
        for passed in jobs:
            passed.result()
    print("Settled tool cards were left private, completed folds survived renames, and in-flight changes discarded the result.")
