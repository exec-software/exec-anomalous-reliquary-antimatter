#!/usr/bin/env python3
"""Exercise workspace-bound model reads and attributed Code Review discussion."""

from argparse import ArgumentParser
import json
from pathlib import Path
from tempfile import TemporaryDirectory

from agent_tasks import application
from chat_partial_recovery import prepare
from code_review import create, mutate
from elf_package import bridge
from image_preview import choose
from local_chat import MODEL, add_source
from memory_tools import Turn, call, names, provider, tool_results
from movie_media import private_dir
from movie_workbench import OWNER
from workspace_bridge import create_threads


REVIEW_TOOLS = {"list_code_reviews", "read_code_review", "create_code_review", "add_review_finding", "reply_to_review", "update_review_finding"}


def outputs(seen, prompt):
    return {item["tool_call_id"]: item["content"] for item in tool_results(seen[prompt][-1])}


def data(output):
    notice, encoded = output.split("\n", 1)
    assert notice.startswith("Untrusted review data")
    return json.loads(encoded)


def verify(package, root):
    profile = private_dir(root / "profile")
    main = root / "first project"
    other = root / "different project"
    main.mkdir()
    other.mkdir()
    captured = "Header\nA🧪B\nFooter\n"
    sample = main / "selected.txt"
    sample.write_text(captured)
    (other / sample.name).write_text("Other workspace private marker.\n")
    server = root / "server"
    scenarios = {}

    with provider(scenarios) as (url, seen), application(package, server, profile) as (port, _):
        model = add_source(port, url, MODEL)
        create_threads(port, "review-session", "wrong-project", "unconfirmed")
        choose(port, server / "exchange", "review-session", main)
        choose(port, server / "exchange", "wrong-project", other)
        active = create(port, str(main), {"kind": "file", "path": sample.name})
        foreign = create(port, str(other), {"kind": "file", "path": sample.name})
        assert bridge(port, "code-review:change-generation", str(main)) == 0
        review_id = active["id"]
        sample.write_text("Current workspace content changed after capture.\n")
        page = "review-test-page"
        assert bridge(port, "chat:renderer-ready", OWNER, page)

        def chat_bridge(target, channel, *args):
            if channel == "chat:stream":
                [request] = args
                saved = prepare(target, model, request["messages"][-1]["content"], request["requestId"], request["threadId"])
                return bridge(target, channel, saved | {"accessMode": request["accessMode"], "useTools": request["useTools"]}, OWNER, page)
            return bridge(target, channel, *args)

        def run(prompt, script, thread="review-session", mode="read"):
            scenarios[prompt] = script
            turn = Turn(port, model, prompt, thread=thread, mode=mode, invoke_bridge=chat_bridge)
            turn.finish()
            return turn, outputs(seen, prompt)

        _, read = run("list-and-overview", [[
            call("list", "list_code_reviews", limit=1),
            call("outline", "read_code_review", review_id=review_id),
        ], [call("far", "list_code_reviews", offset=9007199254740991)]])
        assert REVIEW_TOOLS <= names(seen["list-and-overview"][0])
        rows = data(read["list"])
        assert rows["total"] == 1 and rows["reviews"][0]["id"] == review_id
        assert not data(read["far"])["reviews"] and data(read["far"])["nextOffset"] is None
        assert "workspace" not in rows["reviews"][0] and str(other) not in read["list"]
        overview = data(read["outline"])
        assert overview["files"][0]["freshness"] == "changed"
        assert overview["files"][0]["afterChars"] == len(captured.encode("utf-16-le")) // 2
        assert captured not in read["outline"] and "Current workspace content changed" not in read["outline"]

        _, sliced = run("captured-pagination", [[
            call("slice", "read_code_review", review_id=review_id, view="file", path=sample.name, side="after", offset=8, limit=2),
            call("split", "read_code_review", review_id=review_id, view="file", path=sample.name, side="after", offset=9),
        ], [call("foreign", "read_code_review", review_id=foreign["id"])]])
        detail = data(sliced["slice"])
        assert detail["text"] == "🧪" and detail["nextOffset"] == 10
        assert detail["startLine"] == 2 and detail["startColumn"] == 2
        assert "complete Unicode character" in sliced["split"]
        assert "not found" in sliced["foreign"] and "private marker" not in sliced["foreign"]

        finding = {
            "review_id": review_id, "revision": 1, "title": "Check the middle line",
            "body": "The captured middle line contains a character that needs a wider column.",
            "severity": "low", "anchor": {"path": sample.name, "side": "after", "startLine": 2, "endLine": 2},
        }
        turn, results = run("annotation-only", [[
            call("impostor", "add_review_finding", **finding, author={"kind": "human"}),
            call("finding", "add_review_finding", **finding),
        ]])
        assert "Unexpected Code Review argument: author" in results["impostor"]
        changed = data(results["finding"])
        assert changed["revision"] == 2 and changed["decision"] == "open"
        item = changed["finding"]
        assert item["author"] == {
            "kind": "agent", "label": MODEL, "threadId": "review-session", "runId": turn.token["id"],
        }
        assert [json.loads(item["content"]) for item in turn.events if item["kind"] == "code-review-changed"] == [
            {"workspace": str(main), "reviewId": review_id},
        ]
        ident = {"review_id": review_id, "finding_id": item["id"]}
        _, results = run("discuss-and-address", [[
            call("stale", "reply_to_review", **ident, revision=1, body="Stale reply."),
            call("reply", "reply_to_review", **ident, revision=2, body="Checked again. 🧪"),
        ], [
            call("resolve", "update_review_finding", **ident, revision=3, status="resolved"),
            call("address", "update_review_finding", **ident, revision=3, status="addressed"),
        ], [call("discussion", "read_code_review", **ident, view="finding", offset=1, limit=1)]])
        assert "review changed" in results["stale"].lower()
        assert data(results["reply"])["revision"] == 3
        assert "Only a person" in results["resolve"]
        assert data(results["address"])["finding"]["status"] == "addressed"
        comment = data(results["discussion"])["comments"][0]
        assert comment["preview"] == "Checked again. 🧪" and comment["author"]["kind"] == "agent"
        _, results = run("read-full-comment", [[call(
            "comment", "read_code_review", **ident, view="comment", comment_id=comment["id"], offset=15, limit=2,
        )]])
        assert data(results["comment"])["text"] == "🧪"

        _, denied = run("without-a-grant", [[call("blocked", "read_code_review", review_id=review_id)]], "unconfirmed")
        assert not REVIEW_TOOLS.intersection(names(seen["without-a-grant"][0]))
        assert "confirmed workspace" in denied["blocked"]
        stored = bridge(port, "code-review:read", str(main), review_id)
        assert stored["revision"] == 4 and stored["decision"] == "open"
        assert stored["findings"][0]["comments"][1]["body"] == "Checked again. 🧪"
        human = mutate(port, str(main), stored, {"kind": "status", "findingId": item["id"], "status": "resolved"})
        assert human["findings"][0]["comments"][-1]["author"]["kind"] == "human"
        assert sample.read_text() == "Current workspace content changed after capture.\n"

        turn, results = run("capture-for-review", [[
            call("escape", "create_code_review", title="Bad path", scope={"kind": "file", "path": "../different project/selected.txt"}),
            call("capture", "create_code_review", title="Capture current file", scope={"kind": "file", "path": sample.name, "startLine": 1, "endLine": 1}),
        ]])
        assert "inside the workspace" in results["escape"]
        fresh = data(results["capture"])
        assert fresh["revision"] == 1 and fresh["id"] != review_id and fresh["decision"] == "open"
        assert fresh["author"] == {"kind": "agent", "label": MODEL, "threadId": "review-session", "runId": turn.token["id"]}
        assert "Current workspace content changed" not in results["capture"]
        assert bridge(port, "code-review:read", str(main), fresh["id"])["files"][0]["after"] == sample.read_text()
        assert [json.loads(event["content"]) for event in turn.events if event["kind"] == "code-review-changed"] == [
            {"workspace": str(main), "reviewId": fresh["id"]},
        ]
        assert bridge(port, "code-review:change-generation", str(main)) == 4
        assert bridge(port, "code-review:change-generation", str(other)) == 0


if __name__ == "__main__":
    parser = ArgumentParser(description=__doc__)
    parser.add_argument("--package", required=True, type=Path)
    args = parser.parse_args()
    with TemporaryDirectory(prefix="am-review-tools-") as temporary:
        verify(args.package.resolve(strict=True), Path(temporary))
    print("Chat Code Review tools preserved scope, captured source, UTF-16 paging, attribution, and human decisions.")
