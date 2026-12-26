"""Drive the native Chat Git history tool with disposable repositories."""

from argparse import ArgumentParser
from pathlib import Path
import subprocess
from tempfile import TemporaryDirectory

from elf_package import packaged_server, private_env
from image_preview import choose
from local_chat import MODEL, add_source
from memory_tools import Turn, call, names, provider, tool_results
from movie_media import private_dir, put_private
from movie_workbench import OWNER
from workspace_bridge import create_threads


def git(workspace, *arguments):
    return subprocess.run(["/usr/bin/git", "--literal-pathspecs", "-c", "user.name=Fixture Author",
        "-c", "user.email=fixture@example.invalid", "-C", workspace, *arguments],
        env={"PATH": "/usr/bin:/bin", "GIT_CONFIG_GLOBAL": "/dev/null",
             "GIT_CONFIG_NOSYSTEM": "1", "LC_ALL": "C"}, capture_output=True, text=True, timeout=10, check=True).stdout


def commit(workspace, filename, headline):
    (workspace / filename).write_text(headline, encoding="utf-8")
    git(workspace, "add", "--", filename)
    git(workspace, "commit", "--no-gpg-sign", "-qm", headline)


def check(bundle, room):
    workspace = private_dir(room / "confirmed workspace")
    outside = private_dir(room / "outside")
    no_repo = private_dir(room / "narrow folder")
    git(workspace, "init", "-q")
    git(outside, "init", "-q")
    commit(workspace, "story.txt", "First confirmed commit")
    commit(workspace, "more.txt", "Second confirmed commit")
    literal = "fixture[1].txt"
    commit(workspace, literal, "Literal filename commit")
    commit(outside, "private.txt", "NOT-CONFIRMED-COMMIT")
    git(workspace, "config", "log.showSignature", "true")
    status = git(workspace, "status", "--porcelain=v1")
    head = git(workspace, "rev-parse", "HEAD")

    exchange = private_dir(room / "window")
    put_private(exchange / "window-authority", OWNER.encode())
    env = private_env(room / "runtime") | {
        "ANTIMATTER_FOLDER_EXCHANGE": str(exchange),
        "ANTIMATTER_STATE_DIR": str(room / "profile"),
        "GIT_DIR": str(outside / ".git"),
        "GIT_WORK_TREE": str(outside),
    }
    class RepositoryScenarios(dict):
        def __getitem__(self, name):
            if name == "replaced" and workspace.is_dir() and not (room / "previous").exists():
                workspace.rename(room / "previous")
                workspace.mkdir()
                git(workspace, "init", "-q")
                commit(workspace, "substitute.txt", "NOT-CONFIRMED-REPLACEMENT")
            return super().__getitem__(name)

    scenarios = RepositoryScenarios({
        "read-history": [[call("default", "git_log"), call("limited", "git_log", limit=1),
                          call("path", "git_log", path="story.txt"), call("literal", "git_log", path=literal)]],
        "bad-history": [[call("escape", "git_log", path=str(outside / "private.txt")), call("bad-limit", "git_log", limit=0)]],
        "missing-repository": [[call("missing", "git_log")]],
        "without-authority": [],
        "without-workspace": [],
        "external-object-store": [[call("alternates", "git_log")]],
        "replaced": [[call("replaced", "git_log")]],
    })
    with provider(scenarios) as (url, captured), packaged_server(bundle, room, env, use_fixture_exchange=True) as port:
        create_threads(port, "primary", "narrow", "unconfirmed")
        choose(port, exchange, "primary", workspace)
        choose(port, exchange, "narrow", no_repo)
        source = add_source(port, url, MODEL)
        history = Turn(port, source, "read-history", mode="read", owner=OWNER)
        history.finish()
        assert "git_log" in names(captured["read-history"][0])
        default, latest, file_log, literal_log = [row["content"] for row in tool_results(captured["read-history"][-1])]
        assert [line.rsplit(" — ", 1)[-1] for line in default.splitlines()] == [
            "Literal filename commit", "Second confirmed commit", "First confirmed commit"], default
        assert latest.endswith("Literal filename commit") and "\n" not in latest, latest
        assert file_log.endswith("First confirmed commit") and "\n" not in file_log, file_log
        assert literal_log.endswith("Literal filename commit") and "\n" not in literal_log, literal_log
        assert all(activity["tier"] == "read" for activity in history.activities()), history.activities()
        assert "NOT-CONFIRMED-COMMIT" not in default

        Turn(port, source, "bad-history", owner=OWNER).finish()
        path, limit = [row["content"] for row in tool_results(captured["bad-history"][-1])]
        assert "outside the confirmed workspace" in path and "positive integer" in limit
        Turn(port, source, "missing-repository", thread="narrow", owner=OWNER).finish()
        assert "its own Git directory" in tool_results(captured["missing-repository"][-1])[0]["content"]
        Turn(port, source, "without-authority").finish()
        Turn(port, source, "without-workspace", thread="unconfirmed", owner=OWNER).finish()
        for reason in ("without-authority", "without-workspace"):
            assert "git_log" not in names(captured[reason][0])

        alternates = workspace / ".git/objects/info/alternates"
        alternates.write_text(str(outside / ".git/objects") + "\n", encoding="utf-8")
        Turn(port, source, "external-object-store", owner=OWNER).finish()
        assert "external object store" in tool_results(captured["external-object-store"][-1])[0]["content"]
        alternates.unlink()
        Turn(port, source, "replaced", owner=OWNER).finish()
        result = tool_results(captured["replaced"][-1])[0]["content"]
        assert "confirmed workspace changed" in result and "NOT-CONFIRMED-REPLACEMENT" not in result
    assert git(room / "previous", "status", "--porcelain=v1") == status
    assert git(room / "previous", "rev-parse", "HEAD") == head


if __name__ == "__main__":
    parser = ArgumentParser(description=__doc__)
    parser.add_argument("--package", type=Path, required=True)
    args = parser.parse_args()
    with TemporaryDirectory(prefix="antimatter-workspace-git-") as folder:
        check(args.package.resolve(strict=True), Path(folder))
    print("Native Chat Git history verified ordering, binding, limits, literal paths, and external repository refusal.")
