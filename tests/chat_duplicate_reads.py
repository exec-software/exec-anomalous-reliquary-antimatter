"""Qualify duplicate read guardrails in the standalone native Chat turn."""

from argparse import ArgumentParser
import json
from pathlib import Path
import stat
from tempfile import TemporaryDirectory

from agent_tasks import application
from chat_partial_recovery import prepare
from elf_package import bridge
from image_preview import choose
from local_chat import MODEL, add_source
from memory_tools import Turn, call, names, provider, tool_results
from movie_media import private_dir, put_private
from movie_workbench import OWNER
from workspace_bridge import create_threads
from workspace_git_log import commit, git


PAGE = "duplicate-reads-fixture"
READ = "read_file"
PATH = "fixture.txt"
BASELINE = "Reviewed workspace text.\nSecond line.\n"
MESSAGE = "Identical workspace read in this batch. See tool result "


def read(id, **arguments):
    return call(id, READ, path=PATH, **arguments)


def start(port, source, name, mode="read", *, page=True):
    def invoke(address, channel, *args):
        if channel == "chat:stream" and page:
            request = prepare(address, source, name, args[0]["requestId"])
            return bridge(address, channel, request | {"useTools": True, "accessMode": mode}, OWNER, PAGE)
        return bridge(address, channel, *args)

    return Turn(port, source, name, mode=mode, owner=OWNER, invoke_bridge=invoke)


def results(request):
    return {item["tool_call_id"]: item["content"] for item in tool_results(request)}


