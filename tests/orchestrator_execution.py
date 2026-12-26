"""Exercise local workflow scheduling and isolated tool use through the standalone app."""

from argparse import ArgumentParser
from contextlib import contextmanager
from hashlib import sha256
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
import json
from pathlib import Path
from tempfile import TemporaryDirectory
from threading import Event, Thread
from time import monotonic, sleep

from elf_package import HOST, bridge, packaged_server, private_env
from workspace_bridge import create_threads
from image_preview import choose
from orchestrator_linear_preview import TOKEN, environment as linear_environment, fixture as linear_fixture, workflow as linear_workflow
from orchestrator_snitch_preview import put_item
from movie_media import private_dir, put_private

OWNER = "a237bd" * 8
MODEL = "local-workflow-model"
SOURCE = "workflow-fixture"
PROMPT = "PRIVATE-DESCRIPTION"
RESULT = "PRIVATE-WORKFLOW-RESULT"


def wait(check, description, seconds=12):
    deadline = monotonic() + seconds
    while monotonic() < deadline:
        result = check()
        if result:
            return result
        sleep(0.075)
    raise AssertionError(description)


def job(label, priority, state="Todo", **fields):
    return {"id": f"id-{label}", "identifier": label, "title": f"Task {label}", "state": state,
            "priority": priority, "description": PROMPT, "labels": ["PRIVATE-Label"], **fields}


@contextmanager
def provider(on_complete=None, hold_labels=()):
    seen = []
    held = Event()
    release = Event()

    class Provider(BaseHTTPRequestHandler):
        def log_message(self, *_):
            pass

        def respond(self, payload):
            body = json.dumps(payload).encode()
            self.send_response(200)
            self.send_header("Content-Type", "application/json")
            self.send_header("Content-Length", str(len(body)))
            self.end_headers()
            self.wfile.write(body)

        def do_POST(self):
            assert self.path == "/v1/chat/completions"
            data = json.loads(self.rfile.read(int(self.headers["Content-Length"])))
            prompts = [message["content"] for message in data["messages"] if message["role"] == "user"]
            prompt = prompts[0]
            seen.append((prompt, data))
            continuing = len(prompts) > 1 and prompts[-1].startswith("Continue working ")
            if continuing:
                if on_complete:
                    on_complete(prompt.split()[0], True)
                self.respond({"choices": [{"message": {"content": "Fixture continuation finished."}, "finish_reason": "stop"}],
                              "usage": {"prompt_tokens": 7, "completion_tokens": 3, "total_tokens": 10}})
                return
            if prompt.startswith("HOLD ") or any(prompt.startswith(f"LINEAR {label} ") for label in hold_labels):
                held.set()
                release.wait(20)
                return
            if prompt.startswith("RETRY first"):
                self.send_error(503)
                return
            result = [row for row in data["messages"] if row["role"] == "tool"]
            if prompt.startswith("SNITCH ") and prompt.split(maxsplit=3)[2] == "QA":
                if result:
                    assert RESULT in result[-1]["content"], result
                    self.respond({"choices": [{"message": {"content": "Fixture QA\nQA: PASS — verified fixture."}, "finish_reason": "stop"}]})
                else:
                    assert {tool["function"]["name"] for tool in data["tools"]} == {"read_file"}
                    call = {"name": "read_file", "arguments": json.dumps({"path": "result.txt"})}
                    self.respond({"choices": [{"message": {"tool_calls": [{"id": "snitch-qa-read", "type": "function",
                                  "function": call}]}, "finish_reason": "tool_calls"}]})
                return
            if result:
                if on_complete:
                    on_complete(prompt.split()[0], False)
                self.respond({"choices": [{"message": {"content": RESULT}, "finish_reason": "stop"}],
                              "usage": {"prompt_tokens": 9, "completion_tokens": 4, "total_tokens": 13}})
                return
            generated = {"name": "write_file", "arguments": json.dumps({"path": "result.txt", "content": RESULT})}
            self.respond({"choices": [{"message": {"tool_calls": [{"id": "local-workflow-create", "type": "function",
                          "function": generated}]}, "finish_reason": "tool_calls"}],
                          "usage": {"prompt_tokens": 5, "completion_tokens": 2, "total_tokens": 7}})

    with ThreadingHTTPServer((HOST, 0), Provider) as http:
        worker = Thread(target=http.serve_forever, daemon=True)
        worker.start()
        try:
            yield f"http://{HOST}:{http.server_port}/v1", seen, held
        finally:
            release.set()
            http.shutdown()
            worker.join(timeout=5)


