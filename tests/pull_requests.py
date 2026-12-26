#!/usr/bin/env python3
"""Exercise read-only Pull requests over the Matrix bridge with executable fixtures."""

import argparse
import json
import os
from pathlib import Path
import shutil
import tempfile
import time

from elf_package import packaged_server, private_env
from smoke import bridge, request, serve
from workspace_bridge import create_threads, pick

SUMMARY_FIELDS = "number,title,author,isDraft,baseRefName,headRefName,updatedAt,reviewDecision,statusCheckRollup"
DETAIL_FIELDS = f"{SUMMARY_FIELDS},body,files,changedFiles,additions,deletions"
REPO = "github.com/Execute-Org/antimatter.fixture"
TOKEN = "SECRET-THIS-MUST-NEVER-REACH-THE-BRIDGE"

FIXTURE = '''
import json
import os
from pathlib import Path
import sys
import time

tool = Path(sys.argv[0]).name
args = sys.argv[1:]
cwd = str(Path.cwd())
data = json.loads(Path(os.environ["PR_FIXTURE"]).read_text())
with Path(os.environ["PR_AUDIT"]).open("a") as stream:
    stream.write(json.dumps({"tool": tool, "args": args, "cwd": cwd, "mode": data.get("mode")}) + "\\n")
assert os.environ.get("GH_HOST") == "github.com"
assert os.environ.get("GH_PROMPT_DISABLED") == "1"
assert os.environ.get("GIT_TERMINAL_PROMPT") == "0"
assert "GIT_DIR" not in os.environ and "GIT_WORK_TREE" not in os.environ and "GH_REPO" not in os.environ
if tool == "git":
    if args == ["rev-parse", "--show-toplevel"]:
        print(data.get("reportedRoot", cwd))
    elif args == ["remote", "get-url", "origin"] and data.get("origin"):
        print(data["origin"])
    else:
        print(data["diagnostic"], file=sys.stderr)
        sys.exit(1)
    sys.exit(0)
mode = data.get("mode")
if mode == "delayed":
    time.sleep(8)
if mode in ("authentication", "unreachable", "failure"):
    print(data["diagnostic"], file=sys.stderr)
    sys.exit(1)
if mode == "oversized":
    print("!" * (2 * 1024 * 1024))
    sys.exit(0)
if mode == "malformed":
    print("[")
    sys.exit(0)
assert args[0] == "pr" and args[1] in ("list", "view", "diff")
if args[1] == "diff":
    print(data["patch"], end="")
    sys.exit(0)
print(json.dumps(data["items"] if args[1] == "list" else data["detail"], ensure_ascii=False))
'''


def scoped_workspace(port, workspace, thread):
    assert pick(port, str(workspace), thread) == str(workspace)
    state = bridge(port, "mcp:workspaceState", thread)
    assert state["confirmed"] and state["available"] and state["path"] == str(workspace)
    return (state["path"], thread, state["identity"])


def finish(port, started, status=200):
    if started["done"]:
        assert status == 200
        return started["result"]
    deadline = time.monotonic() + 4
    while time.monotonic() < deadline:
        body = json.dumps({"channel": "pull-requests:poll", "args": [started["receipt"]]})
        actual, raw = request(port, "POST", "/api/bridge", {
            "Origin": f"http://127.0.0.1:{port}", "Content-Type": "application/json",
        }, body)
        assert TOKEN.encode() not in raw, raw
        payload = json.loads(raw)
        if actual == 200 and not payload["result"]["done"]:
            time.sleep(0.025)
            continue
        assert actual == status, (actual, payload)
        return payload["result"]["result"] if status == 200 else payload["error"]
    raise AssertionError("Pull requests job did not complete")


def fixture_data():
    first = {
        "number": 22, "title": "Older", "author": None, "isDraft": True,
        "updatedAt": "2026-11-01T04:13:11Z", "reviewDecision": "CHANGES_REQUESTED",
        "statusCheckRollup": [{"state": "PENDING"}, {"conclusion": "TIMED_OUT"}],
    }
    second = {
        "number": 74, "title": "Better <button> 🧪", "url": "javascript:alert(1)",
        "author": {"login": "Ada"}, "baseRefName": "main", "headRefName": "fix/état",
        "isDraft": False, "updatedAt": "2026-12-01T07:27:11Z", "reviewDecision": "APPROVED",
        "statusCheckRollup": [{"conclusion": "SUCCESS"}, {"state": "NEUTRAL"}],
    }
    files = [{"path": "src/hello.ny", "additions": -1, "deletions": 1}]
    files += [{"path": f"src/{index}.matrix", "additions": 2, "deletions": 3} for index in range(1000)]
    return {
        "origin": "ssh://git@github.com/Execute-Org/antimatter.fixture.git",
        "diagnostic": TOKEN,
        "items": [first, second],
        "detail": {
            **second, "body": "Body <strong>\n" + "🧪" * 32768, "files": files,
            "changedFiles": 1050, "additions": 123, "deletions": 45, "unknown": TOKEN,
        },
    }


