#!/usr/bin/env python3
"""Exercise model Whiteboard calls through the shipped chat and board bridges."""

import argparse
from http.server import BaseHTTPRequestHandler
import json
from pathlib import Path
import stat
import tempfile

from anthropic_memory_tools import KEY as CLAUDE_KEY, MODEL as CLAUDE_MODEL, usage
from elf_package import packaged_server, private_env
from hosted_chat import MODEL as RESPONSES_MODEL, add_hosted, tls_server
from local_chat import MODEL, add_source
from memory_tools import TOOLS, Turn, call, names, provider, tool_results
from responses_memory_tools import answer, call as response_call, response
from smoke import bridge, serve
from workspace_bridge import create_threads


BOARD_TOOLS = {"whiteboard_read", "whiteboard_add", "whiteboard_update", "whiteboard_remove"}


def objects(port, thread="primary"):
    return bridge(port, "whiteboard:get", thread)["objects"]


def person_note(port, thread, identity, text):
    return bridge(port, "whiteboard:edit", thread, [{
        "op": "add", "object": {
            "id": identity, "kind": "note", "text": text, "x": 3.6, "y": -4.5,
            "author": {"kind": "person"},
        },
    }])["objects"][-1]


def server(root, package):
    profile = root / "profile"
    settings = private_env(root / "runtime") | {
        "ANTIMATTER_STATE_DIR": str(profile),
        "ANTIMATTER_CA_FILE": str(root / "root.pem"),
    }
    return packaged_server(package, root, settings) if package else serve(profile, settings)


def run_chat(root, package):
    scenarios = {
        "disabled": [],
        "ask-add": [[call("add", "whiteboard_add", kind="comment", text="Model λ", anchor="person", x=4.5)],
                    [call("read", "whiteboard_read")]],
        "decline": [[call("remove", "whiteboard_remove", id="person")]],
        "read": [[call("read", "whiteboard_read"), call("forced", "whiteboard_remove", id="person")]],
        "wrong-anchor": [[call("anchor", "whiteboard_add", kind="comment", text="Cross-thread", anchor="other-only")]],
        "wrong-thread": [[call("thread", "whiteboard_read", threadId="other")]],
        "wrong-author": [[call("spoof", "whiteboard_add", kind="note", text="Forged", author={"kind": "person"})]],
        "update": [[call("position", "whiteboard_update", id="person", x=12.25, y=-3)]],
        "full-remove": [[call("remove", "whiteboard_remove", id="full-note")]],
        "toggle": [[call("add", "whiteboard_add", kind="note", text="Disabled while pending")]],
        "delete": [[call("add", "whiteboard_add", kind="note", text="Deleted during approval")]],
        "memory-off": [[call("read", "whiteboard_read")]],
        "no-tools": [],
    }
    with provider(scenarios) as (url, requests), server(root, package) as port:
        create_threads(port, "primary", "other", "full", "gone")
        stored = bridge(port, "conversations:load")
        next(entry for entry in stored["threads"] if entry["id"] == "full")["accessMode"] = "full"
        bridge(port, "conversations:save", stored)
        source = add_source(port, url, MODEL)
        Turn(port, source, "disabled").finish()
        assert names(requests["disabled"][0]) == TOOLS
        assert bridge(port, "whiteboard:set-enabled", True)["enabled"]
        original = person_note(port, "primary", "person", "User plan")
        other = person_note(port, "other", "other-only", "Private other thread")
        person_note(port, "full", "full-note", "Removable")

        turn = Turn(port, source, "ask-add", mode="full")
        approval = turn.approval("whiteboard_add")
        assert approval["serverName"] == "Whiteboard" and approval["tier"] == "write"
        assert names(requests["ask-add"][0]) == TOOLS | BOARD_TOOLS
        assert objects(port) == [original]
        assert not bridge(port, "tools:approve", turn.token["id"], "invalid", approval["approvalId"], True)
        assert turn.invoke("tools:approve", approval["approvalId"], True)
        turn.finish()
        user_note, added = objects(port)
        assert user_note == original
        assert added["author"] == {"kind": "model", "name": MODEL} and added["turn"] == turn.token["id"]
        assert added["id"].startswith("c-") and added["kind"] == "comment" and added["text"] == "Model λ"
        assert added["anchor"] == "person" and added["x"] == 4.5 and -200 <= added["y"] <= 200
        readout = tool_results(requests["ask-add"][-1])[-1]["content"]
        assert "User plan" in readout and "Model λ" in readout and "at 4,-4" in readout and "about person" in readout
        assert "Private other thread" not in readout

        turn = Turn(port, source, "decline")
        assert turn.invoke("tools:approve", turn.approval("whiteboard_remove")["approvalId"], False)
        turn.finish()
        assert turn.activities()[-1]["status"] == "denied" and objects(port) == [original, added]
        turn = Turn(port, source, "read", mode="read")
        turn.finish()
        assert names(requests["read"][0]) == {"recall", "whiteboard_read"}
        assert [event["status"] for event in turn.activities()] == ["running", "done", "denied"]
        assert objects(port) == [original, added]

        for name in ("wrong-author", "wrong-thread"):
            turn = Turn(port, source, name)
            turn.finish()
            assert [event["status"] for event in turn.activities()] == ["failed"]
        turn = Turn(port, source, "wrong-anchor")
        assert turn.invoke("tools:approve", turn.approval("whiteboard_add")["approvalId"], True)
        turn.finish()
        assert turn.activities()[-1]["status"] == "failed"
        assert objects(port) == [original, added] and objects(port, "other") == [other]

        turn = Turn(port, source, "update")
        assert turn.invoke("tools:approve", turn.approval("whiteboard_update")["approvalId"], True)
        turn.finish()
        retained = [{**original, "x": 12.25, "y": -3}, added]
        assert objects(port) == retained
        turn = Turn(port, source, "full-remove", thread="full", mode="full")
        turn.finish()
        assert [event["status"] for event in turn.activities()] == ["running", "done"]
        assert objects(port, "full") == [] and "the person had put there" in turn.activities()[-1]["result"]

        turn = Turn(port, source, "toggle")
        pending = turn.approval("whiteboard_add")
        bridge(port, "whiteboard:set-enabled", False)
        assert turn.invoke("tools:approve", pending["approvalId"], True)
        turn.finish()
        assert turn.activities()[-1]["status"] == "denied"
        assert names(requests["toggle"][-1]) == TOOLS
        bridge(port, "whiteboard:set-enabled", True)
        turn = Turn(port, source, "delete", thread="gone")
        pending = turn.approval("whiteboard_add")
        state = bridge(port, "conversations:load")
        bridge(port, "conversations:save", {**state, "threads": [item for item in state["threads"] if item["id"] != "gone"]})
        assert turn.invoke("tools:approve", pending["approvalId"], True)
        turn.finish()
        assert turn.activities()[-1]["status"] == "failed" and not (root / "profile" / "whiteboard-gone.json").exists()

        bridge(port, "memory:settings", {"enabled": False})
        Turn(port, source, "memory-off").finish()
        Turn(port, source, "no-tools", tools=False).finish()
        assert names(requests["memory-off"][0]) == BOARD_TOOLS and not names(requests["no-tools"][0])

    with server(root, package) as port:
        assert objects(port) == retained and objects(port, "other") == [other]
        assert stat.S_IMODE((root / "profile" / "whiteboard-primary.json").stat().st_mode) == 0o600