def verify(package, room):
    project = private_dir(room / "confirmed project")
    profile = private_dir(room / "profile")
    exchange = private_dir(room / "exchange")
    put_private(exchange / "window-authority", OWNER.encode())
    tracker = project / "fixtures.json"
    workspaces = project / "sandbox" / "issues"
    workflow = project / "WORKFLOW.md"
    document = (
        '---\ntracker: {kind: file, endpoint: fixtures.json}\n'
        'workspace: {root: sandbox/issues}\npolling: {interval_ms: 50000}\n'
        'agent: {max_concurrent_agents: 1, max_turns: 1, max_retry_backoff_ms: 350}\n'
        f'codex: {{provider_id: {SOURCE}, model: {MODEL}}}\n---\n'
        '{{ issue.identifier }} {{ attempt | default: "first" }} {{ issue.description }} {{ issue.labels | join }}\n'
    )
    workflow.write_text(document, encoding="utf-8")
    issues = [job("FOLLOW", 3), job("RETRY", 1), job("BLOCKED", 0, blockedBy=[{"id": "open", "state": "Todo"}]),
              job("DONE", 0, "Done")]
    tracker.write_text(json.dumps(issues), encoding="utf-8")
    private_dir(workspaces.parent)
    private_dir(workspaces)
    foreign = private_dir(workspaces / "DONE")
    put_private(foreign / "keep.txt", b"unowned terminal workspace")
    legacy = private_dir(workspaces / "LEGACY")
    project_status = project.stat()
    legacy_owner = sha256(f"{project_status.st_dev}:{project_status.st_ino}\nid-LEGACY".encode()).digest().hex()
    put_private(legacy / ".antimatter-workflow-owner", legacy_owner.encode())
    put_private(legacy / "keep.txt", b"legacy terminal workspace")
    moved = private_dir(workspaces / "REPLACEMENT")
    put_private(moved / "keep.txt", b"replacement terminal workspace")
    copied_marker = moved / ".antimatter-workflow-owner"
    (workspaces / "LINKED").symlink_to(foreign)
    verified_results = set()

    def finish_issue(identifier, _continuing):
        actual = workspaces / identifier
        assert (actual / "result.txt").read_text() == RESULT
        verified_results.add(identifier)
        if identifier == "RETRY":
            put_private(copied_marker, (actual / ".antimatter-workflow-owner").read_bytes())
        rows = json.loads(tracker.read_text())
        for row in rows:
            if row["identifier"] == identifier:
                row["state"] = "Done"
        next_tracker = tracker.with_suffix(".next")
        next_tracker.write_text(json.dumps(rows), encoding="utf-8")
        next_tracker.replace(tracker)

    native = private_env(room / "environment") | {"ANTIMATTER_STATE_DIR": str(profile), "ANTIMATTER_FOLDER_EXCHANGE": str(exchange),
                                                   "ANTIMATTER_KEYRING": "off"}
    with provider(finish_issue) as (endpoint, seen, held), packaged_server(package, room, native, use_fixture_exchange=True) as port:
        bridge(port, "providers:add", {"id": SOURCE, "name": "Workflow fixture", "kind": "openai-compatible",
               "protocol": "openai-chat", "baseUrl": endpoint, "apiKey": "", "models": [{"id": MODEL, "name": MODEL}]})
        create_threads(port, "fixture-workflow")
        choose(port, exchange, "fixture-workflow", project)
        for action in ("start", "tick", "stop"):
            bridge(port, "orchestrator:" + action, status=403)
            bridge(port, "orchestrator:" + action, "incorrect", status=403)
        snapshot = lambda: bridge(port, "orchestrator:snapshot")
        authorize = lambda action: bridge(port, "orchestrator:" + action, OWNER)
        untouched = {"DONE", "LEGACY", "LINKED", "REPLACEMENT"}
        assert not snapshot()["active"] and not seen and {entry.name for entry in workspaces.iterdir()} == untouched
        plan = bridge(port, "orchestrator:plan")
        assert [issue["identifier"] for issue in plan["candidates"]] == ["RETRY", "FOLLOW"]
        assert {entry.name for entry in workspaces.iterdir()} == untouched and PROMPT not in json.dumps(plan)
        assert authorize("start")["active"]
        wait(lambda: verified_results == {"RETRY", "FOLLOW"}, "two eligible jobs wrote their own result")
        settled = wait(lambda: state if not (state := snapshot())["running"] and not state["retrying"] else None,
                       "workflow attempts and retries settled")
        assert settled["totals"]["totalTokens"] == 40, settled
        assert settled["totals"]["inputTokens"] == 28 and settled["totals"]["outputTokens"] == 12, settled
        assert seen[0][0] == "RETRY first PRIVATE-DESCRIPTION private-label", seen
        assert any(item[0] == "RETRY 1 PRIVATE-DESCRIPTION private-label" for item in seen), seen
        wait(lambda: {entry.name for entry in workspaces.iterdir()} == untouched,
             "completed jobs removed their own workspace while the unrelated folders survived")
        assert (foreign / "keep.txt").read_bytes() == b"unowned terminal workspace"
        assert copied_marker.read_text().startswith("2:") and (moved / "keep.txt").exists()
        assert not (workspaces / "BLOCKED").exists()
        assert all({tool["function"]["name"] for tool in request["tools"]} == {"read_file", "edit_file", "write_file"}
                   for _, request in seen if request.get("tools"))
        for hidden in (PROMPT, RESULT, OWNER):
            assert hidden not in json.dumps(snapshot()) + json.dumps(bridge(port, "conversations:load"))
        tracker.write_text(json.dumps([job("HOLD", 0)]), encoding="utf-8")
        assert authorize("tick")["active"]
        assert held.wait(5)
        active = wait(lambda: state if len((state := snapshot())["running"]) == 1 else None, "held job visible in workflow")
        assert active["running"][0]["identifier"] == "HOLD" and active["running"][0]["sessionId"] == "HOLD-0-1"
        tracker.write_text(json.dumps([
            job("HOLD", 0, "Done"), job("LEGACY", 0, "Done"), job("LINKED", 0, "Done"),
            {"id": "id-RETRY", "identifier": "REPLACEMENT", "state": "Done", "title": "Copied marker fixture"},
        ]), encoding="utf-8")
        authorize("tick")
        wait(lambda: not snapshot()["running"], "terminal tracker state cancelled the held job")
        wait(lambda: not (workspaces / "HOLD").exists(), "the cancelled terminal workspace was removed")
        assert (workspaces / "LINKED").is_symlink()
        assert (legacy / "keep.txt").read_bytes() == b"legacy terminal workspace"
        assert (moved / "keep.txt").read_bytes() == b"replacement terminal workspace"
        assert not authorize("stop")["active"] and not snapshot()["retrying"]
        marker = copied_marker.read_text()
        workflow.write_text(document.rstrip() + " changed\n", encoding="utf-8")
        assert authorize("start")["active"]
        workflow.write_text(document, encoding="utf-8")
        authorize("tick")
        invalidated = wait(lambda: state if not (state := snapshot())["active"] else None, "changed workflow stopped the owned loop")
        assert "changed" in invalidated["problem"] and copied_marker.read_text() == marker


