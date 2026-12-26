#!/usr/bin/env python3
"""Verify scoped, private replay of delivered typed Chat steering."""

from argparse import ArgumentParser
from copy import deepcopy
from hashlib import sha256
from pathlib import Path
from tempfile import TemporaryDirectory
import json
import stat

from agent_tasks import application
from chat_partial_recovery import prepare, stored_thread
from chat_steering import Reply, Turn, fixture
from desktop_window_actions import until
from elf_package import bridge
from local_chat import MODEL, add_source
from movie_workbench import OWNER
from workspace_bridge import create_threads


def follow(port, source, prompt, run, *, thread="primary", drop_blank=False, timeout=12):
    payload = prepare(port, source, prompt, run, thread)
    visible = stored_thread(port, thread)["messages"][:-1]
    if drop_blank:
        visible = [row for row in visible if row["role"] != "assistant" or row["content"] or not row["meta"].get("failed")]
    ticket = bridge(port, "chat:stream", {**payload, "messages": visible, "useTools": False}, OWNER, "page", timeout=timeout)
    cursor = 0

    def completed():
        nonlocal cursor
        result = bridge(port, "chat:drain", ticket["id"], ticket["receipt"], cursor)
        cursor = result["cursor"]
        assert result["phase"] != "failed", result
        return result["phase"] == "complete"

    until(completed, prompt, timeout=timeout)


def read_history(profile):
    paths = list((profile / "chat-steering").glob("*/*.json"))
    return {path.stem: (path, json.loads(path.read_text())) for path in paths}


def wire(request):
    return [(row["role"], row["content"]) for row in request["messages"] if row["role"] != "system"]


def seed_answer(profile, thread, rows, prompt, notes, *, omit=0):
    """Seal synthetic delivered notes against the same UTF-8 anchors as the host."""
    def digest(text):
        return sha256(text.encode()).hexdigest()

    key = f"{thread}-{len(rows)}"
    chunks = [f"{prompt} part {i}." for i in range(len(notes) + 1)]
    visible = "\n\n".join(chunks)
    rows.extend([
        {"id": key + "-user", "role": "user", "content": prompt, "meta": {"createdAt": 123}},
        {"id": key, "role": "assistant", "content": visible, "meta": {"createdAt": 124}},
    ])
    if notes:
        bucket = profile / "chat-steering" / digest(thread)
        bucket.mkdir(mode=0o700, exist_ok=True)
        anchors = []
        for i, text in enumerate(notes):
            prefix = "\n\n".join(chunks[:i + 1])
            anchors.append({"offset": len(prefix.encode()), "prefixSha": digest(prefix), "gap": 2, "text": text})
        record = {"version": 1, "threadId": thread, "userId": key + "-user", "responseId": key,
                  "promptSha": digest(prompt), "notes": anchors, "finalBytes": len(visible.encode()), "finalSha": digest(visible)}
        path = bucket / (key + ".json")
        path.touch(mode=0o600)
        path.write_text(json.dumps(record, ensure_ascii=False), encoding="utf-8")

    expected = [("user", prompt), ("assistant", "\n\n".join(chunks[:omit + 1]))]
    for text, chunk in zip(notes[omit:], chunks[omit + 1:], strict=True):
        expected.extend([("user", text), ("assistant", chunk)])
    return expected