def run_hosted(root, package):
    requests = {"messages": [], "responses": []}

    class Source(BaseHTTPRequestHandler):
        def log_message(self, *_args):
            pass

        def document(self, doc):
            data = json.dumps(doc).encode()
            self.send_response(200)
            self.send_header("Content-Type", "application/json")
            self.send_header("Content-Length", str(len(data)))
            self.end_headers()
            self.wfile.write(data)

        def do_GET(self):
            model = CLAUDE_MODEL if self.headers.get("x-api-key") == CLAUDE_KEY else RESPONSES_MODEL
            self.document({"data": [{"id": model}], "has_more": False})

        def do_POST(self):
            path = self.path.rsplit("/", 1)[-1]
            assert path in requests
            received = requests[path]
            received.append(json.loads(self.rfile.read(int(self.headers["Content-Length"]))))
            first = len(received) == 1
            if path == "responses":
                self.document(response([response_call("read", "whiteboard_read")] if first else [answer("Read.", "msg_done")]))
            else:
                content = [usage("toolu_read", "whiteboard_read")] if first else [{"type": "text", "text": "Read."}]
                self.document({"type": "message", "content": content, "stop_reason": "tool_use" if first else "end_turn"})

    with tls_server(root, Source) as (endpoint, _), server(root, package) as port:
        create_threads(port, "primary")
        bridge(port, "whiteboard:set-enabled", True)
        person_note(port, "primary", "sample", "Transport fixture")
        base = f"https://localhost:{endpoint}/v1"
        config = {"baseUrl": base, "protocol": "anthropic-messages", "apiKey": CLAUDE_KEY}
        models = bridge(port, "providers:probe", config)
        anthropic = bridge(port, "providers:add", {
            **config, "id": "whiteboard-messages", "name": "Whiteboard Messages", "kind": "anthropic",
            "supportsStreaming": True, "models": models["models"],
        })
        responses = add_hosted(port, base, "openai-responses", "whiteboard-responses")
        for protocol, source in (("messages", anthropic), ("responses", responses)):
            turn = Turn(port, source, protocol)
            turn.finish()
            initial, replay = requests[protocol]
            assert {item["name"] for item in initial["tools"]} == TOOLS | BOARD_TOOLS
            assert "Transport fixture" in json.dumps(replay)
            assert [event["status"] for event in turn.activities()] == ["running", "done"]


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--package", type=Path, help="Test a relocated standalone ELF bundle.")
    options = parser.parse_args()
    package = options.package.resolve() if options.package else None
    with tempfile.TemporaryDirectory(prefix="antimatter-whiteboard-tools-") as temporary:
        for check in (run_chat, run_hosted):
            room = Path(temporary) / check.__name__
            room.mkdir()
            check(room, package)
    print("Model Whiteboard scope, author, approvals, live access, restart, and three chat protocols passed.")