def verify_continuation(package, room):
    room.mkdir()
    project = private_dir(room / "project")
    profile = private_dir(room / "profile")
    exchange = private_dir(room / "exchange")
    put_private(exchange / "window-authority", OWNER.encode())
    tracker = project / "issues.json"
    tracker.write_text(json.dumps([job("SESSION", 1)]), encoding="utf-8")
    (project / "WORKFLOW.md").write_text(
        '---\ntracker: {kind: file, endpoint: issues.json}\nworkspace: {root: work}\n'
        'agent: {max_concurrent_agents: 1, max_turns: 2}\n'
        f'codex: {{provider_id: {SOURCE}, model: {MODEL}}}\n---\n'
        '{{ issue.identifier }} {{ issue.description }}\n', encoding="utf-8")
    native = private_env(room / "environment") | {"ANTIMATTER_STATE_DIR": str(profile), "ANTIMATTER_FOLDER_EXCHANGE": str(exchange),
                                                   "ANTIMATTER_KEYRING": "off"}

    def on_complete(label, continuing):
        if continuing:
            assert (project / "work/SESSION/result.txt").read_text() == RESULT
            shadow = tracker.with_suffix(".tmp")
            shadow.write_text(json.dumps([job(label, 1, "Done")]), encoding="utf-8")
            shadow.replace(tracker)

    with provider(on_complete) as (endpoint, seen, _), packaged_server(package, room, native, use_fixture_exchange=True) as port:
        bridge(port, "providers:add", {"id": SOURCE, "name": "Workflow fixture", "kind": "openai-compatible",
               "protocol": "openai-chat", "baseUrl": endpoint, "apiKey": "", "models": [{"id": MODEL, "name": MODEL}]})
        create_threads(port, "continuation-fixture")
        choose(port, exchange, "continuation-fixture", project)
        assert bridge(port, "orchestrator:start", OWNER)["active"]
        wait(lambda: len(seen) >= 3, "the same issue continued after its completed turn")
        assert len(seen) == 3
        first, second, continued = (request["messages"] for _, request in seen)
        assert next(row["content"] for row in first if row["role"] == "user") == f"SESSION {PROMPT}"
        assert any(row["role"] == "tool" for row in second)
        assert [item["content"] for item in continued if item["role"] == "user"] == [f"SESSION {PROMPT}",
            "Continue working SESSION. This is turn 2 in the same session; the task and everything you have already done are above. "
            "Check what is actually finished before doing more, then either carry on or state plainly that it is done or blocked."]
        assert any(item.get("content") == RESULT for item in continued if item["role"] == "assistant")
        assert [item for item in continued if item["role"] == "tool"] == [item for item in second if item["role"] == "tool"]
        settled = wait(lambda: state if not (state := bridge(port, "orchestrator:snapshot"))["running"] else None,
                       "the second reconciliation observed Done")
        assert not settled["retrying"] and settled["totals"]["totalTokens"] == 30, settled
        wait(lambda: not (project / "work/SESSION").exists(), "the continued terminal issue workspace was removed")
        assert not bridge(port, "orchestrator:stop", OWNER)["active"]


