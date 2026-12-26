#!/usr/bin/env python3
"""Exercise the Code Review workspace on the standalone NIL server."""

from argparse import ArgumentParser
from hashlib import sha256
import json
import os
from pathlib import Path
import subprocess
import tempfile
from time import monotonic, sleep

from elf_package import packaged_server, private_env
from project_workflow import make_workspace
from smoke import bridge, request, serve


def git(root, *args):
    return subprocess.run(
        ["/usr/bin/git", "-C", root, "-c", "user.name=Review fixture",
         "-c", "user.email=fixture@example.invalid", *args],
        check=True, capture_output=True, timeout=10,
        env={"PATH": "/usr/bin:/bin", "GIT_CONFIG_NOSYSTEM": "1",
             "GIT_CONFIG_GLOBAL": "/dev/null", "LC_ALL": "C.UTF-8"},
    ).stdout


def prepare_repo(root):
    root.mkdir()
    git(root, "init", "-q")
    for name, content in {
        "edit λ.txt": "original\n", "deleted.txt": "to be deleted\n",
        "mode.sh": "#!/bin/sh\nexit 0\n", ".gitignore": "ignored.txt\n",
    }.items():
        (root / name).write_text(content, encoding="utf-8")
    git(root, "add", ".")
    git(root, "commit", "-qm", "Review baseline")
    (root / "edit λ.txt").write_text("staged\n", encoding="utf-8")
    git(root, "add", "edit λ.txt")
    (root / "edit λ.txt").write_text("working 🧪\n", encoding="utf-8")
    (root / "deleted.txt").unlink()
    (root / "mode.sh").chmod(0o755)
    (root / "added.txt").write_text("new\n", encoding="utf-8")
    (root / "ignored.txt").write_text("ignored\n", encoding="utf-8")


def call(port, channel, *args):
    code, raw = request(port, "POST", "/api/bridge", {
        "Origin": f"http://127.0.0.1:{port}", "Content-Type": "application/json",
    }, json.dumps({"channel": channel, "args": args}))
    return code, json.loads(raw)


def finish(port, root, code, payload, expected):
    deadline = monotonic() + 8
    receipt = payload.get("result", {}).get("receipt")
    while code == 200 and not payload["result"]["done"] and monotonic() < deadline:
        sleep(0.03)
        code, payload = call(port, "code-review:poll", root, receipt)
    assert code == expected, payload
    assert payload["ok"] == (expected == 200), payload
    return payload["result"]["result"] if expected == 200 else payload["error"]


def create(port, root, scope, *, status=200):
    return finish(port, root, *call(port, "code-review:create", root, {
        "title": "Review fixture", "scope": scope, "conversationId": "project-fixture",
    }), status)


def mutate(port, root, review, mutation, status=200):
    return finish(port, root, *call(port, "code-review:mutate",
                                  root, review["id"], review["revision"], mutation), status)


