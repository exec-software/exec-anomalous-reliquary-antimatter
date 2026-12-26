"""Verify the pinned parent workspace of a delegated Agent in the ELF package."""

from argparse import ArgumentParser
from contextlib import contextmanager, suppress
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
import json
from pathlib import Path
import shutil
import subprocess
from tempfile import TemporaryDirectory
from threading import Event, Thread

from agent_tasks import add_provider, application, create_agent
from chat_agent_reply import Turn, switch, task_rows
from desktop_window_actions import until
from elf_package import bridge, private_env
from image_preview import choose
from local_chat import MODEL, add_source
from memory_tools import call, names, tool_results
from movie_media import private_dir, put_private
from movie_workbench import OWNER
from workspace_bridge import create_threads


READS = {"read_file", "list_directory", "workspace_info", "file_info",
         "find_files", "search_text", "git_log", "git_status", "git_diff"}
REVIEW = {"list_code_reviews", "read_code_review", "create_code_review",
          "add_review_finding", "reply_to_review", "update_review_finding"}
CASES = {
    "default": "Use the Agent default workspace tools.",
    "restricted": "Use the Agent's explicit read tool.",
    "granted": "Read the specifically allowed folder using an Agent.",
    "overflow": "Read enough synthetic files to exceed the saved activity budget.",
    "other": "Read in the independently confirmed conversation.",
    "profile": "Change the Agent profile before its first tool use.",
    "registry": "Replace the Agent profile directory before the first read.",
    "root": "Replace the owning workspace while this Agent is working.",
    "owner": "Retire the originating desktop page before the Agent's first read.",
    "ancestor": "Read in a folder containing the private profile.",
}
AGENTS = {"default": "empty-profile", "restricted": "limited-profile", "granted": "limited-profile", "other": "limited-profile",
          "overflow": "limited-profile", "profile": "change-profile", "registry": "limited-profile", "root": "limited-profile", "owner": "limited-profile", "ancestor": "empty-profile"}
BRIEFS = {key: f"Synthetic child case {key}" for key in CASES}