def verify_linear(package, room):
    room.mkdir()
    project = private_dir(room / "project")
    native = linear_environment(room)
    exchange = Path(native["ANTIMATTER_FOLDER_EXCHANGE"])
    assert (exchange / "window-authority").read_text() == OWNER
    tracker_prompt = ("LINEAR {{ issue.identifier }} {% for blocker in issue.blockedBy %}"
                      "{{ blocker.identifier }}={{ blocker.state }} {% endfor %}")
    verified_results = set()
    with linear_fixture(room) as (linear_endpoint, calls, controls, _):
        def finish_issue(_prefix, _continuing):
            if seen:
                current = seen[-1][0].split()
                if len(current) >= 2 and current[0] == "LINEAR":
                    name = current[1]
                    assert (project / "issues" / name / "result.txt").read_text() == RESULT
                    verified_results.add(name)
                    controls["done"].add(name)

        with provider(finish_issue) as (model_endpoint, seen, _):
            document = linear_workflow(linear_endpoint, prompt=tracker_prompt)
            options = (f"  terminal_states: [Resolved, Done]\nworkspace: {{root: issues}}\n"
                       f"polling: {{interval_ms: 50000}}\nagent: {{max_concurrent_agents: 1, max_turns: 1}}\n"
                       f"codex: {{provider_id: {SOURCE}, model: {MODEL}}}\n")
            document = document.replace("  terminal_states: [Resolved, Done]\n", options)
            (project / "WORKFLOW.md").write_text(document, encoding="utf-8")
            with packaged_server(package, room, native, use_fixture_exchange=True) as port:
                bridge(port, "providers:add", {"id": SOURCE, "name": "Workflow fixture", "kind": "openai-compatible",
                       "protocol": "openai-chat", "baseUrl": model_endpoint, "apiKey": "", "models": [{"id": MODEL, "name": MODEL}]})
                create_threads(port, "fixture-linear")
                choose(port, exchange, "fixture-linear", project)
                controls["mode"] = "graphql-error"
                snapshot = lambda: bridge(port, "orchestrator:snapshot")
                assert bridge(port, "orchestrator:start", OWNER)["active"]
                failed = wait(lambda: state if (state := snapshot()).get("problem") else None, "the rejected private Linear poll was reported")
                assert failed["active"] and not seen and "PRIVATE-REMOTE-ERROR" not in json.dumps(failed)
                controls["mode"] = "normal"
                bridge(port, "orchestrator:tick", OWNER)
                wait(lambda: verified_results == {"FIRST", "ACTIVE", "LATER"}, "Linear candidates ran in separately owned issue workspaces")
                wait(lambda: not any((project / "issues" / label).exists() for label in verified_results),
                     "Linear terminal ID evidence cleaned each workspace")
                assert not (project / "issues/HOLD").exists() and not (project / "issues/CLOSED").exists()
                assert seen[0][0] == "LINEAR FIRST " and any(prompt == "LINEAR ACTIVE ACTIVE-BLOCKER=Todo " for prompt, _ in seen), seen
                assert TOKEN not in json.dumps(snapshot()) + json.dumps(seen)
                assert ("blockers", "rel-last") in calls
                assert not bridge(port, "orchestrator:stop", OWNER)["active"]


