#!/usr/bin/env python3
"""Check Code Graph admission at the packaged Chat provider boundary."""

from argparse import ArgumentParser
import json
import os
from pathlib import Path
import shutil
import subprocess
import sys
from tempfile import TemporaryDirectory

from chat_partial_recovery import prepare
from elf_package import HOST, bridge, packaged_server, private_env, unused_port
from image_preview import choose
from local_chat import MODEL, add_source
from memory_tools import Turn, call, names, provider, tool_results
from movie_media import private_dir, put_private
from movie_workbench import OWNER
from workspace_bridge import create_threads


PAGE = "code-graph-fixture"
GRAPH = {"explore_code", "code_graph_status"}
CANARY = "SYNTHETIC_SOURCE_ONLY_AFTER_QUERY"


def verify(bundle, room):
    project = private_dir(room / "confirmed project")
    blocked = private_dir(room / "blocked project")
    outside = private_dir(room / "other directory")
    (blocked / ".antimatter").symlink_to(outside, target_is_directory=True)
    source = project / "sample.ts"
    source.write_text(f'export function sample() {{ return "{CANARY}"; }}\n')
    home = project / ".antimatter/codegraph"
    exchange = private_dir(room / "window")
    put_private(exchange / "window-authority", OWNER.encode())
    profile = private_dir(room / "profile")
    env = private_env(room / "runtime") | {
        "ANTIMATTER_FOLDER_EXCHANGE": str(exchange),
        "ANTIMATTER_STATE_DIR": str(profile),
    }
    scenarios = {
        "off": [], "no-window": [], "no-page": [], "no-tools": [], "no-project": [], "ready": [],
        "unsafe": [[call("forced", "code_graph_status")]],
        "lookup": [[call("find", "explore_code", symbol="sample")]],
        "deleted": [[call("forced", "code_graph_status")]],
        "renewed": [[call("refresh", "code_graph_status")]],
        "disabled": [],
    }
    observed = {}

    def before_response(name, step):
        # The first HTTP request is observable before the provider has replied
        # or requested any tool. Check on the test thread after draining Chat.
        if step == 0:
            observed[name] = sorted(p.name for p in home.iterdir()) if home.is_dir() else None

    with provider(scenarios, before_response=before_response, first_user=True) as (url, requests), \
            packaged_server(bundle, room, env, use_fixture_exchange=True) as port:
        create_threads(port, "primary", "unconfirmed", "blocked")
        choose(port, exchange, "primary", project)
        choose(port, exchange, "blocked", blocked)
        model = add_source(port, url, MODEL)

        assert bridge(port, "chat:renderer-ready", OWNER, PAGE)

        def turn(name, *, owner=OWNER, page=True, thread="primary", tools=True):
            def invoke(address, channel, *args):
                if channel == "chat:stream" and page and owner:
                    request = prepare(address, model, name, args[0]["requestId"], thread)
                    return bridge(address, channel, request | {"useTools": tools, "accessMode": "read"}, owner, PAGE)
                return bridge(address, channel, *args)

            current = Turn(port, model, name, owner=owner, mode="read", thread=thread, tools=tools,
                           invoke_bridge=invoke, wait_seconds=20)
            current.finish()
            return names(requests[name][0])

        def catalog():
            native = next(row for row in bridge(port, "mcp:list", OWNER) if row["id"] == "antimatter")
            return {item["name"] for item in native["tools"]}

        assert bridge(port, "code-graph:settings") == {"enabled": False}
        assert GRAPH.isdisjoint(catalog())
        assert GRAPH.isdisjoint(turn("off"))
        assert observed["off"] is None and not home.exists()
        assert bridge(port, "code-graph:set-enabled", True) == {"enabled": True}
        assert GRAPH <= catalog()
        assert not home.exists(), "Reading the MCP catalog created a project index."
        assert GRAPH.isdisjoint(turn("no-tools", tools=False))
        assert GRAPH.isdisjoint(turn("no-window", owner=None))
        assert GRAPH.isdisjoint(turn("no-page", page=False))
        assert GRAPH.isdisjoint(turn("no-project", thread="unconfirmed"))
        assert all(observed[key] is None for key in ("no-tools", "no-window", "no-page", "no-project"))
        assert not home.exists()

        # Bad metadata must neither grant tools nor prevent ordinary Chat.
        offered = turn("unsafe", thread="blocked")
        assert "read_file" in offered and GRAPH.isdisjoint(offered), offered
        assert not list(outside.iterdir()) and not home.exists()
        assert GRAPH <= turn("ready")
        assert observed["ready"] == [".gitignore"], observed
        assert len(requests["ready"]) == 1 and not list(home.glob("*.json"))
        assert CANARY not in json.dumps(requests["ready"])
        assert not (project / ".antimatter/scratch").exists() and not (profile / "workspace-history").exists()

        assert GRAPH <= turn("lookup")
        assert observed["lookup"] == [".gitignore"] and CANARY not in json.dumps(requests["lookup"][0])
        result, = tool_results(requests["lookup"][-1])
        assert result["tool_call_id"] == "find" and CANARY in result["content"], result
        assert len(list(home.glob("*.json"))) == 1

        shutil.rmtree(home)
        offered = turn("deleted")
        assert "read_file" in offered and GRAPH.isdisjoint(offered)
        assert observed["deleted"] is None and not home.exists(), "An unoffered call recreated a removed index."
        assert bridge(port, "code-graph:set-enabled", False) == {"enabled": False}
        assert bridge(port, "code-graph:set-enabled", True) == {"enabled": True}
        assert GRAPH <= turn("renewed")
        assert observed["renewed"] == [".gitignore"]
        result, = tool_results(requests["renewed"][-1])
        assert "files: 1" in result["content"] and CANARY not in result["content"], result
        assert bridge(port, "code-graph:set-enabled", False) == {"enabled": False}
        assert not home.exists() and source.is_file()
        assert GRAPH.isdisjoint(turn("disabled")) and observed["disabled"] is None


