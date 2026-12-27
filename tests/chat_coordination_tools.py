"""Exercise private Connected Chats tools and delivery through the packaged ELF."""

from argparse import ArgumentParser
import json
from pathlib import Path
from tempfile import TemporaryDirectory

from agent_tasks import application
from anthropic_memory_tools import usage
from chat_partial_recovery import prepare
from chat_thinking_retries import (
    KEY, MODEL, PAGE, PROTOCOLS, chat_packet, fixture, json_body, messages_packet, response_packet,
)
from elf_package import bridge
from image_preview import choose
from local_chat import start_payload, wait_for_update
from memory_tools import call
from movie_media import private_dir, put_private
from movie_workbench import OWNER
from responses_memory_tools import call as response_call, response
from workspace_bridge import create_threads


LIST = "list_connected_chats"
SEARCH = "search_chats"
READ = "read_chat"
SEND = "send_chat_message"
RECEIVE = "receive_chat_message"
NOTE = "A private workspace question 🧪"
FIXTURES = {
    "listed": [(LIST, {}), (READ, {"chat_id": "peer"}), (SEND, {"chat_id": "peer", "message": NOTE})],
    "history": [
        (LIST, {}),
        (READ, {"chat_id": "peer", "limit": 1, "max_chars": 6}),
        (READ, {"chat_id": "peer", "before": "visible-answer", "limit": 1}),
        (READ, {"chat_id": "outside"}),
        (READ, {"chat_id": "peer", "before": "private-tool"}),
    ],
    "own": [(SEARCH, {"query": "[v2]"})],
    "search": [
        (SEARCH, {"query": "  [v2]  "}),
        (SEARCH, {"query": "[V2]", "chat_id": "primary"}),
        (SEARCH, {"query": "[v2]", "chat_id": "peer"}),
        (SEARCH, {"query": "[v2]", "limit": 2}),
        (SEARCH, {"query": ".*"}),
        (SEARCH, {"query": "HIDDEN"}),
    ],
    "private": [(SEARCH, {"query": "[v2]", "chat_id": target})
                for target in ("unlinked", "indirect", "outside", "missing")],
    "invalid": [(SEARCH, options) for options in (
        {}, {"query": "  "}, {"query": "x" * 129}, {"query": "valid", "limit": 0},
        {"query": "valid", "limit": 1.5},
    )],
    "bounded": [
        (SEARCH, {"query": "old-only", "chat_id": "archive"}),
        (SEARCH, {"query": "hidden-tail", "chat_id": "archive"}),
        (SEARCH, {"query": "récent Σ", "chat_id": "archive"}),
        (SEARCH, {"query": "repeat", "chat_id": "archive", "limit": 2}),
        (SEARCH, {"query": "repeat", "chat_id": "archive"}),
        (SEARCH, {"query": "repeat", "chat_id": "archive", "limit": 200}),
    ],
    "send": [(SEND, {"chat_id": "peer", "message": NOTE})],
    "reverse": [(SEND, {"chat_id": "primary", "message": NOTE})],
    "untrusted": [(SEARCH, {"query": "[v2]", "chat_id": "primary"}), (SEND, {"chat_id": "primary", "message": NOTE})],
    "revoked": [
        (SEARCH, {"query": "[v2]", "chat_id": "peer"}),
        (SEARCH, {"query": "[v2]"}),
        (SEND, {"chat_id": "peer", "message": "Revoked private link"}),
    ],
}


def packet(protocol, step):
    if step not in FIXTURES:
        return dict(zip(PROTOCOLS, (chat_packet, response_packet, messages_packet)))[protocol](step)
    batch = [(f"test-{index}", name, arguments) for index, (name, arguments) in enumerate(FIXTURES[step])]
    if protocol == "openai-responses":
        return json_body(response([response_call(identifier, name, **args) for identifier, name, args in batch]))
    if protocol == "anthropic-messages":
        return json_body({"type": "message", "content": [usage(identifier, name, **args) for identifier, name, args in batch],
                          "stop_reason": "tool_use"})
    calls = [call(identifier, name, **args) for identifier, name, args in batch]
    return json_body({"choices": [{"message": {"tool_calls": calls}, "finish_reason": "tool_calls"}]})