def verify_linear_state_recovery(package, room):
    room.mkdir()
    project = private_dir(room / "project")
    workspaces = private_dir(project / "issues")
    untouched = private_dir(workspaces / "CLOSED")
    put_private(untouched / "user-file", b"unowned terminal workspace")
    native = linear_environment(room)
    exchange = Path(native["ANTIMATTER_FOLDER_EXCHANGE"])
    with linear_fixture(room) as (linear_endpoint, calls, controls, _), provider(hold_labels=["FIRST", "ACTIVE"]) as (endpoint, seen, _):
        document = linear_workflow(linear_endpoint, prompt="LINEAR {{ issue.identifier }} {{ issue.description }}")
        document = document.replace(
            "  terminal_states: [Resolved, Done]\n",
            '  terminal_states: [Resolved, Done]\nworkspace: {root: issues}\npolling: {interval_ms: 50000}\n'
            f'agent: {{max_concurrent_agents: 1, max_turns: 1}}\ncodex: {{provider_id: {SOURCE}, model: {MODEL}}}\n'
            "hooks:\n  before_remove: |\n    printf '%s\\n' \"${PWD##*/}\" >> ../cleanup-audit\n",
        )
        (project / "WORKFLOW.md").write_text(document)
        with packaged_server(package, room, native, use_fixture_exchange=True) as port:
            bridge(port, "providers:add", {"id": SOURCE, "name": "Workflow fixture", "kind": "openai-compatible",
                   "protocol": "openai-chat", "baseUrl": endpoint, "apiKey": "", "models": [{"id": MODEL, "name": MODEL}]})
            create_threads(port, "fixture-linear-state")
            choose(port, exchange, "fixture-linear-state", project)
            snapshot = lambda: bridge(port, "orchestrator:snapshot")
            authorize = lambda action: bridge(port, "orchestrator:" + action, OWNER)
            assert authorize("start")["active"]
            wait(lambda: any(prompt.startswith("LINEAR FIRST ") for prompt, _ in seen), "Linear opened the held worker")
            assert calls[0] == ("terminal", None) and (untouched / "user-file").exists()
            first = workspaces / "FIRST"
            controls["omit"].add("FIRST")
            controls["states"]["FIRST"] = "In Progress"
            authorize("tick")
            wait(lambda: any(row["identifier"] == "FIRST" and row["state"] == "In Progress" for row in snapshot()["running"]),
                 "a held worker missing from candidates stayed active by exact issue ID")
            assert calls.count(("states", None)) >= 1 and first.is_dir()

            controls["ids_fault"] = True
            authorize("tick")
            failed = wait(lambda: state if "issue state refresh" in (state := snapshot()).get("problem", "") else None,
                          "failed state read preserved the running worker")
            assert [row["identifier"] for row in failed["running"]] == ["FIRST"] and first.is_dir()
            assert "PRIVATE-ERROR-FROM-STATE-READ" not in json.dumps(failed)

            controls["ids_fault"] = False
            controls["states"]["FIRST"] = "Resolved"
            authorize("tick")
            wait(lambda: not first.exists(), "a verified terminal ID cleaned its exact workspace")
            audit = workspaces / "cleanup-audit"
            assert audit.read_text() == "FIRST\n"
            wait(lambda: any(prompt.startswith("LINEAR ACTIVE ") for prompt, _ in seen), "the next active issue held its workspace")
            assert not authorize("stop")["active"]
            active = workspaces / "ACTIVE"
            assert active.is_dir() and (active / ".antimatter-workflow-owner").is_file()
            controls["done"].update(("ACTIVE", "LATER"))
            assert authorize("start")["active"]
            wait(lambda: not active.exists(), "restart cleaned the newly terminal issue before dispatch")
            assert audit.read_text() == "FIRST\nACTIVE\n" and (untouched / "user-file").exists()
            assert len(seen) == 2 and not authorize("stop")["active"]


