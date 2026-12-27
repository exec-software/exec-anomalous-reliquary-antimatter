#!/usr/bin/env python3
"""Exercise count, UTF-8 byte, replay, and local cursor bounds in both ELF encodings."""

import argparse
import json
from pathlib import Path
import subprocess
from tempfile import TemporaryDirectory


def verify(rows):
    retained, late_pair, after, moved = map(json.loads, rows[-4:])
    assert retained == [{"threadId": "thread", "requestId": f"run-{i}", "sequence": i} for i in range(3, 35)]
    assert late_pair == [retained[-2] | {"sequence": 1}, retained[-1] | {"sequence": 2}]
    assert after == moved == []
    rows = rows[:-4]
    initial, expired, replay, late, local, local_expired, local_ahead, *pages = map(json.loads, rows[:-3])
    assert initial["reset"] is True and initial["cursor"]["sequence"] == 0 and initial["changes"] == []
    assert expired == {"kind": "reset", "reason": "cursor_expired",
                       "cursor": {"epoch": "device", "sequence": 5}, "minimumSequence": 2}
    assert [row["event"]["threadId"] for row in replay["events"]] == ["thread-3", "thread-4", "thread-5"]
    assert [row["cursor"]["sequence"] for row in replay["events"]] == [3, 4, 5]
    assert replay["cursor"] == expired["cursor"] and replay["minimumSequence"] == 2
    assert len(late["events"]) == 1 and late["events"][0]["event"]["threadId"] == "thread-5"
    assert late["cursor"] == {"epoch": "peer", "sequence": 1} and late["minimumSequence"] == 0
    assert local == {"cursor": {"epoch": initial["cursor"]["epoch"], "sequence": 5}, "reset": False, "changes": [
        {"threadId": "thread-3", "kind": "rename"}, {"threadId": "thread-4", "kind": "pin"}, {"threadId": "thread-5", "kind": "rename"},
    ]}
    assert local_expired == local_ahead == local | {"reset": True, "changes": []}
    assert 1 <= pages[0]["minimumSequence"] < 4
    assert all(len(row.encode()) <= 750 for row in rows[7:-3])
    assert all(page["cursor"]["epoch"] == "device" and page["events"] for page in pages[:-1])
    assert all(len(page["events"]) == 1 for page in pages[:-1])
    assert pages[-1]["cursor"]["sequence"] == 4 and pages[-1]["events"] == []
    assert [row["cursor"]["sequence"] for page in pages for row in page["events"]] == list(range(pages[0]["minimumSequence"] + 1, 5))
    assert pages[0]["events"][0]["event"]["payload"]["title"] == "é" * 75
    allowed, omitted, local = map(json.loads, rows[-3:])
    events = [entry["event"] for entry in allowed["events"]]
    assert [event["kind"] for event in events] == ["text.delta", "text.delta", "turn.finished", "turn.failed", "thread.changed"]
    assert "".join(event["payload"]["content"] for event in events[:2]) == "💫" * 5000
    assert all(event["payload"]["requestId"] == "request" and event["payload"]["responseMessageId"] == "response"
               for event in events[:4])
    assert events[2]["payload"]["finishReason"] == "cancelled"
    assert events[3]["payload"]["code"] == "internal" and events[3]["payload"]["retryable"] is True
    assert events[3]["payload"]["userMessage"] == "The host could not finish this turn. You can retry after reconnecting."
    assert omitted["events"] == allowed["events"][-1:] and omitted["cursor"] == allowed["cursor"]
    assert local["changes"] == [{"threadId": "local-thread", "kind": "turn"}, {"threadId": "other", "kind": "pin"}]
    assert local["cursor"]["sequence"] == allowed["cursor"]["sequence"] == 6


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--sdk", type=Path, required=True)
    parser.add_argument("--stdlib", type=Path, required=True)
    args = parser.parse_args()
    app = Path(__file__).resolve().parents[1]
    with TemporaryDirectory(prefix="remote-event-journal-") as folder:
        for binary in (False, True):
            program = Path(folder) / ("events-binary.nil" if binary else "events.nil")
            subprocess.run([args.sdk / "bin/nilcompiler", "--quiet", "--no-bundle", *(["--emit-binary-nil"] if binary else []),
                            "--sdk-path", args.stdlib, "-I", app / "backend", "-o", program,
                            app / "tests/fixtures/remote_event_journal.matrix"], check=True, timeout=20)
            result = subprocess.run([args.sdk / "bin/nilinterpreter", "--no-ai", program],
                                    text=True, capture_output=True, check=True, timeout=15)
            verify(result.stdout.splitlines())
    print("Remote event journal enforced replay bounds, scoped reply alerts and the minimal local projection in textual and binary NIL.")


if __name__ == "__main__":
    main()
