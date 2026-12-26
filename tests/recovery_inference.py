"""Verify Recovery prompts across the private native exchange and the packaged NIL server."""

from argparse import ArgumentParser
import json
from pathlib import Path
from tempfile import TemporaryDirectory
from threading import Event
from uuid import uuid4

from desktop_window_actions import until
from elf_package import bridge, packaged_server, private_env
from local_chat import MODEL, inference_fixture
from memory_tools import call, provider, tool_results
from movie_media import private_dir, put_private
from workspace_git_log import commit, git


RECOVERY_READ_TOOLS = {"workspace_info", "read_file", "list_directory", "file_info", "find_files", "search_text",
                       "git_status", "git_log", "git_diff"}


def write_command(path, value):
    pending = path.with_suffix(".tmp")
    pending.write_text(json.dumps(value), encoding="utf-8")
    pending.chmod(0o600)
    pending.replace(path)


def verify(bundle, root):
    env = private_env(root / "environment")
    exchange = root / "exchange"
    exchange.mkdir(mode=0o700)
    profile = root / "profile"
    profile.mkdir(mode=0o700)
    env |= {"ANTIMATTER_FOLDER_EXCHANGE": str(exchange), "ANTIMATTER_STATE_DIR": str(profile)}
    command = exchange / "recovery-inference-request.json"
    reply = exchange / "recovery-inference-frame.json"

    def application():
        return packaged_server(bundle, root, env, use_fixture_exchange=True)

    def frame():
        return json.loads(reply.read_text(encoding="utf-8")) if reply.exists() else {}

    def submit(prompt, **scope):
        identifier = str(uuid4())
        write_command(command, {"id": identifier, "prompt": prompt, **scope})
        return identifier

    def expect(identifier, phase, content=None):
        def observed():
            value = frame()
            if value.get("id") == identifier and value.get("phase") == phase:
                if content is None or value.get("content") == content:
                    return value
            return None
        try:
            return until(observed, f"Recovery {phase} frame for {identifier}")
        except AssertionError as failure:
            raise AssertionError(f"{failure}: {frame()!r}") from failure

    with inference_fixture() as (upstream, finish, started, cancelled):
        with application() as port:
            empty = submit("No model has been selected")
            assert "No model is configured" in expect(empty, "failed")["error"]
            write_command(command, {})
            until(lambda: frame() == {}, "consumed Recovery frame was cleared")

            bridge(port, "providers:add", {"id": "fixture-source", "name": "Recovery fixture", "kind": "openai-compatible",
                                         "protocol": "openai-chat", "baseUrl": f"http://127.0.0.1:{upstream}/v1", "apiKey": "",
                                         "models": [{"id": MODEL, "name": "Fixture model"}]})
            bridge(port, "model:set", "fixture-source", MODEL)
            bridge(port, "recovery:prompt", "A browser request", status=501)
            identifier = submit("Recovery prompt")
            live = expect(identifier, "running", "Hello ☀")
            assert set(live) == {"id", "phase", "content", "error"}
            assert reply.stat().st_mode & 0o777 == 0o600
            finish.set()
            assert not expect(identifier, "done", "Hello ☀ from NIL")["error"]

        with application():
            assert not expect(identifier, "done", "Hello ☀ from NIL")["error"]
            write_command(command, {})
            until(lambda: frame() == {}, "old Recovery prompt and reply released")
            identifier = submit("Cancel")
            assert started.wait(timeout=5)
            expect(identifier, "running", "Hello ☀")
            write_command(command, {"id": identifier, "stop": True})
            expect(identifier, "cancelled", "Hello ☀")
            assert cancelled.wait(timeout=5)

            write_command(command, {})
            until(lambda: frame() == {}, "cancelled Recovery frame was cleared")
            started.clear()
            cancelled.clear()
            identifier = submit("Cancel")
            assert started.wait(timeout=5)
            expect(identifier, "running", "Hello ☀")
            write_command(command, {})
            assert cancelled.wait(timeout=5), "releasing the Recovery window must close its upstream turn"
            until(lambda: frame() == {}, "closed Recovery window cleared its partial reply")

        started.clear()
        identifier = submit("Cancel")
        write_command(reply, {"id": identifier, "phase": "running", "content": "A previous partial answer", "error": ""})
        with application():
            restored = expect(identifier, "failed", "A previous partial answer")
            assert "restarted" in restored["error"] and not started.is_set()
            write_command(command, {})
            until(lambda: frame() == {}, "interrupted Recovery frame was cleared")


    workspace = private_dir(root / "workspace")
    private_bin = private_dir(root / "bin")
    git_gate = root / "hold-git-query"
    git_pid = root / "started-git-query"
    git_wrapper = private_bin / "git"
    git_wrapper.write_text(
        "#!/usr/bin/python3\nimport os, sys, time\nfrom pathlib import Path\n"
        f"gate = Path({str(git_gate)!r})\n"
        "if 'log' in sys.argv and gate.is_file():\n"
        f"    Path({str(git_pid)!r}).write_text(str(os.getpid()))\n"
        "    deadline = time.monotonic() + 10\n"
        "    while gate.is_file() and time.monotonic() < deadline: time.sleep(0.05)\n"
        "os.execv('/usr/bin/git', ['/usr/bin/git', *sys.argv[1:]])\n",
        encoding="utf-8",
    )
    git_wrapper.chmod(0o700)
    env["PATH"] = f"{private_bin}:{env['PATH']}"
    git(workspace, "init", "-q", "-b", "recovery-fixture")
    commit(workspace, "notes.txt", "Prepare the Recovery Git fixture")
    put_private(workspace / "notes.txt", b"synthetic Recovery worktree notes")
    before_head = git(workspace, "rev-parse", "HEAD")
    put_private(workspace / ".antimatter-workflow-owner", b"private-owner-marker")
    put_private(root / "outside.txt", b"synthetic unrelated data")
    (workspace / "outside-link.txt").symlink_to(root / "outside.txt")
    outside = private_dir(root / "outside")
    put_private(outside / "hidden.txt", b"synthetic scoped-out-content")
    (workspace / "outside-dir").symlink_to(outside, target_is_directory=True)
    details = workspace.stat()
    scope = {"workspacePath": str(workspace), "workspaceIdentity": f"{details.st_dev}:{details.st_ino}"}
    started = Event()
    release = Event()
    read = call("read", "read_file", path="notes.txt")
    plans = {
        "Read Recovery workspace": [[
            read, call("outside", "read_file", path="../outside.txt"),
            call("symlink", "read_file", path="outside-link.txt"),
            call("write", "write_file", path="should-not-exist.txt", content="deny this write"),
        ]],
        "Inspect Recovery workspace": [[
            call("overview", "workspace_info"), call("list", "list_directory"),
            call("info", "file_info", path="notes.txt"), call("find", "find_files", pattern="*.txt"),
        ], [
            call("search", "search_text", query="synthetic|private-owner-marker", limit=10),
            call("status", "git_status"), call("history", "git_log", path="notes.txt", limit=1),
            call("diff", "git_diff", path="notes.txt"),
        ]],
        "Refuse unconfined inspections": [[
            call("list-link", "list_directory", path="outside-dir"),
            call("stat-link", "file_info", path="outside-link.txt"),
            call("search-link", "search_text", path="outside-dir", query="synthetic"),
            call("list-git", "list_directory", path=".git"),
        ], [
            call("absolute", "file_info", path=str(workspace / "notes.txt")),
            call("git-outside", "git_diff", path="../outside.txt"),
        ]],
        "Stop before workspace read": [[call("stop-query", "git_status")]],
        "Stop an active Git read": [[call("active-log", "git_log", limit=1)]],
        "Stop a pending file review": [[call("review", "edit_file", path="notes.txt",
                                             old_string="synthetic Recovery worktree notes", new_string="stopped edit")]],
        "Replace before workspace read": [[read]],
        "Unconfirmed saved folder": [],
        "Read saved Code folder": [[read]],
        "Revoke saved Code folder": [[read]],
        "No Recovery workspace": [],
    }

    def hold(prompt, round_number):
        if prompt in ("Stop before workspace read", "Replace before workspace read", "Revoke saved Code folder") and round_number == 0:
            started.set()
            assert release.wait(8), prompt

    with provider(plans, before_response=hold) as (url, seen), application() as port:
        bridge(port, "providers:add", {"id": "workspace-model", "name": "Workspace synthetic fixture",
                                     "kind": "openai-compatible", "protocol": "openai-chat", "baseUrl": url, "apiKey": "",
                                     "models": [{"id": MODEL, "name": "Fixture model"}]})
        bridge(port, "model:set", "workspace-model", MODEL)

        def clear():
            write_command(command, {})
            until(lambda: frame() == {}, "Recovery request was released")

        prompt = "No Recovery workspace"
        expect(submit(prompt), "done", "Fixture finished.")
        assert "tools" not in seen[prompt][0]
        clear()

        prompt = "Read Recovery workspace"
        expect(submit(prompt, **scope), "done", "Fixture finished.")
        assert {row["function"]["name"] for row in seen[prompt][0]["tools"]} == RECOVERY_READ_TOOLS
        assert len(seen[prompt]) == 2
        results = tool_results(seen[prompt][1])
        assert "synthetic Recovery worktree notes" in json.dumps(results)
        assert "synthetic unrelated data" not in json.dumps(results)
        assert not (workspace / "should-not-exist.txt").exists()
        clear()

        prompt = "Inspect Recovery workspace"
        status_before_queries = git(workspace, "status", "--porcelain=v1")
        expect(submit(prompt, **scope), "done", "Fixture finished.")
        requests = seen[prompt]
        assert {row["function"]["name"] for row in requests[0]["tools"]} == RECOVERY_READ_TOOLS
        results = [row["content"] for row in tool_results(requests[-1])]
        assert len(results) == 8, results
        assert str(workspace) in results[0] and "notes.txt" in results[1], results
        assert "type: file" in results[2] and "lines: 1" in results[2], results
        assert results[3].strip() == "notes.txt", results
        assert "notes.txt:1: synthetic Recovery worktree notes" in results[4], results
        assert all("private-owner-marker" not in result and "scoped-out-content" not in result for result in results), results
        assert "branch: recovery-fixture" in results[5] and " M notes.txt" in results[5], results
        assert "Prepare the Recovery Git fixture" in results[6], results
        assert "+synthetic Recovery worktree notes" in results[7], results
        assert git(workspace, "status", "--porcelain=v1") == status_before_queries
        assert git(workspace, "rev-parse", "HEAD") == before_head
        clear()

        prompt = "Refuse unconfined inspections"
        expect(submit(prompt, **scope), "done", "Fixture finished.")
        results = [row["content"] for row in tool_results(seen[prompt][-1])]
        assert len(results) == 6, results
        assert all("workspace" in result.lower() and "scoped-out-content" not in result for result in results), results
        assert "relative path" in results[3] and "relative path" in results[4], results
        clear()

        prompt = "Stop before workspace read"
        cancelled_id = submit(prompt, **scope)
        assert started.wait(5)
        write_command(command, {"id": cancelled_id, "stop": True})
        release.set()
        expect(cancelled_id, "cancelled")
        clear()
        assert len(seen[prompt]) == 1
        started.clear()
        release.clear()

        prompt = "Stop an active Git read"
        put_private(git_gate, b"hold")
        active_id = submit(prompt, **scope)
        pid = until(lambda: git_pid.is_file() and git_pid.read_text(), "the confined Git reader started")
        write_command(command, {"id": active_id, "stop": True})
        expect(active_id, "cancelled")
        until(lambda: not Path(f"/proc/{int(pid)}").exists(), "the stopped Git process was reaped")
        git_gate.unlink()
        assert len(seen[prompt]) == 1, "a revoked Git result must never reach the provider"
        clear()

        prompt = "Stop a pending file review"
        review_path = exchange / "recovery-file-edit.json"

        def review():
            return json.loads(review_path.read_text()) if review_path.exists() else {}

        stopped_review = submit(prompt, **scope, reviewEdits=True)
        until(lambda: (row := review()).get("phase") == "pending" and row.get("turnId") == stopped_review,
              "the exact file edit was staged for native review")
        write_command(command, {"id": stopped_review, "stop": True})

        def stopped_frame():
            row = frame()
            return row if row.get("id") == stopped_review and row.get("phase") in {"cancelled", "failed"} else None

        terminal = until(stopped_frame, "the pending edit's Recovery turn stopped")
        if terminal["phase"] == "failed":
            assert "workspace changed or was revoked" in terminal["error"]
        until(lambda: review() == {}, "stopping the turn cleared the staged private edit")
        assert (workspace / "notes.txt").read_text() == "synthetic Recovery worktree notes"
        assert len(seen[prompt]) == 1
        clear()

        # The default Code choice alone is never a workspace grant.
        default = profile / "default-workspace"
        registry = profile / "workspaces.json"
        saved_folder = {"path": scope["workspacePath"], "identity": scope["workspaceIdentity"]}
        put_private(default, json.dumps(saved_folder).encode())
        prompt = "Unconfirmed saved folder"
        expect(submit(prompt), "done", "Fixture finished.")
        assert "tools" not in seen[prompt][0]
        clear()

        put_private(registry, json.dumps({"version": 1, "roots": [saved_folder]}).encode())
        prompt = "Read saved Code folder"
        expect(submit(prompt), "done", "Fixture finished.")
        assert {row["function"]["name"] for row in seen[prompt][0]["tools"]} == RECOVERY_READ_TOOLS
        assert "synthetic Recovery worktree notes" in json.dumps(tool_results(seen[prompt][1]))
        clear()

        prompt = "Revoke saved Code folder"
        revoked = submit(prompt)
        assert started.wait(5)
        put_private(registry, b'{"version":1,"roots":[]}')
        release.set()
        assert "workspace changed or was revoked" in expect(revoked, "failed")["error"]
        clear()
        assert len(seen[prompt]) == 1
        started.clear()
        release.clear()

        prompt = "Replace before workspace read"
        displaced_id = submit(prompt, **scope)
        assert started.wait(5)
        workspace.rename(workspace.with_name("displaced"))
        private_dir(workspace)
        put_private(workspace / "notes.txt", b"unrelated replacement data")
        release.set()
        expect(displaced_id, "failed")
        assert len(seen[prompt]) == 1
        clear()

        profile_details = profile.stat()
        private_scope = {"workspacePath": str(profile), "workspaceIdentity": f"{profile_details.st_dev}:{profile_details.st_ino}"}
        assert "private profile" in expect(submit("Refuse the private profile", **private_scope), "failed")["error"]
        assert "Refuse the private profile" not in seen
        clear()


if __name__ == "__main__":
    parser = ArgumentParser(description=__doc__)
    parser.add_argument("--package", required=True, type=Path)
    arguments = parser.parse_args()
    with TemporaryDirectory(prefix="antimatter-recovery-inference-") as temporary:
        verify(arguments.package.resolve(strict=True), Path(temporary))
    print("Recovery used the saved model, streamed private output, handled stop and window closure, and refused browser prompts.")