def verify_snitch(package, room):
    room.mkdir()
    project = private_dir(room / "project")
    profile = private_dir(room / "profile")
    exchange = private_dir(room / "exchange")
    local = private_dir(profile / "snitch-local")
    reports = private_dir(local / "issues")
    put_private(exchange / "window-authority", OWNER.encode())
    record = put_item(reports, "report.md", "BUG-WORKFLOW", "Fixture workflow report", "queued", 7,
                      body="PRIVATE-SNITCH-REPORT\n", pipeline_note='""')
    record.chmod(0o600)
    (project / "WORKFLOW.md").write_text(
        '---\ntracker: {kind: snitch, active_states: [Fixing, QA], terminal_states: [Verified, Failed]}\n'
        'workspace: {root: issues}\npolling: {interval_ms: 60000}\nagent: {max_concurrent_agents: 1, max_turns: 5}\n'
        f'codex: {{provider_id: {SOURCE}, model: {MODEL}}}\n---\n'
        'SNITCH {{ issue.identifier }} {{ issue.state }} {{ issue.description }}\n', encoding="utf-8")
    native = private_env(room / "environment") | {"ANTIMATTER_STATE_DIR": str(profile), "ANTIMATTER_FOLDER_EXCHANGE": str(exchange),
                                                   "ANTIMATTER_KEYRING": "off"}
    with provider() as (endpoint, seen, _), packaged_server(package, room, native, use_fixture_exchange=True) as port:
        bridge(port, "providers:add", {"id": SOURCE, "name": "Workflow fixture", "kind": "openai-compatible",
               "protocol": "openai-chat", "baseUrl": endpoint, "apiKey": "", "models": [{"id": MODEL, "name": MODEL}]})
        create_threads(port, "snitch-fixture")
        choose(port, exchange, "snitch-fixture", project)
        preview = bridge(port, "orchestrator:snitch-plan", OWNER)
        assert preview["candidates"][0]["identifier"] == "BUG-WORKFLOW" and not seen
        assert bridge(port, "orchestrator:start", OWNER)["active"]
        verified = wait(lambda: data if "pipeline: verified" in (data := record.read_text()) else None,
                        "the owned fix and separate read-only QA verified the disposable report")
        assert "pipeline_next_workflow_" not in verified and "verified fixture" in verified
        assert "PRIVATE-SNITCH-REPORT" in verified
        expected_file = project / "issues/BUG-WORKFLOW/result.txt"
        assert expected_file.read_text() == RESULT
        assert len(seen) == 4 and all("PRIVATE-SNITCH-REPORT" in prompt for prompt, _ in seen)
        assert all(prompt.split(maxsplit=3)[2] == "Fixing" for prompt, _ in seen[:2])
        assert all(prompt.split(maxsplit=3)[2] == "QA" for prompt, _ in seen[2:])
        stopped = bridge(port, "orchestrator:stop", OWNER)
        for source in (stopped, bridge(port, "conversations:load")):
            assert all(marker not in json.dumps(source) for marker in ("PRIVATE-SNITCH-REPORT", "verified fixture", RESULT))


if __name__ == "__main__":
    parser = ArgumentParser(description=__doc__)
    parser.add_argument("--package", type=Path, required=True)
    with TemporaryDirectory(prefix="antimatter-orchestrator-execution-") as temporary:
        package = parser.parse_args().package.resolve(strict=True)
        fixture_root = Path(temporary)
        verify(package, fixture_root)
        verify_continuation(package, fixture_root / "continuation")
        verify_linear(package, fixture_root / "linear")
        verify_linear_state_recovery(package, fixture_root / "linear-state")
        verify_snitch(package, fixture_root / "snitch")
    print("Standalone file, Linear and Snitch dispatch, private continuation, scoped tools, usage and reconciliation passed.")