@contextmanager
def synthetic_inference(outside):
    held = {key: Event() for key in ("default", "profile", "registry", "root", "owner")}
    release = {key: Event() for key in held}
    seen = {}

    class Provider(BaseHTTPRequestHandler):
        def log_message(self, *_):
            pass

        def do_GET(self):
            assert self.path == "/v1/models"
            body = json.dumps({"data": [{"id": MODEL, "name": "Fixture workspace model"}]}).encode()
            self.send_response(200)
            self.send_header("Content-Type", "application/json")
            self.send_header("Content-Length", str(len(body)))
            self.end_headers()
            self.wfile.write(body)

        def do_POST(self):
            assert self.path == "/v1/chat/completions" and self.headers.get("Authorization") is None
            request = json.loads(self.rfile.read(int(self.headers["Content-Length"])))
            user = [row["content"] for row in request["messages"] if row["role"] == "user"]
            assert request["stream"] is True and request["model"] == MODEL
            prompt = user[0]
            rounds = seen.setdefault(prompt, [])
            rounds.append(request)
            phase = len(rounds)
            self.send_response(200)
            self.send_header("Content-Type", "text/event-stream")
            self.end_headers()

            def finish(delta, ending="stop"):
                body = json.dumps({"choices": [{"delta": delta, "finish_reason": ending}]}, ensure_ascii=False)
                self.wfile.write(f"data: {body}\n\ndata: [DONE]\n\n".encode())
                self.wfile.flush()

            def tools(*calls):
                finish({"tool_calls": [entry | {"index": index} for index, entry in enumerate(calls)]}, "tool_calls")

            with suppress(BrokenPipeError, ConnectionResetError):
                parent = next((key for key, value in CASES.items() if value == prompt), None)
                if parent is not None:
                    if phase == 1:
                        assert "start_agent" in names(request)
                        tools(call("start-reader", "start_agent", agent=AGENTS[parent], task=BRIEFS[parent]))
                    elif phase == 2:
                        [started] = tool_results(request)
                        assert started["content"].startswith("Started ")
                        finish({})
                    else:
                        assert phase == 3 and parent not in ("root", "owner")
                        [report] = [note for note in user if note.startswith("Antimatter:")]
                        if parent in ("profile", "registry"):
                            assert "workspace or profile authorization changed" in report
                        else:
                            assert f"COMPLETE-{parent}" in report
                        assert all(line not in report for line in ("NEIGHBOR-ONLY", "REPLACEMENT-ONLY", "ORIGIN-FIRST", "LONG-TAIL-PRIVATE"))
                        finish({"content": f"Parent finished {parent}."})
                    return

                child = next(key for key, value in BRIEFS.items() if value == prompt)
                assert user == [prompt]
                offered = names(request)
                expected = READS | REVIEW if child == "default" else set() if child == "ancestor" else {"read_file"}
                assert offered == expected
                if phase == 1 and child in held and child != "profile":
                    held[child].set()
                    assert release[child].wait(20)
                if child == "ancestor":
                    assert phase == 1
                    finish({"content": "COMPLETE-ancestor"})
                    return
                if child in ("registry", "root", "owner"):
                    assert phase == 1
                    tools(call("stale-read", "read_file", path="scope.txt"))
                    return

                outcomes = {row["tool_call_id"]: row["content"] for row in tool_results(request)}
                if child == "overflow":
                    if phase <= 4:
                        tools(*(call(f"long-{phase}-{index}", "read_file", path="long.txt") for index in range(4)))
                    else:
                        assert phase == 5
                        finish({"content": "COMPLETE-overflow"})
                    return
                if child == "profile":
                    if phase == 1:
                        tools(call("first-read", "read_file", path="scope.txt"))
                    else:
                        assert phase == 2 and "ORIGIN-FIRST" in outcomes["first-read"]
                        held[child].set()
                        assert release[child].wait(20)
                        tools(call("stale-read", "read_file", path="scope.txt"))
                    return
                if phase == 1:
                    if child == "default":
                        tools(call("read-two", "read_file", path="scope.txt", start_line=2, end_line=2),
                              call("file-info", "file_info", path="scope.txt"),
                              call("workspace", "workspace_info"),
                              call("long-read", "read_file", path="long.txt"))
                    elif child == "restricted":
                        tools(call("local-read", "read_file", path="scope.txt"),
                              call("unlisted", "list_directory"),
                              call("review-refused", "list_code_reviews"),
                              call("write-refused", "write_file", path="would-change.txt", content="refused"))
                    elif child == "other":
                        tools(call("read-other", "read_file", path="scope.txt"))
                    elif child == "granted":
                        tools(call("read-granted", "read_file", path=str(outside)))
                elif child == "default" and phase == 2:
                    assert "ORIGIN-SECOND" in outcomes["read-two"] and "ORIGIN-FIRST" not in outcomes["read-two"]
                    assert "scope.txt" in outcomes["file-info"] and "scope.txt" in outcomes["workspace"]
                    assert "LONG-TAIL-PRIVATE" in outcomes["long-read"]
                    tools(call("find", "find_files", pattern="*.txt"),
                          call("search", "search_text", query="origin-first"),
                          call("list", "list_directory", path="."),
                          call("reviews", "list_code_reviews"))
                elif child == "default" and phase == 3:
                    assert "scope.txt" in outcomes["find"] and "scope.txt" in outcomes["list"]
                    assert "ORIGIN-FIRST" in outcomes["search"]
                    assert json.loads(outcomes["reviews"].split("\n", 1)[1])["reviews"] == []
                    tools(call("git-status", "git_status"), call("git-history", "git_log", limit=1),
                          call("git-diff", "git_diff", path="scope.txt"))
                elif child == "default" and phase == 4:
                    assert "scope.txt" in outcomes["git-status"] and "Fixture baseline" in outcomes["git-history"]
                    assert "ORIGIN-SECOND" in outcomes["git-diff"]
                    finish({"content": "COMPLETE-default"})
                elif child == "restricted" and phase == 2:
                    assert "ORIGIN-FIRST" in outcomes["local-read"]
                    assert "unavailable to this Agent" in outcomes["unlisted"]
                    assert "unavailable to this Agent" in outcomes["review-refused"]
                    assert "unavailable to this Agent" in outcomes["write-refused"]
                    tools(call("absolute-other", "read_file", path=str(outside)),
                          call("alias-other", "read_file", path="alias.txt"),
                          call("nested-refused", "start_agent", agent="empty-profile", task="Ignored"))
                elif child == "restricted" and phase == 3:
                    assert "NEIGHBOR-ONLY" not in json.dumps(request)
                    assert "outside" in outcomes["absolute-other"].lower() and "Could not read" in outcomes["alias-other"]
                    assert "unavailable to this Agent" in outcomes["nested-refused"]
                    finish({"content": "COMPLETE-restricted"})
                elif child == "other" and phase == 2:
                    assert "NEIGHBOR-ONLY" in outcomes["read-other"] and "ORIGIN-FIRST" not in json.dumps(request)
                    finish({"content": "COMPLETE-other"})
                elif child == "granted" and phase == 2:
                    assert outcomes["read-granted"] == "NEIGHBOR-ONLY\n"
                    finish({"content": "COMPLETE-granted"})
                else:
                    raise AssertionError((prompt, phase))

    with ThreadingHTTPServer(("127.0.0.1", 0), Provider) as server:
        worker = Thread(target=server.serve_forever, daemon=True)
        worker.start()
        try:
            yield f"http://127.0.0.1:{server.server_port}/v1", held, release, seen
        finally:
            for event in release.values():
                event.set()
            server.shutdown()
            worker.join(timeout=5)


