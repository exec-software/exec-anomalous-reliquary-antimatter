#!/usr/bin/env python3
"""Read private synthetic GitHub metadata and diff pages from a confirmed Chat workspace."""

from argparse import ArgumentParser
import json
from pathlib import Path
from tempfile import TemporaryDirectory

from agent_tasks import application
from chat_partial_recovery import prepare
from desktop_window_actions import until
from elf_package import bridge
from image_preview import choose
from local_chat import MODEL, add_source
from memory_tools import Turn, call, names, provider, tool_results
from movie_media import private_dir
from movie_workbench import OWNER
from pull_requests import DETAIL_FIELDS, FIXTURE, REPO, TOKEN, fixture_data, shell_utilities
from workspace_bridge import create_threads


TOOL = "read_pull_request"


def verify(package, root):
    profile = private_dir(root / "profile")
    workspace = private_dir(root / "workspace")
    private_bin = private_dir(root / "tools")
    shell_utilities(private_bin)
    for name in ("git", "gh"):
        executable = private_bin / name
        executable.write_text("#!/usr/bin/python3\n" + FIXTURE)
        executable.chmod(0o700)
    data = fixture_data()
    data["patch"] = "\n".join(["diff --git a/test.txt b/test.txt", "+" + "🧪" * 3_000]
                              + [f"+line {index}" for index in range(3, 251)]) + "\n"
    fixture = root / "fixture.json"
    audit_file = root / "audit.jsonl"
    env = {"PATH": str(private_bin), "PR_FIXTURE": str(fixture), "PR_AUDIT": str(audit_file),
           "GH_REPO": "different/repository", "GIT_DIR": "/unrelated", "GH_TOKEN": TOKEN}

    def configure(**change):
        fixture.write_text(json.dumps(data | change))

    def audit():
        return [json.loads(line) for line in audit_file.read_text().splitlines()] if audit_file.exists() else []

    configure()
    scripts = {
        "pages": [[call("first", TOOL, number=74)], [call("next", TOOL, number=74, offset=200)]],
        "bad-arguments": [[call("repository", TOOL, number=74, repo="another/repo"),
                           call("offset", TOOL, number=74, offset=-1),
                           call("option", TOOL, number="--web"),
                           call("null", TOOL, number=74, offset=None)]],
        "unauthorized": [[call("unbound", TOOL, number=74)]],
        "foreign-origin": [[call("foreign", TOOL, number=74)]],
        "auth-error": [[call("auth", TOOL, number=74)]],
        "cancel-read": [[call("cancelled", TOOL, number=74)]],
    }

    server = root / "server"
    with provider(scripts) as (url, seen), application(package, server, profile, extra_env=env) as (port, _):
        model = add_source(port, url, MODEL)
        create_threads(port, "repository", "unbound")
        choose(port, server / "exchange", "repository", workspace)
        page = "pull-request-test"
        assert bridge(port, "chat:renderer-ready", OWNER, page)

        def scoped_bridge(target, channel, *args):
            if channel == "chat:stream":
                [request] = args
                payload = prepare(target, model, request["messages"][-1]["content"], request["requestId"], request["threadId"])
                return bridge(target, channel, payload | {"useTools": True, "accessMode": "read"}, OWNER, page)
            return bridge(target, channel, *args)

        def turn(prompt, thread="repository"):
            return Turn(port, model, prompt, thread=thread, mode="read", invoke_bridge=scoped_bridge)

        def run(prompt, thread="repository"):
            turn(prompt, thread).finish()
            return {item["tool_call_id"]: item["content"] for item in tool_results(seen[prompt][-1])}

        pages = run("pages")
        assert TOOL in names(seen["pages"][0])
        first, following = map(json.loads, (pages["first"], pages["next"]))
        assert first["repository"] == "Execute-Org/antimatter.fixture" and first["url"] == f"https://{REPO}/pull/74"
        assert first["title"] == data["detail"]["title"] and first["changedFiles"] == 1050
        assert first["descriptionTruncated"] and len(first["body"].encode("utf-16-le")) <= 8000
        assert first["nextOffset"] == 200 and first["totalLines"] == following["totalLines"] == 251
        assert first["patch"].startswith("1: diff --git") and " [long line truncated]" in first["patch"]
        assert first["patch"].splitlines()[-1] == "200: +line 200"
        assert following["patch"].splitlines()[0] == "201: +line 201" and following["nextOffset"] is None
        assert "title" not in following and "body" not in following
        commands = [entry["args"] for entry in audit() if entry["tool"] == "gh"]
        diff = ["pr", "diff", "74", "--repo", REPO, "--color", "never"]
        assert commands == [diff, ["pr", "view", "74", "--repo", REPO, "--json", DETAIL_FIELDS], diff]
        assert all(entry["cwd"] == str(workspace) for entry in audit())
        assert TOKEN not in json.dumps(seen["pages"])

        previous = len(audit())
        assert all("positive pull request" in error for error in run("bad-arguments").values())
        assert "confirmed repository" in run("unauthorized", "unbound")["unbound"]
        assert TOOL not in names(seen["unauthorized"][0]) and len(audit()) == previous

        configure(origin=f"https://{TOKEN}@github.com/Execute-Org/antimatter.fixture")
        foreign = run("foreign-origin")["foreign"]
        assert "credential-free GitHub URL" in foreign and TOKEN not in foreign
        assert all(entry["tool"] == "git" for entry in audit()[previous:])

        configure(mode="authentication", diagnostic=f"HTTP 401 {TOKEN}")
        failure = run("auth-error")["auth"]
        assert "needs access" in failure and TOKEN not in failure

        prior = len(audit())
        configure(mode="delayed")
        pending = turn("cancel-read")
        until(lambda: any(row["args"] == diff for row in audit()[prior:]), "private diff command is active")
        assert pending.invoke("chat:cancel") is True
        pending.finish("cancelled")
        assert len(seen["cancel-read"]) == 1


if __name__ == "__main__":
    parser = ArgumentParser(description=__doc__)
    parser.add_argument("--package", required=True, type=Path)
    with TemporaryDirectory(prefix="am-chat-pr-") as temporary:
        verify(parser.parse_args().package.resolve(strict=True), Path(temporary))
    print("Chat pull-request reading preserved the exact origin, bounded diff pages, private errors, and cancellation.")