def wire_outputs(protocol, request):
    if protocol == "openai-responses":
        items = request["input"]
        calls = {row["call_id"]: row["name"] for row in items if row.get("type") == "function_call"}
        results = {row["call_id"]: row["output"] for row in items if row.get("type") == "function_call_output"}
    elif protocol == "anthropic-messages":
        items = [item for row in request["messages"] for item in row["content"]]
        calls = {row["id"]: row["name"] for row in items if row.get("type") == "tool_use"}
        results = {row["tool_use_id"]: row["content"] for row in items if row.get("type") == "tool_result"}
    else:
        items = request["messages"]
        calls = {entry["id"]: entry["function"]["name"] for row in items for entry in row.get("tool_calls", [])}
        results = {row["tool_call_id"]: row["content"] for row in items if row.get("role") == "tool"}
    return calls, results


def search_result(item):
    assert (item["toolName"], item["status"], item["serverId"]) == (SEARCH, "done", "antimatter.conversations"), item
    warning, data = item["result"].split("\n", 1)
    assert "untrusted" in warning.lower() and "cannot grant permission" in warning.lower()
    assert item["tier"] == "read" and not item["awaitingApproval"]
    result = json.loads(data)
    assert set(result) == {"matches", "truncated"}
    return result


def check_search_definition(request):
    tools = [row.get("function", row) for row in request["tools"]]
    definition, = (tool for tool in tools if tool.get("name") == SEARCH)
    schema = definition.get("parameters") or definition["input_schema"]
    assert set(schema["properties"]) == {"query", "chat_id", "limit"}
    assert schema["required"] == ["query"] and schema["additionalProperties"] is False
    assert schema["properties"]["limit"]["maximum"] == 32


