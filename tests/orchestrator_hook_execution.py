"""Exercise configured WORKFLOW hooks through a relocated standalone ELF."""

from argparse import ArgumentParser
from contextlib import contextmanager
from hashlib import sha256
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
import json
from pathlib import Path
from tempfile import TemporaryDirectory
from threading import Thread

from elf_package import HOST, bridge, packaged_server, private_env
from image_preview import choose
from movie_media import private_dir, put_private
from orchestrator_execution import MODEL, OWNER, SOURCE, job, wait
from workspace_bridge import create_threads

INITIALIZE = """printf 'initializer\n' >> initialize-count
printf 'PRIVATE-HOOK-STDOUT'
if [ "${PWD##*/}" = INIT-RETRY ] && [ ! -f initialized-before ]; then
    : > initialized-before
    exit 23
fi
if [[ "${PWD##*/}" == STOP || "${PWD##*/}" == REVOKE ]] && [ ! -f stop-before ]; then
    trap '' TERM
    : > stop-before
    sleep 20
    : > process-escaped
fi
: > initialized
"""
BEFORE = """printf 'before\n' >> before-count
if [ "${PWD##*/}" = BEFORE-RETRY ] && [ ! -f before-failed ]; then
    : > before-failed
    exit 24
fi
: > prepared
"""
AFTER = """printf 'after\n' >> after-count
printf 'PRIVATE-HOOK-STDERR' >&2
exit 25
"""


def definition(before_remove=False):
    prefix = (
        "---\ntracker: {kind: file, endpoint: issues.json, terminal_states: [Archived]}\n"
        "workspace: {root: sandbox/issues}\npolling: {interval_ms: 50000}\n"
        "agent: {max_concurrent_agents: 1, max_turns: 1, max_retry_backoff_ms: 400}\n"
        f"codex: {{provider_id: {SOURCE}, model: {MODEL}}}\n"
        "hooks:\n  timeout_ms: 15000\n"
    )
    for name, script in (("after_create", INITIALIZE), ("before_run", BEFORE), ("after_run", AFTER)):
        prefix += f"  {name}: |\n" + "".join(f"    {line}\n" for line in script.splitlines())
    if before_remove:
        prefix += (
            "  before_remove: |\n"
            "    test -f ./after-count || exit 78\n"
            "    printf '%s\\n' \"${PWD##*/}\" >> ../before-removal\n"
            "    printf 'PRIVATE-HOOK-REMOVAL' >&2\n"
            "    exit 29\n"
        )
    return prefix + "---\n{{ issue.identifier }}\n"


def store_issues(path, *rows):
    candidate = path.with_suffix(".next")
    candidate.write_text(json.dumps(rows))
    candidate.replace(path)


@contextmanager
def fixture(tracker, workspaces):
    requests = []

    class Provider(BaseHTTPRequestHandler):
        def log_message(self, *_):
            pass

        def do_POST(self):
            assert self.path == "/v1/chat/completions"
            data = json.loads(self.rfile.read(int(self.headers["Content-Length"])))
            issue = next(message["content"] for message in data["messages"] if message["role"] == "user").strip()
            workspace = workspaces / issue
            assert (workspace / "initialized").exists() and (workspace / "prepared").exists()
            requests.append(issue)
            if issue == "MODEL-RETRY" and requests.count(issue) == 1:
                self.send_error(503)
                return
            rows = json.loads(tracker.read_text())
            for row in rows:
                if row["identifier"] == issue:
                    row["state"] = "Done"
            store_issues(tracker, *rows)
            payload = json.dumps({"choices": [{"message": {"content": "Fixture completed."}, "finish_reason": "stop"}]}).encode()
            self.send_response(200)
            self.send_header("Content-Type", "application/json")
            self.send_header("Content-Length", str(len(payload)))
            self.end_headers()
            self.wfile.write(payload)

    with ThreadingHTTPServer((HOST, 0), Provider) as http:
        worker = Thread(target=http.serve_forever, daemon=True)
        worker.start()
        try:
            yield f"http://{HOST}:{http.server_port}/v1", requests
        finally:
            http.shutdown()
            worker.join(timeout=5)


def count(root, name):
    return (root / name).read_text().count("\n")