def verify_limits(port, source, profile, seen):
    bridge(port, "model-workloads:setDefaultSettings", source["id"], MODEL, {"contextTokens": 131072})
    create_threads(port, "units", "entries")
    snapshot = bridge(port, "conversations:load")
    messages = {item["id"]: item["messages"] for item in snapshot["threads"]}

    # The last three notes use exactly 64,000 UTF-16 units. Counting Unicode
    # code points would allow the extra "x", and counting bytes would drop "retain me".
    units = seed_answer(profile, "units", messages["units"], "Units", ["x", "retain me"], omit=1)
    units += seed_answer(profile, "units", messages["units"], "Newest", ["a" * 31990 + "😀", "b" * 31999])

    # A normal 255-row request expands to 767 provider messages, preserving
    # the newest 256 notes across both answers and all the surrounding prose.
    rows = messages["entries"]
    entries = seed_answer(profile, "entries", rows, "Entries", [f"older {i}" for i in range(130)], omit=2)
    for index in range(125):
        entries += seed_answer(profile, "entries", rows, f"Between {index}", [])
    entries += seed_answer(profile, "entries", rows, "Recent", [f"newer {i}" for i in range(128)])
    assert len(rows) == 254 and len(entries) == 766
    bridge(port, "conversations:save", snapshot)
    for thread, expected in (("units", units), ("entries", entries)):
        follow(port, source, "Continue", thread + "-follow", thread=thread, timeout=45)
        request, = seen[thread.title()]
        assert wire(request) == expected + [("user", "Continue")], thread
        assert stored_thread(port, thread)["messages"][:-2] == messages[thread]