def verify(bundle, room):
    profile = private_dir(room / "profile")
    workspace = private_dir(room / "workspace")
    record = profile / "chat-duplicate-reads.json"
    git(workspace, "init", "-q", "-b", "fixture-branch")
    commit(workspace, PATH, BASELINE)
    outside = room / "private-outside"
    outside.write_text("OUTSIDE-READ-SCOPE")
    (workspace / "outside").symlink_to(outside)
    spaced = read("spaced")
    spaced["function"]["arguments"] = '{ "path": "fixture.txt" }'
    scenarios = {
        "enabled": [[read("original"), call("listing", "list_directory"), read("repeat"), read("range", start_line=2, end_line=2)],
                    [read("new-round")]],
        "exact-arguments": [[read("compact"), spaced]],
        "different-tools": [[call("info", "workspace_info"), call("directory", "list_directory")]],
        "git": [[call("first-git", "git_status"), call("second-git", "git_status")]],
        "failure": [[call("first-failure", READ, path="outside"), call("second-failure", READ, path="outside")]],
        "off": [[read("off-first"), read("off-second")]],
        "no-page": [[read("no-page-first"), read("no-page-second")]],
        "mutations": [[read("before-write"), call("append-first", "write_file", path=PATH, content="Changed line.\n", append=True),
                       call("append-second", "write_file", path=PATH, content="Changed line.\n", append=True),
                       read("after-write")]],
        "overflow": [[read("overflow-first"), read("overflow-second")]],
        "overflow-whole-turn": [[read("budget-first"), read("budget-second")]],
        "binding-revoked": [[read("before-new-binding"), call("binding-approval", "write_file", path="must-not-exist.txt", content="blocked"),
                             read("not-in-this-binding")]],
        "revoked": [[read("first-read"), call("approval-gate", "write_file", path="must-not-exist.txt", content="blocked"),
                     read("stale-repeat")]],
    }
    with provider(scenarios, first_user=True) as (url, requests), application(bundle, room / "server", profile) as (port, _):
        bridge(port, "chat-duplicate-reads:get", status=403)
        bridge(port, "chat-duplicate-reads:set", "f" * 48, False, status=403)
        bridge(port, "chat-duplicate-reads:set", OWNER, "false", status=422)
        assert bridge(port, "chat-duplicate-reads:get", OWNER) is True and not record.exists()
        source = add_source(port, url, MODEL)
        create_threads(port, "primary")
        choose(port, room / "server/exchange", "primary", workspace)
        saved = bridge(port, "conversations:load")
        saved["threads"][0]["accessMode"] = "full"
        bridge(port, "conversations:save", saved)
        assert bridge(port, "chat:renderer-ready", OWNER, PAGE)

        first = start(port, source, "enabled")
        first.finish()
        sent = requests["enabled"]
        assert {READ, "list_directory"} <= names(sent[0])
        initial = results(sent[1])
        assert list(initial) == ["original", "listing", "repeat", "range"], initial
        assert initial["original"] == BASELINE and initial["repeat"] == MESSAGE + "original."
        assert initial["range"] == "2\tSecond line."
        assert results(sent[2])["new-round"] == BASELINE
        assert [row["status"] for row in first.activities()] == ["running", "done"] * 5

        start(port, source, "exact-arguments").finish()
        assert results(requests["exact-arguments"][-1]) == {"compact": BASELINE, "spaced": BASELINE}
        start(port, source, "different-tools").finish()
        different = results(requests["different-tools"][-1])
        assert different["info"].startswith("workspace: ") and different["directory"].startswith(".:\n")
        start(port, source, "git").finish()
        statuses = results(requests["git"][-1])
        assert "fixture-branch" in statuses["first-git"] and statuses["second-git"] == MESSAGE + "first-git."
        failed = start(port, source, "failure")
        failed.finish()
        failures = results(requests["failure"][-1])
        assert len(failures) == 2 and all("Could not read" in text for text in failures.values())
        assert "OUTSIDE-READ-SCOPE" not in json.dumps(requests["failure"])
        assert [row["status"] for row in failed.activities()] == ["running", "failed"] * 2

        start(port, source, "no-page", page=False).finish()
        assert list(results(requests["no-page"][-1]).values()) == [BASELINE, BASELINE]
        assert bridge(port, "chat-duplicate-reads:set", OWNER, False) is False
        assert json.loads(record.read_bytes()) == {"version": 1, "enabled": False}
        assert stat.S_IMODE(record.stat().st_mode) == 0o600
        start(port, source, "off").finish()
        assert list(results(requests["off"][-1]).values()) == [BASELINE, BASELINE]
        assert bridge(port, "chat-duplicate-reads:set", OWNER, True) is True

        start(port, source, "mutations", mode="full").finish()
        changed = BASELINE + "Changed line.\n" * 2
        mutated = results(requests["mutations"][-1])
        assert mutated["before-write"] == BASELINE and mutated["after-write"] == changed
        assert all(mutated[key].startswith("Appended ") for key in ("append-first", "append-second"))
        assert (workspace / PATH).read_text() == changed

        bridge(port, "model-workloads:setDefaultSettings", source["id"], MODEL, {"maxToolCallsPerMessage": 1})
        overflow = start(port, source, "overflow")
        overflow.finish()
        reads = [row for row in overflow.activities() if row["toolName"] == READ]
        assert [(row["callId"], row["status"]) for row in reads] == [("overflow-first", "running"), ("overflow-first", "done")], reads
        notices = [row for row in overflow.activities() if row["toolName"] == "tool_batch_limit"]
        assert len(notices) == 1 and notices[0]["status"] == "done", notices
        assert len(requests["overflow"]) == 2
        replay = requests["overflow"][-1]
        assert results(replay) == {"overflow-first": changed}
        assert "Only the first 1 were accepted." in replay["messages"][-1]["content"]

        bridge(port, "chat-turn-budget:set", OWNER, {"enabled": True, "limit": 1})
        rejected = start(port, source, "overflow-whole-turn")
        assert "0 of 1 used" in rejected.finish("failed")["error"] and not rejected.activities()
        assert len(requests["overflow-whole-turn"]) == 1
        bridge(port, "chat-turn-budget:set", OWNER, {"enabled": False, "limit": 1})
        bridge(port, "model-workloads:setDefaultSettings", source["id"], MODEL, {"maxToolCallsPerMessage": 4})

        rebound = start(port, source, "binding-revoked", mode="ask")
        approval = rebound.approval("write_file")
        # Simulate a durable scope change while the same physical root remains.
        snapshot = profile / "conversations.json"
        revoked_snapshot = json.loads(snapshot.read_bytes())
        revoked_snapshot["threads"][0]["workspaceBinding"]["confirmed"] = False
        replacement = profile / "fixture-revoked-snapshot"
        put_private(replacement, json.dumps(revoked_snapshot).encode())
        replacement.replace(snapshot)
        assert rebound.invoke("tools:approve", approval["approvalId"], False)
        assert "confirmed workspace changed" in rebound.finish("failed")["error"]
        assert len(requests["binding-revoked"]) == 1 and not (workspace / "must-not-exist.txt").exists()
        choose(port, room / "server/exchange", "primary", workspace)

        revoked = start(port, source, "revoked", mode="ask")
        revoked.approval("write_file")
        old = room / "previous-root"
        workspace.rename(old)
        workspace.mkdir(mode=0o700)
        (workspace / PATH).write_text("REBOUND-ROOT-SCOPE")
        error = revoked.finish("failed")["error"]
        assert "confirmed workspace changed" in error
        assert len(requests["revoked"]) == 1 and "REBOUND-ROOT-SCOPE" not in json.dumps(revoked.events)
        assert not (workspace / "must-not-exist.txt").exists() and not (old / "must-not-exist.txt").exists()
        assert bridge(port, "chat-duplicate-reads:set", OWNER, False) is False

    with application(bundle, room / "reopened", profile) as (port, _):
        assert bridge(port, "chat-duplicate-reads:get", OWNER) is False
        record.chmod(0o644)
        stored = record.read_bytes()
        bridge(port, "chat-duplicate-reads:get", OWNER, status=422)
        bridge(port, "chat-duplicate-reads:set", OWNER, True, status=422)
        assert record.read_bytes() == stored and stat.S_IMODE(record.stat().st_mode) == 0o644
        record.unlink()
        put_private(outside, stored)
        record.symlink_to(outside)
        bridge(port, "chat-duplicate-reads:get", OWNER, status=422)
        bridge(port, "chat-duplicate-reads:set", OWNER, True, status=422)
        assert record.is_symlink() and outside.read_bytes() == stored


if __name__ == "__main__":
    parser = ArgumentParser(description=__doc__)
    parser.add_argument("--package", type=Path, required=True)
    options = parser.parse_args()
    with TemporaryDirectory(prefix="antimatter-duplicate-reads-") as folder:
        verify(options.package.resolve(strict=True), Path(folder))
    print("Native Chat collapsed exact successful workspace reads in one batch and preserved every provider tool ID, writes, limits and root revocation.")