def verify(package, room):
    project = private_dir(room / "confirmed project")
    profile = private_dir(room / "profile")
    exchange = private_dir(room / "exchange")
    put_private(exchange / "window-authority", OWNER.encode())
    tracker, workflow = project / "issues.json", project / "WORKFLOW.md"
    workspaces = project / "sandbox/issues"
    workflow.write_text(definition())
    names = ["INIT-RETRY", "BEFORE-RETRY", "MODEL-RETRY"]
    store_issues(tracker, *(job(name, priority) for priority, name in enumerate(names, 1)))
    env = private_env(room / "env") | {"ANTIMATTER_STATE_DIR": str(profile), "ANTIMATTER_FOLDER_EXCHANGE": str(exchange),
                                       "ANTIMATTER_KEYRING": "off"}
    with fixture(tracker, workspaces) as (endpoint, requests), packaged_server(package, room, env, use_fixture_exchange=True) as port:
        bridge(port, "providers:add", {"id": SOURCE, "name": "Private hook fixture", "kind": "openai-compatible",
               "protocol": "openai-chat", "baseUrl": endpoint, "apiKey": "", "models": [{"id": MODEL, "name": MODEL}]})
        create_threads(port, "hooks")
        choose(port, exchange, "hooks", project)
        bridge(port, "orchestrator:start", status=403)
        bridge(port, "orchestrator:plan")
        inspected = bridge(port, "orchestrator:workflow")
        assert "PRIVATE-HOOK" not in json.dumps(inspected) and not workspaces.exists()

        def authorize(action, status=200):
            return bridge(port, "orchestrator:" + action, OWNER, status=status)

        def snapshot():
            view = bridge(port, "orchestrator:snapshot")
            assert "PRIVATE-HOOK" not in json.dumps(view)
            return view

        def settled():
            state = snapshot()
            return not state["running"] and not state["retrying"]

        assert authorize("start")["active"]
        wait(lambda: sorted(requests) == sorted(names + ["MODEL-RETRY"]) and settled(),
             "fatal hook retries and advisory hooks settled", seconds=20)
        initialized, prepared, model = (workspaces / key for key in names)
        assert count(initialized, "initialize-count") == 2 and count(initialized, "before-count") == 1
        assert count(prepared, "initialize-count") == 1 and count(prepared, "before-count") == 2
        assert count(model, "initialize-count") == 1 and count(model, "before-count") == 2
        assert [count(root, "after-count") for root in (initialized, prepared, model)] == [1, 1, 2]
        assert "after_run hook exited 25." in (view := snapshot())["problem"], view
        for root in (initialized, prepared, model):
            marker = (root / ".antimatter-workflow-owner").read_text()
            assert marker.startswith("2:") and len(marker) == 66 and not any(character.isspace() for character in marker)

        store_issues(tracker, job("STOP", 1))
        authorize("tick")
        target = workspaces / "STOP"
        wait(lambda: (target / "stop-before").exists(), "after_create started before Stop")
        active = snapshot()
        assert active["running"][0]["phase"] == "after_create" and requests.count("STOP") == 0, active
        assert (target / ".antimatter-workflow-owner").read_text().endswith(" running")
        stopped = authorize("stop")
        assert not stopped["active"] and stopped["stoppingHooks"] == 1, stopped
        authorize("start", status=422)
        wait(lambda: snapshot().get("stoppingHooks", 0) == 0, "cancelled hook reaped", seconds=8)
        assert not (target / "process-escaped").exists() and not (target / "after-count").exists()
        assert (target / ".antimatter-workflow-owner").read_text().endswith(" failed")
        assert authorize("start")["active"]
        wait(lambda: requests.count("STOP") == 1 and settled(), "explicitly restarted initialization finished")
        assert count(target, "initialize-count") == 2 and count(target, "after-count") == 1
        authorize("stop")

        store_issues(tracker, job("REVOKE", 1))
        assert authorize("start")["active"]
        revoked = workspaces / "REVOKE"
        wait(lambda: (revoked / "stop-before").exists(), "initializer active before WORKFLOW.md changed")
        workflow.write_text(definition() + "\nChanged task prompt.\n")
        authorize("tick")
        wait(lambda: not snapshot()["active"] and snapshot().get("stoppingHooks", 0) == 0,
             "changed workflow cancelled and reaped its initializer", seconds=8)
        assert "REVOKE" not in requests and not (revoked / "initialized").exists()
        assert (revoked / ".antimatter-workflow-owner").read_text().endswith(" failed")
        workflow.write_text(definition())

        crash = private_dir(workspaces / "CRASH")
        info = project.stat()
        legacy_witness = sha256(f"{info.st_dev}:{info.st_ino}\nid-CRASH".encode()).hexdigest()
        child_info = crash.stat()
        witness = "2:" + sha256(f"{legacy_witness}\n{child_info.st_dev}:{child_info.st_ino}".encode()).hexdigest()
        put_private(crash / ".antimatter-workflow-owner", (witness + " running").encode())
        store_issues(tracker, job("CRASH", 1))
        assert authorize("start")["active"]
        retry = wait(lambda: snapshot()["retrying"], "interrupted initializer reported")
        assert "unfinished initializer" in retry[0]["error"] and "CRASH" not in requests
        assert not (crash / "initialize-count").exists()
        authorize("stop")

        workflow.write_text(definition(before_remove=True))
        store_issues(tracker, job("MODEL-RETRY", 1, "Archived"), job("CRASH", 2, "Archived"))
        assert authorize("start")["active"]
        wait(lambda: not model.exists(), "before_remove ran before its exact terminal workspace was deleted")
        assert (workspaces / "before-removal").read_text() == "MODEL-RETRY\n"
        assert "before_remove hook exited 29." in snapshot()["problem"]
        assert crash.is_dir() and (crash / ".antimatter-workflow-owner").read_text().endswith(" running")
        assert not authorize("stop")["active"]


if __name__ == "__main__":
    parser = ArgumentParser(description=__doc__)
    parser.add_argument("--package", type=Path, required=True)
    args = parser.parse_args()
    with TemporaryDirectory(prefix="antimatter-hook-execution-") as temporary:
        verify(args.package.resolve(strict=True), Path(temporary))
    print("Packaged workflow hooks passed initialization journaling, fatal preparation, advisory after-run, scoped Stop, crash refusal, and advisory before_remove.")