def verify(bundle, room):
    profile = room / "profile"
    profile.mkdir(mode=0o700)
    first = "Original paragraph λ."
    second = "Middle 😀\n"
    third = "Concluded."
    first_note = "Keep the original constraint."
    second_note = "Apply the correction only here."
    empty_note = "Carry this even after the provider failed."
    reasoning = "Private reasoning from the fixture."
    last = Reply.ready(third)
    last.reported_model = "unrelated-later-checkpoint"
    plans = {
        "Origin": [Reply(first, reasoning=reasoning, reported_model="unrelated-interrupted-checkpoint"),
                   Reply(second, reported_model=MODEL + "-q8"), last, *[Reply.ready("Context checked.") for _ in range(3)]],
        "Edited prompt": [Reply.ready("Changed prompt checked.")],
        "Empty": [Reply(""), Reply.ready(""), Reply.ready("Recovered context.")],
        "Units": [Reply.ready("Character limit checked.")],
        "Entries": [Reply.ready("Entry limit checked.")],
    }
    with fixture(plans) as (url, seen):
        with application(bundle, room / "initial", profile) as (port, _):
            source = add_source(port, url, MODEL)
            create_threads(port, "primary", "second", "empty")
            bridge(port, "chat:renderer-ready", OWNER, "page")
            live = Turn(port, source, "Origin", tools=False)
            until(lambda: live.poll() == "running" and first in live.events_of("content"), "first reply paragraph")
            assert live.invoke("chat:steer", "Discarded note", False)
            assert live.invoke("chat:steer-cancel")
            assert read_history(profile) == {}
            assert live.invoke("chat:steer", first_note, True)
            until(lambda: live.poll() == "running" and live.events_of("steered") == [first_note], "first note picked up")
            path, current = read_history(profile)["origin"]
            assert current["threadId"] == "primary" and current["userId"] == "origin-user" and current["responseId"] == "origin"
            assert current["notes"][0]["offset"] == len(first.encode()) and current["notes"][0]["gap"] == 2
            assert stat.S_IMODE(path.stat().st_mode) == 0o600 and stat.S_IMODE(path.parent.stat().st_mode) == 0o700
            assert not any(key in current for key in ("messages", "reasoning", "toolCalls"))
            assert "Discarded note" not in path.read_text() and "Original paragraph" not in path.read_text()
            assert reasoning in live.events_of("reasoning") and reasoning not in path.read_text()
            until(lambda: live.poll() == "running" and "\n\n" + second in live.events_of("content"), "middle reply paragraph")
            assert live.invoke("chat:steer", second_note, False)
            plans["Origin"][1].release.set()
            until(lambda: live.poll() == "complete", "original steering turn completed")
            assert live.events_of("steered") == [first_note, second_note]
            assert live.events_of("model-substitution") == []
            plans["Origin"][0].release.set()
            bridge(port, "chat:renderer-close", OWNER, "page")

            # The native owner can retain a picked-up note even if the provider
            # never supplies visible reply text and the renderer omits its row.
            bridge(port, "chat:renderer-ready", OWNER, "fresh-page")
            request = prepare(port, source, "Empty", "no-prose", "empty")
            token = bridge(port, "chat:stream", {**request, "useTools": False}, OWNER, "fresh-page")
            until(lambda: len(seen.get("Empty", [])) == 1, "empty first inference")
            assert bridge(port, "chat:steer", token["id"], token["receipt"], empty_note, True)
            until(lambda: bridge(port, "chat:drain", token["id"], token["receipt"], 0)["phase"] == "failed", "empty answer failure")
            plans["Empty"][0].release.set()
            assert read_history(profile)["no-prose"][1]["notes"][0]["offset"] == 0

        with application(bundle, room / "reopened", profile) as (port, _):
            bridge(port, "chat:renderer-ready", OWNER, "page")
            original = stored_thread(port)["messages"]
            assert [row["id"] for row in original] == ["origin-user", "origin"]
            assert original[-1]["content"] == first + "\n\n" + second + "\n" + third
            receipts = original[-1]["meta"]["typedGuidance"]
            assert [(entry["status"], entry["text"]) for entry in receipts] == [
                ("cancelled", "Discarded note"), ("delivered", first_note), ("delivered", second_note),
            ]
            assert receipts[-1]["contentOffset"] == len((first + "\n\n" + second).encode("utf-16-le")) // 2
            rec = read_history(profile)["origin"][1]
            assert rec["finalBytes"] == len(original[-1]["content"].encode()) and len(rec["notes"]) == 2
            follow(port, source, "Follow after restart", "follow")
            assert wire(seen["Origin"][3]) == [("user", "Origin"), ("assistant", first), ("user", first_note),
                ("assistant", second), ("user", second_note), ("assistant", third), ("user", "Follow after restart")]
            assert reasoning not in json.dumps(seen["Origin"][3])
            assert stored_thread(port)["messages"][:2] == original

            follow(port, source, "Ask again with no visible answer", "empty-follow", thread="empty", drop_blank=True)
            assert wire(seen["Empty"][2]) == [("user", "Empty\n\n" + empty_note + "\n\nAsk again with no visible answer")]

            # Even copied ids do not entitle a second conversation to notes.
            snapshot = bridge(port, "conversations:load")
            foreign = next(item for item in snapshot["threads"] if item["id"] == "second")
            foreign["messages"] = deepcopy(original)
            bridge(port, "conversations:save", snapshot)
            follow(port, source, "Unrelated conversation", "foreign", thread="second")
            assert first_note not in json.dumps(seen["Origin"][4])

            # An edited body with the same id and prefix cannot resurrect stale context.
            snapshot = bridge(port, "conversations:load")
            selected = next(item for item in snapshot["threads"] if item["id"] == "primary")
            selected["messages"][1]["content"] = first + "\n\nEdited after the run."
            bridge(port, "conversations:save", snapshot)
            follow(port, source, "After edit", "after-edit")
            assert first_note not in json.dumps(seen["Origin"][5]) and second_note not in json.dumps(seen["Origin"][5])

            snapshot = bridge(port, "conversations:load")
            selected = next(item for item in snapshot["threads"] if item["id"] == "primary")
            selected["messages"][0]["content"] = "Edited prompt"
            selected["messages"][1]["content"] = original[1]["content"]
            bridge(port, "conversations:save", snapshot)
            follow(port, source, "After prompt edit", "after-prompt-edit")
            assert first_note not in json.dumps(seen["Edited prompt"][0]) and second_note not in json.dumps(seen["Edited prompt"][0])

            snapshot = bridge(port, "conversations:load")
            snapshot["threads"] = [entry for entry in snapshot["threads"] if entry["id"] != "primary"]
            bridge(port, "conversations:save", snapshot)
            assert set(read_history(profile)) == {"no-prose"}
            verify_limits(port, source, profile, seen)


if __name__ == "__main__":
    parser = ArgumentParser(description=__doc__)
    parser.add_argument("--package", type=Path, required=True)
    args = parser.parse_args()
    with TemporaryDirectory(prefix="antimatter-steering-history-") as folder:
        verify(args.package.resolve(strict=True), Path(folder))
    print("ELF Chat replayed verified steering in order across restart, enforced both history limits, and refused stale anchors.")