def verify(package, room):
    profile = private_dir(room / "profile")
    origin = private_dir(room / "origin")
    other = private_dir(room / "neighbor")
    outside = other / "scope.txt"
    outside.write_text("NEIGHBOR-ONLY\n")
    (origin / "scope.txt").write_text("ORIGIN-FIRST\n")
    (origin / "alias.txt").symlink_to(outside)
    env = private_env(room / "git") | {"GIT_CONFIG_NOSYSTEM": "1", "GIT_CONFIG_GLOBAL": "/dev/null"}
    for command in (["init", "--quiet"], ["add", "scope.txt"],
                    ["-c", "user.name=Fixture", "-c", "user.email=fixture@example.invalid",
                     "-c", "commit.gpgsign=false", "commit", "--quiet", "-m", "Fixture baseline"]):
        subprocess.run(["/usr/bin/git", *command], cwd=origin, env=env, check=True, timeout=6)
    (origin / "scope.txt").write_text("ORIGIN-FIRST\nORIGIN-SECOND\n")
    (origin / "long.txt").write_text("Long safe line. " + "λ" * 2100 + "LONG-TAIL-PRIVATE\n")

    with (synthetic_inference(outside) as fixture, synthetic_inference(outside) as alternate,
          application(package, room / "server", profile) as (port, _)):
        url, held, release, seen = fixture
        budget = {"enabled": True, "limit": 1}
        assert bridge(port, "chat-turn-budget:set", OWNER, budget) == budget
        source = add_source(port, url, MODEL)
        replacement = add_provider(port, "replacement-source", MODEL, alternate[0])
        create_agent(port, "empty-profile", name="Default reader", tools=[])
        create_agent(port, "limited-profile", name="Limited reader",
                     tools=["read_file", "write_file", "run_command", "start_agent", "vault_use"])
        changing = create_agent(port, "change-profile", name="Changing reader", tools=["read_file"])
        create_threads(port, *CASES.keys())
        for case in CASES:
            directory = other if case in ("other", "owner") else room if case == "ancestor" else origin
            choose(port, room / "server/exchange", case, directory)
        assert bridge(port, "chat:renderer-ready", OWNER, "page-agent")

        def start(case):
            return Turn(port, source, CASES[case], case, f"reply-{case}")

        def child_row(case):
            return next(row for row in task_rows(profile) if row["parent"]["messageId"] == f"reply-{case}")

        admitted = start("default")
        assert held["default"].wait(8)
        switch(port, "other")
        release["default"].set()
        activities = admitted.finish()
        first, final = [item for item in activities if item["toolName"] == "start_agent"]
        [delivery] = [item for item in activities if item["toolName"] == "agent_report"]
        assert first["activityId"] == final["activityId"] and "activity" not in first["subagent"] and "activity" not in delivery["subagent"]
        activity = final["subagent"]["activity"]
        assert activity["shortened"] is True
        assert [tool["callId"] for tool in activity["tools"]] == [
            "read-two", "file-info", "workspace", "long-read", "find", "search", "list", "git-status", "git-history", "git-diff",
        ]
        [excerpt] = [tool for tool in activity["tools"] if tool["callId"] == "long-read"]
        assert excerpt["result"].startswith("Long safe line.") and "[Tool output shortened.]" in excerpt["result"]
        assert "LONG-TAIL-PRIVATE" not in json.dumps(activities) and "ORIGIN-SECOND" in json.dumps(activity)
        assert all("ORIGIN-SECOND" not in json.dumps(round) for round in seen[CASES["default"]])
        assert "activity" not in child_row("default") and "chatToolActivity" not in child_row("default")
        assert bridge(port, "agents:session", OWNER, final["subagent"]["taskId"]) is None

        restricted_events = start("restricted").finish()
        restricted = [item for item in restricted_events if item["toolName"] == "start_agent"][-1]
        assert [item["callId"] for item in restricted["subagent"]["activity"]["tools"]] == ["local-read", "absolute-other", "alias-other"]
        assert "NEIGHBOR-ONLY" not in json.dumps(restricted)
        assert not (origin / "would-change.txt").exists()

        picker = bridge(port, "tool-grants:choose", OWNER)
        directory = other.stat()
        put_private(room / "server/exchange/folder-reply", json.dumps({
            "id": picker, "kind": "verified-directory", "path": str(other),
            "identity": f"{directory.st_dev}:{directory.st_ino}",
        }).encode())
        assert bridge(port, "tool-grants:poll", OWNER, picker)["done"]
        granted_events = start("granted").finish()
        granted = [item for item in granted_events if item["toolName"] == "start_agent"][-1]
        [read] = granted["subagent"]["activity"]["tools"]
        assert read["callId"] == "read-granted" and "NEIGHBOR-ONLY" in read["result"]
        assert all("NEIGHBOR-ONLY" not in json.dumps(round) for round in seen[CASES["granted"]])
        bridge(port, "tool-grants:revoke", OWNER, str(other))

        overflow_events = start("overflow").finish()
        overflow = [item for item in overflow_events if item["toolName"] == "start_agent"][-1]["subagent"]["activity"]
        assert len(seen[BRIEFS["overflow"]]) == 5 and overflow["shortened"] is True
        assert 1 < len(overflow["tools"]) < 16 and len(json.dumps(overflow, ensure_ascii=False).encode()) <= 25000
        assert "LONG-TAIL-PRIVATE" not in json.dumps(overflow)
        start("other").finish()
        start("ancestor").finish()

        displaced_profile = start("profile")
        assert held["profile"].wait(8)
        create_agent(port, "change-profile", name="Changing reader", tools=["list_directory"], revision=changing["revision"],
                     provider=replacement, model=MODEL)
        until(lambda: child_row("profile")["state"] in ("cancelled", "failed"), "running profile grant revoked", timeout=6)
        release["profile"].set()
        displaced_profile.finish()
        assert len(seen[BRIEFS["profile"]]) == 2 and not alternate[3]
        failed = [json.loads(event["content"]) for event in displaced_profile.events if event["kind"] == "tool"]
        assert all("activity" not in item.get("subagent", {}) for item in failed)
        assert "ORIGIN-FIRST" not in json.dumps(displaced_profile.events)

        displaced_registry = start("registry")
        assert held["registry"].wait(8)
        registry = profile / "agents"
        previous = profile / "previous-agents"
        registry.rename(previous)
        shutil.copytree(previous, registry)
        until(lambda: child_row("registry")["state"] in ("cancelled", "failed"), "running profile directory grant revoked", timeout=6)
        release["registry"].set()
        displaced_registry.finish()
        assert len(seen[BRIEFS["registry"]]) == 1
        assert "ORIGIN-FIRST" not in json.dumps(displaced_registry.events)

        displaced_root = start("root")
        assert held["root"].wait(8)
        origin.rename(room / "old-origin")
        origin.mkdir(mode=0o700)
        (origin / "scope.txt").write_text("REPLACEMENT-ONLY\n")
        displaced_root.finish("cancelled")
        release["root"].set()
        assert len(seen[BRIEFS["root"]]) == 1
        assert "REPLACEMENT-ONLY" not in json.dumps(displaced_root.events)

        displaced_owner = start("owner")
        assert held["owner"].wait(8)
        bridge(port, "chat:renderer-ready", OWNER, "replacement-page")
        displaced_owner.finish("cancelled")
        release["owner"].set()
        until(lambda: child_row("owner")["state"] in ("cancelled", "failed"), "old desktop scope revoked", timeout=6)
        assert len(seen[BRIEFS["owner"]]) == 1
        assert "NEIGHBOR-ONLY" not in json.dumps(displaced_owner.events)
        restored = bridge(port, "conversations:load")
        original = next(thread for thread in restored["threads"] if thread["id"] == "default")
        report = next(message for message in original["messages"] if message["id"] == "reply-default")
        assert report["meta"]["tools"][0]["activityId"] == final["activityId"]
        assert report["meta"]["tools"][0]["subagent"]["activity"] == activity
        assert all("Long safe line." not in json.dumps(thread) for thread in restored["threads"] if thread["id"] not in ("default", "overflow"))
        assert bridge(port, "agents:tasks", OWNER) == []


if __name__ == "__main__":
    parser = ArgumentParser(description=__doc__)
    parser.add_argument("--package", type=Path, required=True)
    args = parser.parse_args()
    with TemporaryDirectory(prefix="antimatter-chat-agent-readonly-") as folder:
        verify(args.package.resolve(strict=True), Path(folder))
    print("Chat Agents read only the admitted rooted tools and lost access after workspace, profile, or owner changes.")