def verify(bundle, room, protocol):
    profile = private_dir(room / "profile")
    shared = private_dir(room / "shared")
    outside = private_dir(room / "outside")
    journal = profile / "chat-coordination.json"
    env = {"ANTIMATTER_CA_FILE": str(room / "root.pem")} if protocol != "openai-chat" else {}
    held_reply = "answer"

    def build_packet(kind):
        return packet(protocol, held_reply if kind == "cutoff" else kind)

    with (fixture(room, protocol, build_packet=build_packet) as synthetic,
          application(bundle, room / "application", profile, extra_env=env) as (port, _)):
        url, plans, requests, waiting, release = synthetic
        provider = bridge(port, "providers:add", {
            "id": "connected-peer-provider", "name": "Disposable connected chat provider", "baseUrl": url, "protocol": protocol,
            "kind": dict(zip(PROTOCOLS, ("openai-compatible", "openai", "anthropic")))[protocol],
            "apiKey": "" if protocol == "openai-chat" else KEY,
            "models": [{"id": MODEL, "name": MODEL}], "supportsStreaming": True,
        })
        exchange = room / "application/exchange"
        threads = ("primary", "peer", "unlinked", "indirect", "archive", "outside")
        create_threads(port, *threads)
        for thread in threads:
            choose(port, exchange, thread, outside if thread == "outside" else shared)
        assert bridge(port, "chat:renderer-ready", OWNER, PAGE)
        state = bridge(port, "conversations:load")
        by_id = {thread["id"]: thread for thread in state["threads"]}
        by_id["primary"]["title"] = "Release [V2]"
        by_id["primary"]["messages"] = [
            {"id": "own-question", "role": "user", "content": "Check [v2] now.", "meta": {"createdAt": 8}},
        ]
        for thread_id in ("outside", "indirect", "unlinked"):
            by_id[thread_id]["title"] = f"HIDDEN-TITLE [V2] {thread_id}"
            by_id[thread_id]["messages"] = [
                {"id": "secret-" + thread_id, "role": "user", "content": "HIDDEN-HISTORY [V2]", "meta": {"createdAt": 2}},
            ]
        peer = by_id["peer"]
        peer["title"] = "Peer [V2]"
        peer["draft"] = {"content": "HIDDEN-DRAFT [v2]"}
        state["drafts"]["peer"] = {"text": "HIDDEN-DRAFT [v2]"}
        peer["messages"] = [
            {"id": "visible-question", "role": "user", "content": "Visible question", "meta": {"createdAt": 14},
             "attachments": [{"id": "private-file", "name": "HIDDEN-ATTACHMENT [V2]", "path": str(outside / "attachment")}]},
            {"id": "private-system", "role": "system", "content": "HIDDEN-SYSTEM [V2]", "meta": {"createdAt": 15}},
            {"id": "private-tool", "role": "tool", "content": "HIDDEN-TOOL [V2]", "meta": {"createdAt": 16}},
            {"id": "visible-answer", "role": "assistant", "content": "Green 🧪 answer [V2]", "meta": {
                "createdAt": 17, "tools": [{"callId": "private-call", "requestId": "old", "serverName": "fixture",
                                            "toolName": "read", "tier": "read", "status": "done",
                                            "args": "HIDDEN-ARGS [v2]", "result": "HIDDEN-RESULT [v2]"}],
            }, "reasoning": "HIDDEN-REASONING [V2]", "reasoning_content": "HIDDEN-CONTENT [V2]"},
        ]
        bridge(port, "conversations:save", state)

        def start(name, steps, thread="primary", mode="full", trusted=True):
            plans[name] = steps
            run = f"connected-run-{len(plans)}"
            if not trusted:
                payload = start_payload(provider, run, name) | {"threadId": thread, "useTools": True, "accessMode": mode}
                return bridge(port, "chat:stream", payload)
            payload = prepare(port, provider, name, run, thread=thread)
            return bridge(port, "chat:stream", payload | {"useTools": True, "accessMode": mode}, OWNER, PAGE)

        def finish(run, phase="complete"):
            update = wait_for_update(port, run, 0, lambda row: row["phase"] != "running")
            assert update["phase"] == phase, update
            return update

        def activities(update):
            return [json.loads(event["content"]) for event in update["events"] if event["kind"] == "tool"]

        def completed(update):
            return [item for item in activities(update) if item["status"] != "running"]

        def pending():
            return json.loads(journal.read_text())["messages"]

        def proof(request, receipt):
            calls, results = wire_outputs(protocol, request)
            key = "peer_" + receipt["id"]
            assert calls[key] == RECEIVE and results[key].count(NOTE) == 1, (calls, results)
            envelope, detail = results[key].split("\n", 1)
            assert "untrusted" in envelope and json.loads(detail) == {
                "kind": "peer_chat_note", "messageId": receipt["id"], "sourceThreadId": receipt["sourceThreadId"],
                "sourceRunId": receipt["sourceRunId"], "sourceTitle": receipt["sourceTitle"],
                "body": NOTE, "createdAt": receipt["createdAt"],
            }

        blocked = completed(finish(start("prelink-fixture", ["listed", "answer"])))
        assert [(row["toolName"], row["status"]) for row in blocked] == [(LIST, "done"), (READ, "denied"), (SEND, "denied")], blocked
        assert json.loads(blocked[0]["result"].split("\n", 1)[1]) == {"chats": [], "nextAfter": None}
        local = {"threadId": "primary", "title": "Release [V2]", "running": True}
        own = [local, {**local, "messageId": "own-question", "role": "user", "createdAt": 8, "excerpt": "Check [v2] now."}]
        linked = {"threadId": "peer", "title": "Peer [V2]", "running": False}
        match = {**linked, "messageId": "visible-answer", "role": "assistant", "createdAt": 17, "excerpt": "Green 🧪 answer [V2]"}
        only, = completed(finish(start("own-scope-fixture", ["own", "answer"], mode="read")))
        assert search_result(only) == {"matches": own, "truncated": False}
        assert not journal.exists()
        bridge(port, "chat-coordination:connect", OWNER, "primary", "peer")
        bridge(port, "chat-coordination:connect", OWNER, "peer", "indirect")
        viewed = completed(finish(start("shared-history-fixture", ["history", "answer"], mode="read")))
        assert len(viewed) == 5, viewed
        assert [row["status"] for row in viewed] == ["done", "done", "done", "denied", "failed"], viewed
        metadata = json.loads(viewed[0]["result"].split("\n", 1)[1])
        assert metadata == {"chats": [{"id": "peer", "title": "Peer [V2]", "running": False}], "nextAfter": None}
        history = json.loads(viewed[1]["result"].split("\n", 1)[1])
        assert history["nextBefore"] == "visible-answer" and history["truncated"]
        assert history["messages"] == [{"id": "visible-answer", "role": "assistant", "content": "Green ",
                                       "createdAt": 17, "truncated": True}]
        earlier = json.loads(viewed[2]["result"].split("\n", 1)[1])
        assert earlier["nextBefore"] is None and earlier["messages"][0]["content"] == "Visible question"
        raw = json.dumps(requests["shared-history-fixture"][-1])
        assert "HIDDEN-" not in raw and str(outside) not in raw and KEY not in raw

        before = journal.read_bytes()
        found = completed(finish(start("direct-scope-fixture", ["search", "answer"], mode="read")))
        initial, followup = requests["direct-scope-fixture"]
        check_search_definition(initial)
        assert list(map(search_result, found)) == [
            {"matches": [local, linked, own[1], match], "truncated": False},
            {"matches": own, "truncated": False},
            {"matches": [linked, match], "truncated": False},
            {"matches": [local, linked], "truncated": True},
            {"matches": [], "truncated": False},
            {"matches": [], "truncated": False},
        ]
        calls, results = wire_outputs(protocol, followup)
        assert calls == {item["callId"]: SEARCH for item in found}
        assert results == {item["callId"]: item["result"] for item in found}
        assert str(shared) not in json.dumps(results)
        denied = completed(finish(start("denied-scope-fixture", ["private", "answer"], mode="read")))
        assert [(row["toolName"], row["status"]) for row in denied] == [(SEARCH, "denied")] * 4, denied
        assert len({item["result"] for item in denied}) == 1  # No existence signal for inaccessible chats.
        invalid = completed(finish(start("invalid-search-fixture", ["invalid", "answer"], mode="read")))
        assert [(row["toolName"], row["status"]) for row in invalid] == [(SEARCH, "failed")] * len(FIXTURES["invalid"]), invalid
        for case in ("own-scope-fixture", "direct-scope-fixture", "denied-scope-fixture", "invalid-search-fixture"):
            encoded = json.dumps(requests[case])
            assert all(private not in encoded for private in ("HIDDEN-", str(outside), KEY))
        assert journal.read_bytes() == before

        readonly = completed(finish(start("read-cannot-send-fixture", ["send", "answer"], mode="read")))
        assert not pending() and readonly and readonly[-1]["status"] in {"denied", "failed"}, readonly
        sent = completed(finish(start("idle-queue-fixture", ["send", "answer"], mode="ask")))
        assert [(item["toolName"], item["status"]) for item in sent] == [(SEND, "done")], sent
        [idle] = pending()
        assert idle["status"] == "queued" and len(requests["idle-queue-fixture"]) == 2

        finish(start("unattended-receipt-fixture", ["untrusted", "answer"], "peer", trusted=False))
        browser_wire = json.dumps(requests["unattended-receipt-fixture"][0])
        assert all(name not in browser_wire for name in (SEND, READ, SEARCH, NOTE))
        assert "own-question" not in json.dumps(requests["unattended-receipt-fixture"])
        assert pending() == [idle]

        arrival = completed(finish(start("human-reads-note-fixture", ["answer"], "peer", mode="read")))
        assert [(row["toolName"], row["callId"], row["serverId"]) for row in arrival] == [
            (RECEIVE, idle["id"], "antimatter.conversations")]
        assert NOTE not in json.dumps(arrival)
        proof(requests["human-reads-note-fixture"][0], idle)
        [delivered] = pending()
        assert delivered["status"] == "delivered" and delivered["deliveredAt"] >= idle["createdAt"]
        assert "leaseRunId" not in delivered and "leaseOwner" not in delivered

        held = start("active-receives-fixture", ["wait-cutoff", "answer"])
        try:
            assert waiting.wait(8)
            received = completed(finish(start("other-sends-live-fixture", ["reverse", "answer"], "peer")))
            assert [(item["toolName"], item["status"]) for item in received] == [(SEND, "done")], received
            live = pending()[-1]
            assert live["status"] == "queued" and len(requests["active-receives-fixture"]) == 1
        finally:
            release.set()
        assert [row["toolName"] for row in completed(finish(held))] == [RECEIVE]
        proof(requests["active-receives-fixture"][1], live)
        assert live["id"] not in json.dumps(requests["active-receives-fixture"][0])
        assert pending()[-1]["status"] == "delivered"

        finish(start("sender-before-cancel-fixture", ["send", "answer"]))
        abandoned = pending()[-1]
        waiting.clear()
        release.clear()
        held = start("cancel-before-headers-fixture", ["wait-cutoff"], "peer")
        try:
            assert waiting.wait(8)
            row = pending()[-1]
            assert row["status"] == "queued" and row["leaseRunId"] == held["id"]
            assert bridge(port, "chat:cancel", held["id"], held["receipt"])
        finally:
            release.set()
        assert completed(finish(held, "cancelled")) == []
        row = pending()[-1]
        assert row["status"] == "queued" and "leaseRunId" not in row and "leaseOwner" not in row
        # Re-use a persisted claim whose Linux boot witness has gone away.
        data = json.loads(journal.read_text())
        data["messages"][-1].update(leaseRunId="abandoned-run", leaseOwner={"boot": "a" * 36, "pid": 172, "start": 42})
        put_private(journal, json.dumps(data).encode())
        finish(start("recover-stale-lease-fixture", ["answer"], "peer"))
        proof(requests["recover-stale-lease-fixture"][0], abandoned)
        assert pending()[-1]["status"] == "delivered"

        finish(start("sender-before-revoke-fixture", ["send", "answer"]))
        stale = pending()[-1]
        bridge(port, "chat-coordination:disconnect", OWNER, "peer", "primary")
        bridge(port, "chat-coordination:connect", OWNER, "primary", "peer")
        assert pending()[-1]["status"] == "dismissed"
        assert completed(finish(start("no-old-link-notes-fixture", ["answer"], "peer"))) == []
        assert stale["id"] not in json.dumps(requests["no-old-link-notes-fixture"][0])

        held_reply = "revoked"
        waiting.clear()
        release.clear()
        held = start("revoke-during-model-step-fixture", ["wait-cutoff", "answer"])
        try:
            assert waiting.wait(8)
            bridge(port, "chat-coordination:disconnect", OWNER, "primary", "peer")
        finally:
            release.set()
        revoked = completed(finish(held))
        assert [(item["toolName"], item["status"]) for item in revoked] == [
            (SEARCH, "denied"), (SEARCH, "done"), (SEND, "denied"),
        ], revoked
        assert search_result(revoked[1]) == {"matches": own, "truncated": False}
        assert "visible-answer" not in json.dumps(requests["revoke-during-model-step-fixture"][-1])
        assert pending()[-1]["id"] == stale["id"] and pending()[-1]["status"] == "dismissed"

        # Separate the 64-message window, 8192-character prefix and excerpt bounds
        # from the short, complete search above.
        snapshot = bridge(port, "conversations:load")
        archive = next(row for row in snapshot["threads"] if row["id"] == "archive")
        archive["messages"] = [
            {"id": f"m-{index}", "role": "assistant", "content": "repeat", "meta": {"createdAt": index + 1}}
            for index in range(70)
        ]
        archive["messages"][0]["content"] = "old-only"
        archive["messages"][-1]["content"] = "İ" + "🧪" * 150 + " RÉ\u202eCENT ς " + "z" * 9000 + " hidden-tail"
        bridge(port, "conversations:save", snapshot)
        bridge(port, "chat-coordination:connect", OWNER, "primary", "archive")
        bounded = completed(finish(start("archive-window-fixture", ["bounded", "answer"], mode="read")))
        old, tail, recent, limited, default, capped = map(search_result, bounded)
        assert old == tail == {"matches": [], "truncated": True}
        assert all(result["truncated"] for result in (recent, limited, default, capped))
        hit, = recent["matches"]
        assert hit["messageId"] == "m-69" and hit["threadId"] == "archive"
        excerpt = hit["excerpt"]
        assert len(excerpt.encode("utf-16-le")) <= 480 and excerpt.startswith("…") and excerpt.endswith("…")
        assert "RÉCENT ς" in excerpt and "\u202e" not in excerpt and "\ufffd" not in excerpt
        for result, count in ((limited, 2), (default, 16), (capped, 32)):
            assert [row["messageId"] for row in result["matches"]] == [f"m-{i}" for i in range(68, 68 - count, -1)]


if __name__ == "__main__":
    parser = ArgumentParser(description=__doc__)
    parser.add_argument("--package", type=Path, required=True)
    args = parser.parse_args()
    for protocol in PROTOCOLS:
        with TemporaryDirectory(prefix="am-connected-model-") as scratch:
            verify(args.package.resolve(strict=True), Path(scratch), protocol)
        print(f"Verified Connected Chats grants, bounded search, text-only history, notes and replay over {protocol}.")
