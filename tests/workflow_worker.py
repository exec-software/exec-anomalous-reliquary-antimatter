#!/usr/bin/env python3
"""Exercise a private workflow worker against a disposable numeric-loopback model."""

from argparse import ArgumentParser
import json
from pathlib import Path
import subprocess
from tempfile import TemporaryDirectory
from threading import Event

from elf_package import private_env
from local_chat import MODEL
from memory_tools import call, provider
from movie_media import private_dir, put_private

SOURCE = Path(__file__).resolve().parents[1]
ALLOWED = {"read_file", "edit_file", "write_file"}
MARKER = "private-issue-a"


def inspect(root):
    info = root.stat()
    return f"{info.st_dev}:{info.st_ino}"


def results(request):
    return [message["content"] for message in request["messages"] if message["role"] == "tool"]


def verify(interpreter, artifact, room):
    profile = private_dir(room / "private profile")
    workspace = private_dir(profile / "issue workspaces")
    issue = private_dir(workspace / "ISSUE-A")
    other = private_dir(workspace / "ISSUE-B")
    changed = private_dir(workspace / "ISSUE-C")
    env = private_env(room / "runtime")
    put_private(issue / "settings.txt", f"old value\n{MARKER}\n".encode())
    put_private(issue / ".antimatter-workflow-owner", b"private-issue-owner\n")
    put_private(other / "settings.txt", b"do not modify another issue\n")
    put_private(changed / "settings.txt", b"workspace before replacement\n")
    (issue / "other-link").symlink_to(other, target_is_directory=True)
    (issue / "other-hardlink.txt").hardlink_to(other / "settings.txt")
    git = private_dir(issue / ".git")
    put_private(git / "config", b"private git metadata\n")
    original = f"old value\n{MARKER}\n"
    started = {name: Event() for name in ("Replaced checkout", "Cancelled checkout")}
    release = {name: Event() for name in started}

    def held(name, round_number):
        if name in started and round_number == 0:
            started[name].set()
            assert release[name].wait(8), name

    plans = {
        "Read-only QA": [[
            call("read", "read_file", path="settings.txt", start_line=2),
            call("edit", "edit_file", path="settings.txt", old_string="old value", new_string="forged edit"),
            call("create", "write_file", path="forged-parent/file.txt", content="forged create"),
        ], [
            call("owner", "read_file", path=".antimatter-workflow-owner"),
            call("cross", "read_file", path="../ISSUE-B/settings.txt"),
        ]],
        "Read-only budget": [[call("edit", "edit_file", path="settings.txt", old_string="old value", new_string="forged edit")], [
            call("read1", "read_file", path="settings.txt"), call("read2", "read_file", path="settings.txt"),
        ]],
        "Actual workspace": [[call("read", "read_file", path="settings.txt", start_line=2)], [
            call("edit", "edit_file", path="settings.txt", old_string="old value", new_string="updated value"),
            call("create", "write_file", path="new/result.txt", content="created from issue A\n"),
        ]],
        "Denied surfaces": [[
            call("shell", "run_command", command="touch should-not-exist"),
            call("memory", "memory_store", name="worker-private-marker"),
            call("git", "git_status"),
            call("prompts", "ask_question", question="No desktop prompt"),
        ], [
            call("cross", "read_file", path="../ISSUE-B/settings.txt"),
            call("symlink", "edit_file", path="other-link/settings.txt", old_string="do not modify another issue", new_string="wrong"),
            call("overwrite", "write_file", path="settings.txt", content="wrong"),
            call("metadata", "read_file", path=".git/config"),
        ], [
            call("owner", "read_file", path=".antimatter-workflow-owner"),
            call("owner-prefix", "edit_file", path="./.antimatter-workflow-owner", old_string="unknown-marker", new_string="wrong"),
            call("hardlink", "read_file", path="other-hardlink.txt"),
        ]],
        "Total budget": [[call("read", "read_file", path="settings.txt")], [
            call("replace1", "edit_file", path="settings.txt", old_string="updated value", new_string="over budget"),
            call("create1", "write_file", path="over-budget.txt", content="over budget"),
        ]],
        "Replaced checkout": [[call("wrong", "write_file", path="must-not-publish", content="stale result")]],
        "Cancelled checkout": [[call("stop", "write_file", path="must-not-publish", content="cancelled result")]],
    }

    with provider(plans, before_response=held) as (url, seen):
        store = {"version": 1, "choice": None, "sources": [{"id": "fixture-source", "name": "Fixture only",
                 "kind": "llama-cpp", "protocol": "openai-chat", "baseUrl": url,
                 "createdAt": 1, "supportsStreaming": True, "requiresCredential": False,
                 "models": [{"id": MODEL, "name": MODEL}]}]}
        config = profile / "local-providers.json"
        put_private(config, json.dumps(store).encode())

        def invocation(case, root=issue, budget=10, control="", identity=None, read_only=False, **extra):
            name = case.replace(" ", "-").lower()
            request = room / (name + ".json")
            packet = {"requestId": "pipeline-" + name, "providerId": "fixture-source", "model": MODEL,
                      "messages": [{"role": "user", "content": case}], "useTools": True} | extra
            put_private(request, json.dumps(packet).encode())
            return [interpreter, "--no-ai", str(artifact), "--", str(profile), str(root), identity or inspect(root),
                    str(request), str(budget), str(control), "read-only" if read_only else "writable"]

        def decoded(completed):
            assert completed.returncode == 0 and not completed.stderr, completed
            return [json.loads(line) for line in completed.stdout.splitlines()]

        def run(*args, **options):
            return decoded(subprocess.run(invocation(*args, **options), text=True, env=env, capture_output=True, timeout=14))

        reviewed = run("Read-only QA", budget=5, read_only=True, accessMode="full", allowWrites=True)
        assert reviewed[-1]["phase"] == "complete" and len(reviewed[0]["receipt"]) == 48, reviewed
        answers = results(seen["Read-only QA"][2])
        assert len(answers) == 5 and MARKER in answers[0], answers
        assert all("unavailable to a workflow worker" in answer for answer in answers[1:3]), answers
        assert "owner record" in answers[3] and "private-issue-owner" not in str(seen["Read-only QA"]), answers
        assert "safe workspace-relative path" in answers[-1] and not seen["Read-only QA"][2].get("tools"), answers
        assert (issue / "settings.txt").read_text() == original and not (issue / "forged-parent").exists()
        exhausted = run("Read-only budget", budget=2, read_only=True)
        assert exhausted[-1]["phase"] == "failed" and "workflow tool budget" in exhausted[-1]["error"], exhausted
        assert len(seen["Read-only budget"]) == 2
        assert (issue / "settings.txt").read_text() == original

        completed = run("Actual workspace", budget=3)
        assert completed[-1].get("phase") == "complete" and len(completed[0]["receipt"]) == 48, completed
        assert (issue / "settings.txt").read_text() == original.replace("old value", "updated value")
        assert (issue / "new/result.txt").read_text() == "created from issue A\n"
        assert len(results(seen["Actual workspace"][1])) == 1 and MARKER in results(seen["Actual workspace"][1])[0]
        assert any("Replaced 1" in result for result in results(seen["Actual workspace"][2]))
        assert seen["Actual workspace"][2].get("tools", []) == []
        assert any(update.get("inferenceMetrics") for update in completed[1:])

        denied = run("Denied surfaces", budget=12)
        assert denied[-1]["phase"] == "complete"
        assert all("unavailable to a workflow worker" in answer for answer in results(seen["Denied surfaces"][1]))
        refusals = results(seen["Denied surfaces"][2])[-4:]
        assert len(refusals) == 4 and "Git metadata" in refusals[-1]
        assert "only create" in refusals[-2]
        assert "owner record" in results(seen["Denied surfaces"][3])[-3]
        assert "private-issue-owner" not in str(seen["Denied surfaces"])
        assert "do not modify another issue" not in results(seen["Denied surfaces"][3])[-1]
        assert not (issue / "should-not-exist").exists()

        limited = run("Total budget", budget=2)
        assert limited[-1]["phase"] == "failed" and "workflow tool budget" in limited[-1]["error"]
        assert not (issue / "over-budget.txt").exists() and "over budget" not in (issue / "settings.txt").read_text()

        for case in ("Replaced checkout", "Cancelled checkout"):
            control = room / "cancel-worker" if case == "Cancelled checkout" else ""
            with subprocess.Popen(invocation(case, changed, control=control), text=True, env=env,
                                  stdout=subprocess.PIPE, stderr=subprocess.PIPE) as process:
                try:
                    assert started[case].wait(5), case
                    if control:
                        control.touch()
                    else:
                        moved = changed.rename(workspace / "old checkout")
                        private_dir(changed)
                        put_private(changed / "settings.txt", b"replacement inode\n")
                    output, errors = process.communicate(timeout=8)
                    stopped = decoded(subprocess.CompletedProcess(None, process.returncode, output, errors))
                    if control:
                        assert stopped[-1]["phase"] == "cancelled"
                    else:
                        assert "workspace changed" in stopped[-1]["error"].lower(), stopped
                        assert not (moved / "must-not-publish").exists()
                    assert not (changed / "must-not-publish").exists()
                finally:
                    release[case].set()
                    if process.poll() is None:
                        process.kill()

        for case, options in (
            ("Desktop thread denied", {"threadId": "desktop-thread"}),
            ("Other namespace denied", {"requestId": "ordinary-chat-request"}),
            ("Profile root denied", {"root": profile}),
            ("Wrong inode denied", {"identity": "0:0"}),
        ):
            assert run(case, **options)[-1].get("error"), case
        for case, requests in seen.items():
            allowed = {"read_file"} if case.startswith("Read-only") else ALLOWED
            assert requests[0].get("tools"), case
            assert all({item["function"]["name"] for item in row["tools"]} == allowed
                       for row in requests if row.get("tools")), case
        assert (other / "settings.txt").read_text() == "do not modify another issue\n"
        assert (git / "config").read_text() == "private git metadata\n"
        assert not (profile / "conversations.json").exists() and not (profile / "workspace-roots.json").exists()
        assert json.loads(config.read_text()) == store


if __name__ == "__main__":
    parser = ArgumentParser(description=__doc__)
    for argument in ("compiler", "interpreter", "stdlib", "web"):
        parser.add_argument("--" + argument, required=True, type=lambda item: Path(item).resolve(strict=True))
    args = parser.parse_args()
    with TemporaryDirectory(prefix="antimatter-workflow-worker-") as folder:
        root = Path(folder).resolve()
        for encoding, flags in (("text", []), ("binary", ["--emit-binary-nil"])):
            artifact = root / (encoding + ".nil")
            subprocess.run([args.compiler, "--quiet", "--no-bundle", *flags, "-I", args.stdlib,
                            "-I", args.web / "src", "-I", SOURCE / "backend", "-o", artifact,
                            SOURCE / "tests/workflow_worker.matrix"], check=True, timeout=25)
            verify(args.interpreter, artifact, private_dir(root / encoding))
    print("Private workflows verified scoped read-only and writable workers, budgets, and stale and unrelated refusals.")
