"""Exercise read-only Chat Git tools on disposable linked worktrees."""

from argparse import ArgumentParser
import os
from pathlib import Path
from tempfile import TemporaryDirectory

from elf_package import packaged_server, private_env
from image_preview import choose
from local_chat import MODEL, add_source
from memory_tools import Turn, call, provider, tool_results
from movie_media import private_dir, put_private
from movie_workbench import OWNER
from workspace_bridge import create_threads
from workspace_git_log import commit, git


def check(package, room):
    primary = private_dir(room / "primary repository")
    unrelated = private_dir(room / "unrelated repository")
    git(primary, "init", "-q", "-b", "primary")
    git(unrelated, "init", "-q", "-b", "unrelated")
    literal = "linked[fixture].txt"
    commit(primary, literal, "shared baseline")
    commit(unrelated, "private.txt", "UNRELATED-COMMIT")
    linked = room / "linked checkout"
    git(primary, "worktree", "add", "-q", "-b", "linked-fixture", str(linked))
    commit(linked, "only-linked.txt", "linked branch change")
    commit(primary, "only-primary.txt", "PRIMARY-BRANCH-ONLY")
    common = primary / ".git"
    gitfile = linked / ".git"
    admin = Path(gitfile.read_text().removeprefix("gitdir: ").rstrip("\n"))
    assert (admin / "gitdir").read_text().rstrip("\n") == str(gitfile)
    tip = git(primary, "rev-parse", "refs/heads/linked-fixture")
    git(primary, "pack-refs", "--all")
    git(primary, "gc", "--quiet")
    (linked / literal).write_text("staged linked content\n")
    git(linked, "add", "--", literal)
    git(linked, "update-index", "--split-index")
    (linked / literal).write_text("unstaged linked content\n")
    (linked / "untracked.txt").write_text("untracked linked content\n")
    (linked / "ignored.txt").write_text("This matches the common excludes.\n")
    (common / "info/exclude").write_text("ignored.txt\n")
    (linked / ".gitattributes").write_text("*.txt filter=fixture diff=fixture\n")
    expected = git(linked, "status", "--short", "--branch").strip()
    assert expected.startswith("## linked-fixture\nMM linked[fixture].txt\n") and "ignored.txt" not in expected

    sentinel = room / "command-ran"
    helper = room / "private-helper"
    helper.write_text(f'#!/bin/sh\nprintf invoked > "{sentinel}"\ncat\n')
    helper.chmod(0o700)
    git(primary, "config", "filter.fixture.clean", str(helper))
    git(primary, "config", "filter.fixture.required", "true")
    git(primary, "config", "diff.fixture.textconv", str(helper))
    absent_config = room / "bad-include"
    absent_config.write_text("[invalid-section\n")
    with (common / "config").open("a") as file:
        file.write(f"\n[include]\n\tpath = {absent_config}\n")
    watched = (gitfile, admin / "gitdir", admin / "commondir", admin / "HEAD", admin / "index", common / "HEAD", common / "config")
    original = {path: path.read_bytes() for path in watched}

    exchange = private_dir(room / "window")
    put_private(exchange / "window-authority", OWNER.encode())
    profile = room / "profile"
    env = private_env(room / "runtime") | {
        "ANTIMATTER_FOLDER_EXCHANGE": str(exchange),
        "ANTIMATTER_STATE_DIR": str(profile),
        "GIT_DIR": str(unrelated / ".git"),
        "GIT_WORK_TREE": str(unrelated),
        "GIT_COMMON_DIR": str(unrelated / ".git"),
        "GIT_OBJECT_DIRECTORY": str(unrelated / ".git/objects"),
    }
    scenarios = {
        "linked-changes": [[call("status", "git_status"), call("unstaged", "git_diff", path=literal),
                            call("staged", "git_diff", path=literal, staged=True)]],
        "linked-history": [[call("history", "git_log"), call("path", "git_log", path=literal, limit=1)]],
        "relative-links": [[call("relative", "git_log", limit=1)]],
        "detached-head": [[call("detached", "git_status")]],
    } | {case: [[call(case, "git_diff")]] for case in (
        "separate-git-dir", "invalid-backlink", "external-common", "symlink-gitfile", "symlink-admin",
        "symlink-objects", "symlink-pack", "external-alternates",
    )}
    with provider(scenarios) as (endpoint, captured), packaged_server(package, room, env, use_fixture_exchange=True) as port:
        create_threads(port, "primary")
        choose(port, exchange, "primary", linked)
        source = add_source(port, endpoint, MODEL)

        def run(name):
            Turn(port, source, name, mode="read", owner=OWNER).finish()
            results = [row["content"] for row in tool_results(captured[name][-1])]
            assert not any("UNRELATED-COMMIT" in row or "PRIMARY-BRANCH-ONLY" in row for row in results), results
            return results

        status, unstaged, staged = run("linked-changes")
        assert status == "branch: linked-fixture\n\n" + expected, (status, expected)
        assert "-staged linked content" in unstaged and "+unstaged linked content" in unstaged, unstaged
        assert "-shared baseline" in staged and "+staged linked content" in staged, staged
        history, filtered = run("linked-history")
        assert [line.split(" — ")[1] for line in history.splitlines()] == ["linked branch change", "shared baseline"], history
        assert filtered.endswith("shared baseline") and "\n" not in filtered, filtered
        assert not sentinel.exists()
        assert original == {path: path.read_bytes() for path in watched}

        gitfile.write_text(f"gitdir: {os.path.relpath(admin, linked)}\n")
        (admin / "gitdir").write_text(os.path.relpath(gitfile, admin) + "\n")
        assert run("relative-links")[0].endswith("linked branch change")
        gitfile.write_bytes(original[gitfile])
        (admin / "gitdir").write_bytes(original[admin / "gitdir"])

        (admin / "HEAD").write_text(tip)
        assert run("detached-head")[0].startswith("branch: HEAD\n\n## HEAD (no branch)\n")
        (admin / "HEAD").write_bytes(original[admin / "HEAD"])

        gitfile.write_text(f"gitdir: {unrelated / '.git'}\n")
        assert "verified linked Git worktree" in run("separate-git-dir")[0]
        gitfile.write_bytes(original[gitfile])

        (admin / "gitdir").write_text(str(unrelated / ".git") + "\n")
        assert "verified linked Git worktree" in run("invalid-backlink")[0]
        (admin / "gitdir").write_bytes(original[admin / "gitdir"])

        (admin / "commondir").write_text(str(unrelated / ".git") + "\n")
        assert "verified linked Git worktree" in run("external-common")[0]
        (admin / "commondir").write_bytes(original[admin / "commondir"])

        moved_gitfile = gitfile.with_name("original-gitfile")
        gitfile.rename(moved_gitfile)
        gitfile.symlink_to(moved_gitfile.name)
        assert "verified linked Git worktree" in run("symlink-gitfile")[0]
        gitfile.unlink()
        moved_gitfile.rename(gitfile)

        moved_admin = admin.with_name("original-admin")
        admin.rename(moved_admin)
        admin.symlink_to(moved_admin.name, target_is_directory=True)
        assert "verified linked Git worktree" in run("symlink-admin")[0]
        admin.unlink()
        moved_admin.rename(admin)

        objects = common / "objects"
        moved_objects = objects.with_name("original-objects")
        objects.rename(moved_objects)
        objects.symlink_to(unrelated / ".git/objects", target_is_directory=True)
        assert "external object store" in run("symlink-objects")[0]
        objects.unlink()
        moved_objects.rename(objects)

        pack = objects / "pack"
        moved_pack = pack.with_name("original-pack")
        pack.rename(moved_pack)
        pack.symlink_to(unrelated / ".git/objects/pack", target_is_directory=True)
        assert "external object store" in run("symlink-pack")[0]
        pack.unlink()
        moved_pack.rename(pack)

        alternates = objects / "info/alternates"
        alternates.write_text(str(unrelated / ".git/objects") + "\n")
        assert "external object store" in run("external-alternates")[0]
        alternates.unlink()
        assert not sentinel.exists() and not list(profile.glob("chat-git-query-*"))
        assert original == {path: path.read_bytes() for path in watched}


def main():
    parser = ArgumentParser(description=__doc__)
    parser.add_argument("--package", type=lambda value: Path(value).resolve(strict=True), required=True)
    args = parser.parse_args()
    with TemporaryDirectory(prefix="antimatter-git-linked-") as folder:
        check(args.package, Path(folder))
    print("Linked Chat Git status, diff and history passed with per-worktree metadata, packed objects and rejected external paths.")


if __name__ == "__main__":
    main()