def shell_utilities(binaries):
    system_dirs = "/usr/bin:/bin"
    for name in ("dirname", "grep", "mkdir", "mktemp", "basename", "rm", "sleep"):
        source = shutil.which(name, path=system_dirs)
        assert source, name
        (binaries / name).symlink_to(source)


def check(root, package):
    binaries = root / "private-bin"
    binaries.mkdir()
    shell_utilities(binaries)
    for name in ("git", "gh"):
        executable = binaries / name
        executable.write_text("#!/usr/bin/python3\n" + FIXTURE, encoding="utf-8")
        executable.chmod(0o700)

    workspace = root / "confirmed project"
    workspace.mkdir()
    another = root / "other workspace"
    another.mkdir()
    data_file = root / "fixture.json"
    audit_file = root / "audit.jsonl"
    audit_file.touch()
    env = {
        "PATH": str(binaries), "PR_AUDIT": str(audit_file), "PR_FIXTURE": str(data_file),
        "GIT_DIR": str(another), "GIT_WORK_TREE": str(another), "GH_REPO": "outside/repository",
        "GH_TOKEN": TOKEN, "GITHUB_TOKEN": TOKEN,
    }
    profile = root / "state"

    def server():
        if package:
            return packaged_server(package, root, private_env(root / "runtime") | env | {
                "ANTIMATTER_STATE_DIR": str(profile),
            })
        return serve(profile, env)

    data = fixture_data()

    def configure(**changes):
        data_file.write_text(json.dumps(data | changes), encoding="utf-8")

    def audit():
        return [json.loads(line) for line in audit_file.read_text().splitlines()]

    configure()
    with server() as port:
        assert bridge(port, "pull-requests:list")["result"]["issue"]["kind"] == "no-workspace"
        assert audit() == []
        create_threads(port, "one", "two")
        scope = scoped_workspace(port, workspace, "one")
        other_scope = scoped_workspace(port, another, "two")
        for bad in [(str(workspace), "two", scope[2]), (*scope[:2], "stale"), (scope[0], "", scope[2]),
                    (other_scope[0], "one", other_scope[2])]:
            bridge(port, "pull-requests:list", *bad, status=422)
        for invalid in (0, -1, 1.5, 9007199254740992, "74", "74; echo unexpected"):
            bridge(port, "pull-requests:read", *scope, invalid, status=400)
        bridge(port, "pull-requests:poll", "x" * 48, status=422)
        assert audit() == []

        listing = finish(port, bridge(port, "pull-requests:list", *scope))
        assert listing["issue"] is None and listing["limit"] == 100, listing
        assert abs(listing["fetchedAt"] - time.time() * 1000) < 30_000, listing
        assert listing["repository"] == {
            "workspace": str(workspace), "owner": "Execute-Org", "name": "antimatter.fixture",
            "slug": "Execute-Org/antimatter.fixture", "url": f"https://{REPO}",
        }
        fresh, old = listing["items"]
        assert (fresh["number"], fresh["url"], fresh["author"], fresh["checks"], fresh["review"]) == (
            74, f"https://{REPO}/pull/74", "Ada", "passing", "approved",
        ), fresh
        assert (old["number"], old["draft"], old["author"], old["checks"], old["review"]) == (
            22, True, "Unknown author", "failing", "changes-requested",
        ), old
        assert fresh["title"] == data["items"][1]["title"] and fresh["head"] == "fix/état"
        assert [entry["args"] for entry in audit()] == [
            ["rev-parse", "--show-toplevel"], ["remote", "get-url", "origin"],
            ["pr", "list", "--repo", REPO, "--state", "open", "--limit", "100", "--json", SUMMARY_FIELDS],
        ]

        detail = finish(port, bridge(port, "pull-requests:read", *scope, 74))
        assert detail["pullRequest"] == fresh and detail["repository"] == listing["repository"]
        assert detail["body"].startswith("Body <strong>\n🧪") and len(detail["body"].encode()) <= 65536, (repr(detail["body"][:40]), len(detail["body"].encode()))
        assert detail["files"][0] == {"path": "src/hello.ny", "additions": 0, "deletions": 1}
        assert detail["changedFiles"] == 1050 and len(detail["files"]) == 1000 and detail["filesTruncated"]
        assert detail["files"][-1] == {"path": "src/998.matrix", "additions": 2, "deletions": 3}
        assert (detail["additions"], detail["deletions"]) == (123, 45)
        assert TOKEN not in json.dumps(detail)
        assert audit()[-1]["args"] == ["pr", "view", "74", "--repo", REPO, "--json", DETAIL_FIELDS]
        assert all(entry["cwd"] == str(workspace) for entry in audit())

        configure(detail={**data["detail"], "changedFiles": 0})
        counted = finish(port, bridge(port, "pull-requests:read", *scope, 74))
        assert counted["changedFiles"] == 1001 and counted["filesTruncated"]
        assert counted["files"] == detail["files"]


        configure(items=[])
        assert finish(port, bridge(port, "pull-requests:list", *scope))["items"] == []
        configure(items=[{**data["items"][0], "number": n} for n in range(1, 110)])
        limited = finish(port, bridge(port, "pull-requests:list", *scope))
        assert [item["number"] for item in limited["items"]] == list(range(1, 101))

        for settings, kind in [
            ({"reportedRoot": str(root)}, "not-repository"),
            ({"origin": ""}, "no-origin"),
            ({"origin": f"https://{TOKEN}@github.com/Execute-Org/antimatter.fixture"}, "unsupported-origin"),
            ({"origin": "git@github.com:Execute-Org/antimatter.fixture;echo"}, "unsupported-origin"),
            ({"origin": "https://github.com.evil.invalid/Execute-Org/antimatter.fixture"}, "unsupported-origin"),
            ({"mode": "authentication", "diagnostic": f"HTTP 401 {TOKEN}"}, "authentication"),
            ({"mode": "unreachable", "diagnostic": f"could not resolve {TOKEN}"}, "unreachable"),
            ({"mode": "failure"}, "failed"),
            ({"mode": "malformed"}, "failed"),
            ({"mode": "oversized"}, "failed"),
        ]:
            prior = len(audit())
            configure(**settings)
            result = finish(port, bridge(port, "pull-requests:list", *scope))
            assert result["issue"]["kind"] == kind and result["items"] == [], (kind, result)
            if kind in ("not-repository", "no-origin", "unsupported-origin"):
                assert all(entry["tool"] == "git" for entry in audit()[prior:])

        configure(mode="authentication", diagnostic=f"gh auth login; {TOKEN}")
        assert "GitHub CLI needs access" in finish(port, bridge(port, "pull-requests:read", *scope, 74), 422)
        configure(detail={**data["detail"], "number": 75})
        assert "could not read" in finish(port, bridge(port, "pull-requests:read", *scope, 74), 422)

        def wait_for_slow_cli():
            deadline = time.monotonic() + 3
            while time.monotonic() < deadline:
                if len(audit()) > prior and audit()[-1]["tool"] == "gh" and audit()[-1]["mode"] == "delayed":
                    return
                time.sleep(0.025)
            raise AssertionError("Delayed fixture did not start")

        configure(mode="delayed")
        prior = len(audit())
        pending = bridge(port, "pull-requests:list", *scope)
        wait_for_slow_cli()
        assert not bridge(port, "pull-requests:poll", pending["receipt"])["done"]
        assert request(port, "GET", "/healthz")[0] == 200
        assert bridge(port, "pull-requests:cancel", pending["receipt"]) is None
        bridge(port, "pull-requests:poll", pending["receipt"], status=422)

        prior = len(audit())
        pending = bridge(port, "pull-requests:list", *scope)
        wait_for_slow_cli()
        scoped_workspace(port, another, "one")
        assert "folder changed" in finish(port, pending, 422)

    configure(origin="git@github.com:Execute-Org/antimatter.fixture.GIT/")
    (binaries / "gh").unlink()
    with server() as port:
        state = bridge(port, "mcp:workspaceState", "two")
        scope = (state["path"], "two", state["identity"])
        result = finish(port, bridge(port, "pull-requests:list", *scope))
        assert result["issue"]["kind"] == "gh-missing" and result["repository"]["url"] == f"https://{REPO}"
    (binaries / "git").unlink()
    with server() as port:
        result = finish(port, bridge(port, "pull-requests:list", *scope))
        assert result["issue"]["kind"] == "git-missing" and result["repository"] is None


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--package", type=Path, help="Test a relocated standalone ELF bundle")
    options = parser.parse_args()
    with tempfile.TemporaryDirectory(prefix="antimatter-pull-requests-") as temporary:
        check(Path(temporary), options.package and options.package.resolve())
    print("Pull requests bridge fixture passed")
