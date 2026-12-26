"""Exercise native Chat Git status and diff with synthetic local repositories."""
from argparse import ArgumentParser
from pathlib import Path
from tempfile import TemporaryDirectory

from elf_package import packaged_server, private_env
from image_preview import choose
from local_chat import MODEL, add_source
from memory_tools import Turn, call, names, provider, tool_results
from movie_media import private_dir, put_private
from movie_workbench import OWNER
from workspace_bridge import create_threads
from workspace_git_log import commit, git


def check(bundle, room):
    workspace = private_dir(room / "confirmed workspace")
    outside = private_dir(room / "outside")
    no_repo = private_dir(room / "narrow")
    packed = private_dir(room / "packed-split")
    git(workspace, "init", "-q", "-b", "fixture-branch")
    git(outside, "init", "-q")
    git(packed, "init", "-q", "--object-format=sha256", "-b", "packed-fixture")
    commit(packed, "packed.txt", "packed fixture baseline")
    git(packed, "pack-refs", "--all")
    (packed / "packed.txt").write_text("packed fixture staged\n", encoding="utf-8")
    git(packed, "add", "--", "packed.txt")
    git(packed, "update-index", "--split-index")
    expected_packed = git(packed, "status", "--short", "--branch").strip()
    commit(outside, "private.txt", "NOT-CONFIRMED-CONTENT")
    literal = "fixture[1].txt"
    commit(workspace, literal, "index baseline")
    commit(workspace, "another.txt", "other baseline")
    git(workspace, "update-ref", "refs/remotes/origin/fixture-branch", "HEAD")
    git(workspace, "config", "remote.origin.fetch", "+refs/heads/*:refs/remotes/origin/*")
    git(workspace, "config", "branch.fixture-branch.remote", "origin")
    git(workspace, "config", "branch.fixture-branch.merge", "refs/heads/fixture-branch")
    (workspace / ".gitattributes").write_text("*.txt filter=fixture diff=fixture\n", encoding="utf-8")
    git(workspace, "add", "--", ".gitattributes")
    git(workspace, "commit", "--no-gpg-sign", "-qm", "attribute fixture")
    (workspace / literal).write_text("index staged\n", encoding="utf-8")
    git(workspace, "add", "--", literal)
    (workspace / literal).write_text("index working\n", encoding="utf-8")
    (workspace / "another.txt").write_text("other working content\n", encoding="utf-8")
    (workspace / "untracked.txt").write_text("unchanged untracked payload\n", encoding="utf-8")
    expected_status = git(workspace, "status", "--short", "--branch").strip()
    assert "origin/fixture-branch [ahead 1]" in expected_status
    # Unknown executables and an included configuration must remain inert data.
    adjacent = outside / "unused.config"
    adjacent.write_text("[fixture\n", encoding="utf-8")
    absent_helper = str(outside / "no-such-helper")
    git(workspace, "config", "filter.fixture.clean", absent_helper)
    git(workspace, "config", "filter.fixture.required", "true")
    git(workspace, "config", "diff.fixture.command", absent_helper)
    git(workspace, "config", "diff.fixture.textconv", absent_helper)
    with (workspace / ".git/config").open("a", encoding="utf-8") as config:
        config.write(f"\n[include]\n\tpath = {adjacent}\n")
    original = {name: (workspace / ".git" / name).read_bytes() for name in ("HEAD", "index", "config")}

    exchange = private_dir(room / "window")
    put_private(exchange / "window-authority", OWNER.encode())
    profile = room / "profile"
    env = private_env(room / "runtime") | {
        "ANTIMATTER_FOLDER_EXCHANGE": str(exchange),
        "ANTIMATTER_STATE_DIR": str(profile),
        "GIT_DIR": str(outside / ".git"),
        "GIT_WORK_TREE": str(outside),
        "GIT_INDEX_FILE": str(outside / ".git/index"),
    }
    scenarios = {
        "working-changes": [[call("status", "git_status"), call("unstaged", "git_diff"),
                             call("staged", "git_diff", staged="true"),
                             call("literal", "git_diff", path=literal, staged=True)]],
        "path-checked": [[call("selected", "git_diff", path="another.txt"),
                          call("no-staged", "git_diff", path="another.txt", staged="true")]],
        "bad-arguments": [[call("outside", "git_diff", path=str(outside / "private.txt")),
                           call("wrong-flag", "git_diff", staged="other"),
                           call("status-path", "git_status", path=".")]],
        "missing-repository": [[call("missing", "git_status")]],
        "alternates": [[call("external", "git_diff")]],
        "packed-split-index": [[call("packed-status", "git_status"), call("packed-diff", "git_diff", staged="true")]],
        "without-authority": [],
        "unconfirmed-folder": [],
    }
    with provider(scenarios) as (url, captured), packaged_server(bundle, room, env, use_fixture_exchange=True) as port:
        create_threads(port, "primary", "narrow", "unconfirmed", "packed")
        choose(port, exchange, "primary", workspace)
        choose(port, exchange, "narrow", no_repo)
        choose(port, exchange, "packed", packed)
        source = add_source(port, url, MODEL)
        turn = Turn(port, source, "working-changes", mode="read", owner=OWNER)
        turn.finish()
        offered = names(captured["working-changes"][0])
        assert "git_status" in offered and "git_diff" in offered and "git_log" in offered
        status, unstaged, staged, literal_diff = [r["content"] for r in tool_results(captured["working-changes"][-1])]
        assert status == f"branch: fixture-branch\n\n{expected_status}", (status, expected_status)
        assert "MM fixture[1].txt" in status and " M another.txt" in status and "?? untracked.txt" in status, status
        assert "+index working" in unstaged and "-index staged" in unstaged and "+other working" in unstaged, unstaged
        assert "-index baseline" in staged and "+index staged" in staged and "working" not in staged, staged
        assert literal_diff == staged, literal_diff
        assert "diff --git a/fixture[1].txt b/fixture[1].txt" in staged and "1 file changed" in staged, staged
        assert "untracked payload" not in unstaged and "NOT-CONFIRMED" not in status + unstaged + staged
        assert all(activity["tier"] == "read" for activity in turn.activities()), turn.activities()

        Turn(port, source, "path-checked", owner=OWNER).finish()
        selected, unchanged = [r["content"] for r in tool_results(captured["path-checked"][-1])]
        assert "another.txt" in selected and literal not in selected and unchanged == "(no output)", (selected, unchanged)
        Turn(port, source, "bad-arguments", owner=OWNER).finish()
        escaped, flag, disallowed = [r["content"] for r in tool_results(captured["bad-arguments"][-1])]
        assert "outside the confirmed workspace" in escaped and "true or false" in flag and "does not accept arguments" in disallowed
        Turn(port, source, "missing-repository", thread="narrow", owner=OWNER).finish()
        assert "its own Git directory" in tool_results(captured["missing-repository"][-1])[0]["content"]
        Turn(port, source, "packed-split-index", thread="packed", owner=OWNER).finish()
        packed_status, packed_diff = [r["content"] for r in tool_results(captured["packed-split-index"][-1])]
        assert packed_status == f"branch: packed-fixture\n\n{expected_packed}", packed_status
        assert "-packed fixture baseline" in packed_diff and "+packed fixture staged" in packed_diff, packed_diff
        Turn(port, source, "without-authority").finish()
        Turn(port, source, "unconfirmed-folder", thread="unconfirmed", owner=OWNER).finish()
        for reason in ("without-authority", "unconfirmed-folder"):
            assert "git_status" not in names(captured[reason][0]) and "git_diff" not in names(captured[reason][0])

        alternates = workspace / ".git/objects/info/alternates"
        alternates.write_text(str(outside / ".git/objects") + "\n", encoding="utf-8")
        Turn(port, source, "alternates", owner=OWNER).finish()
        assert "external object store" in tool_results(captured["alternates"][-1])[0]["content"]
        alternates.unlink()
        assert not list(profile.glob("chat-git-query-*"))
    assert {name: (workspace / ".git" / name).read_bytes() for name in original} == original
    assert (workspace / literal).read_text() == "index working\n"


if __name__ == "__main__":
    parser = ArgumentParser(description=__doc__)
    parser.add_argument("--package", type=Path, required=True)
    args = parser.parse_args()
    with TemporaryDirectory(prefix="antimatter-workspace-git-changes-") as folder:
        check(args.package.resolve(strict=True), Path(folder))
    print("Native Chat Git status and diffs passed staged/unstaged, literal paths, private metadata, and workspace authority checks.")