def verify_paired(bundle, room):
    """Send a real paired read command over the fixture's pinned TLS host."""
    from remote_readonly import pair
    from remote_tls_host import authenticate_events, network, wait_running

    project = private_dir(room / "phone project")
    (project / "phone.ts").write_text(f'export const phone = "{CANARY}";\n')
    exchange = private_dir(room / "phone exchange")
    put_private(exchange / "window-authority", OWNER.encode())
    put_private(exchange / "remote-pairing-window", b"f" * 48)
    env = os.environ | {
        "ANTIMATTER_FOLDER_EXCHANGE": str(exchange),
        "ANTIMATTER_STATE_DIR": str(private_dir(room / "paired profile")),
        "ANTIMATTER_KEYRING": "on",
    }
    scenarios = {"paired": [[call("forced", "explore_code", symbol="phone")]]}
    with provider(scenarios) as (url, requests), packaged_server(bundle, room, env, use_fixture_exchange=True) as port:
        create_threads(port, "phone")
        choose(port, exchange, "phone", project)
        model = add_source(port, url, MODEL)
        assert bridge(port, "code-graph:set-enabled", True) == {"enabled": True}
        tls = unused_port()
        bridge(port, "remote:configure", OWNER, {"address": HOST, "port": tls, "enabled": True})
        pin = wait_running(lambda: bridge(port, "remote:state", OWNER))["certificatePin"]
        token = pair(port, tls, pin, exchange, ["chat"])
        headers = {"Authorization": "Bearer " + token}
        initial = network(tls, "GET", "/v1/bootstrap", pin=pin, fields=headers)
        thread = next(row for row in initial["conversations"] if row["id"] == "phone")
        command = {
            "protocolVersion": 1, "workspaceId": initial["workspace"]["id"], "projectId": thread["projectId"],
            "commandId": "paired-graph", "kind": "turn.start", "expectedThreadRevision": thread["revision"],
            "payload": {"threadId": "phone", "requestId": "paired-run", "userMessageId": "paired-user",
                        "responseMessageId": "paired-reply", "model": {"providerId": model["id"], "modelId": MODEL},
                        "content": "paired", "attachmentIds": [], "accessMode": "read"},
        }
        submitted = network(tls, "POST", "/v1/commands", pin=pin, fields=headers, body=command, status=202)
        assert submitted["outcome"]["state"] == "applied"
        cursor = initial["cursor"]
        for _ in range(12):
            page = authenticate_events(tls, pin, token, epoch=cursor["epoch"], after=cursor["sequence"], wait=1800)
            assert CANARY not in json.dumps(page)
            cursor = page["cursor"]
            terminal = [row["event"] for row in page["events"] if row["event"]["kind"] in ("turn.finished", "turn.failed")]
            if terminal:
                assert terminal[0]["kind"] == "turn.finished", terminal
                break
        else:
            raise AssertionError("Paired turn did not finish.")
        offered = names(requests["paired"][0])
        assert "read_file" in offered and GRAPH.isdisjoint(offered), offered
        assert CANARY not in json.dumps(requests)
        assert not (project / ".antimatter/codegraph").exists()


def main():
    parser = ArgumentParser(description=__doc__)
    parser.add_argument("--package", type=Path, required=True)
    parser.add_argument("--paired", action="store_true", help="also check a phone turn with an isolated keyring")
    parser.add_argument("--isolated", type=Path, help="internal paired-test root")
    args = parser.parse_args()
    bundle = args.package.resolve(strict=True)
    if args.isolated:
        from keyring import keyring_daemon
        with keyring_daemon():
            verify_paired(bundle, args.isolated)
        return
    with TemporaryDirectory(prefix="am-graph-chat-") as directory:
        room = Path(directory)
        verify(bundle, room)
        if args.paired:
            subprocess.run(["dbus-run-session", "--", sys.executable, str(Path(__file__).resolve()),
                            "--package", bundle, "--isolated", room], check=True, timeout=90,
                           env=private_env(room / "phone environment"))
    print("Code Graph catalog, workspace preparation, provider tool admission and cleanup passed.")


if __name__ == "__main__":
    main()