def main():
    parser = ArgumentParser(description=__doc__)
    parser.add_argument("--package", type=Path)
    package = parser.parse_args().package
    with tempfile.TemporaryDirectory(prefix="antimatter-code-review-") as temp:
        scratch = Path(temp).resolve()
        profile = scratch / "profile"
        workspace = scratch / "Review λ project"
        prepare_repo(workspace)
        index_bytes = (workspace / ".git/index").read_bytes()
        selected_root = scratch / "Selected source"
        selected_root.mkdir()
        selected = selected_root / "selection.ny"
        selected.write_text("header\n\nselected λ\nfinal\n", encoding="utf-8")
        hidden = scratch / "outside.txt"
        hidden.write_text("Outside workspace", encoding="utf-8")
        (selected_root / "escape.txt").symlink_to(hidden)
        (selected_root / "binary").write_bytes(b"binary\0")
        (selected_root / "wrong-utf8").write_bytes(b"invalid\xff")
        repo = str(workspace)
        folder = str(selected_root)
        variables = private_env(scratch) | {
            "GIT_DIR": str(scratch / "bogus"), "GIT_WORK_TREE": str(scratch / "bogus-worktree"),
        }

        def server():
            if package:
                return packaged_server(package.resolve(), scratch, variables | {"ANTIMATTER_STATE_DIR": str(profile)})
            return serve(profile, variables)

        with server() as port:
            bridge(port, "code-review:list", repo, status=422)
            make_workspace(port, selected_root)
            assert bridge(port, "code-review:list", folder) == []
            assert "Git repository" in create(port, folder, {"kind": "changes"}, status=422)
            for path in ("../outside.txt", ".git/config", "escape.txt", "binary", "wrong-utf8", "missing"):
                create(port, folder, {"kind": "file", "path": path}, status=422)
            create(port, folder, {"kind": "file", "path": "selection.ny", "startLine": 9}, status=422)
            saved_selection = create(port, folder, {"kind": "file", "path": "selection.ny", "startLine": 2, "endLine": 3})
            source = saved_selection["files"][0]
            assert source == {
                "path": "selection.ny", "status": "selected", "before": None, "beforeStartLine": 1,
                "startLine": 2, "after": "\nselected λ\n", "afterMode": "100644", "freshness": "unchanged",
                "fingerprint": sha256(selected.read_bytes()).hexdigest(),
            }, source
            assert saved_selection["author"] == {"kind": "human", "label": "You"}
            make_workspace(port, workspace)
            saved = create(port, repo, {"kind": "changes"})
            assert saved["conversationId"] == "project-fixture" and saved["revision"] == 1
            bridge(port, "code-review:read", folder, saved["id"], status=422)
            files = {file["path"]: file for file in saved["files"]}
            assert list(files) == ["added.txt", "deleted.txt", "edit λ.txt", "mode.sh"], files
            assert (files["added.txt"]["status"], files["added.txt"]["before"]) == ("added", None)
            assert (files["deleted.txt"]["status"], files["deleted.txt"]["after"]) == ("deleted", None)
            assert (files["edit λ.txt"]["before"], files["edit λ.txt"]["after"]) == ("original\n", "working 🧪\n")
            assert (files["mode.sh"]["beforeMode"], files["mode.sh"]["afterMode"]) == ("100644", "100755")
            assert all(item["freshness"] == "unchanged" for item in files.values())
            assert (workspace / ".git/index").read_bytes() == index_bytes
            good_anchor = {"path": "edit λ.txt", "side": "after", "startLine": 1, "endLine": 1}
            finding = {"kind": "finding", "finding": {
                "title": "Check behavior", "severity": "medium", "body": "Does the new line work?", "anchor": good_anchor,
            }}
            mutate(port, repo, saved, {"kind": "finding", "finding": {
                **finding["finding"], "anchor": {**good_anchor, "endLine": 2},
            }}, status=422)
            opened = mutate(port, repo, saved, finding)
            mutate(port, repo, saved, {"kind": "rename", "title": "Stale change"}, status=422)
            mutate(port, repo, opened, {"kind": "decision", "decision": "approved"}, status=422)
            finding_id = opened["findings"][0]["id"]
            replied = mutate(port, repo, opened, {"kind": "reply", "findingId": finding_id, "body": "Yes."})
            resolved = mutate(port, repo, replied, {"kind": "status", "findingId": finding_id, "status": "resolved"})
            assert len(resolved["findings"][0]["comments"]) == 3
            (workspace / "later.txt").write_text("independent change\n", encoding="utf-8")
            mutate(port, repo, resolved, {"kind": "decision", "decision": "approved"}, status=422)
            (workspace / "later.txt").unlink()
            approved = mutate(port, repo, resolved, {"kind": "decision", "decision": "approved"})
            assert approved["decision"] == "approved" and approved["decisionBy"]["kind"] == "human", approved
            reopened = mutate(port, repo, approved, {"kind": "status", "findingId": finding_id, "status": "open"})
            assert reopened["decision"] == "open" and "decisionBy" not in reopened
            renamed = mutate(port, repo, reopened, {"kind": "rename", "title": "Review resumed"})
            assert bridge(port, "code-review:list", repo)[0]["title"] == "Review resumed"
            selected.chmod(0o755)
            assert bridge(port, "code-review:read", folder, saved_selection["id"])["files"][0]["freshness"] == "changed"
            mutate(port, folder, saved_selection, {"kind": "decision", "decision": "approved"}, status=422)

        records = list(profile.glob("code-review-*/*.json"))
        assert len(records) == 2 and all(path.stat().st_mode & 0o777 == 0o600 for path in records)
        with server() as port:
            retained = bridge(port, "code-review:read", repo, renamed["id"])
            assert retained["revision"] == renamed["revision"]
            summary = bridge(port, "code-review:list", repo)[0]
            assert (summary["fileCount"], summary["findingCount"], summary["openCount"], summary["addressedCount"]) == (4, 1, 1, 0)
            assert "files" not in summary and "findings" not in summary
            original = scratch / "Original selected folder"
            selected_root.rename(original)
            selected_root.mkdir()
            bridge(port, "code-review:list", folder, status=422)

            unborn = scratch / "Unborn repository"
            nested = unborn / "scope"
            nested.mkdir(parents=True)
            git(unborn, "init", "-q")
            (unborn / "outside-scope.txt").write_text("outer draft\n", encoding="utf-8")
            (nested / "inside-scope.txt").write_text("inside draft\n", encoding="utf-8")
            git(unborn, "add", ".")
            make_workspace(port, nested)
            review = create(port, str(nested), {"kind": "changes"})
            assert [(file["path"], file["status"]) for file in review["files"]] == [("inside-scope.txt", "added")]
    print("Code Review snapshots, scope, findings, decisions, revisions and persistence passed.")


if __name__ == "__main__":
    main()
