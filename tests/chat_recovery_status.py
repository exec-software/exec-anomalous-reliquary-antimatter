#!/usr/bin/env python3
"""Exercise scoped native Recovery diagnostics through the ordinary Chat tool wire."""

from argparse import ArgumentParser
import json
from pathlib import Path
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


TOOL = "recovery_status"


def verify(package, root):
    profile = private_dir(root / "profile")
    current = private_dir(root / "current project")
    other = private_dir(root / "another project")
    server = root / "server"
    scenarios = {}

    with provider(scenarios) as (url, seen), application(package, server, profile) as (port, _):
        model = add_source(port, url, MODEL)
        bridge(port, "model:set", model["id"], MODEL)
        create_threads(port, "recovery-report", "outside-report")
        choose(port, server / "exchange", "recovery-report", current)
        choose(port, server / "exchange", "outside-report", other)
        page = "native-recovery-report"
        assert bridge(port, "chat:renderer-ready", OWNER, page)

        def invoke(target, channel, *args):
            if channel == "chat:stream":
                request, = args
                saved = prepare(target, model, request["messages"][-1]["content"], request["requestId"], request["threadId"])
                saved |= {"accessMode": request["accessMode"], "useTools": request["useTools"]}
                return bridge(target, channel, saved, OWNER, page)
            return bridge(target, channel, *args)

        def run(prompt, calls, thread="recovery-report", mode="ask"):
            scenarios[prompt] = [calls] if calls else []
            Turn(port, model, prompt, thread=thread, mode=mode, invoke_bridge=invoke).finish()
            return {item["tool_call_id"]: item["content"] for item in tool_results(seen[prompt][-1])}

        run("before-native-state", [])
        assert TOOL not in names(seen["before-native-state"][0])
        status_file = server / "exchange" / "recovery-status.json"
        put_private(status_file, json.dumps({
            "visible": True, "busy": False, "trigger": "navigation-failed", "workspace": str(current), "messages": 3,
        }).encode())
        report = run("inspect-native-recovery", [call("check", TOOL), call("forged", TOOL, workspace=str(other))])
        assert TOOL in names(seen["inspect-native-recovery"][0])
        assert report["check"].splitlines() == [
            "Visible: yes", "Last fallback: main page did not load", "Busy: no",
            f"Model: {MODEL} ({model['id']})", f"Workspace: {current}", "Messages: 3",
        ]
        assert "takes no arguments" in report["forged"] and str(other) not in report["forged"]

        report = run("other-workspace", [call("other", TOOL)], thread="outside-report")["other"]
        assert "none confirmed for this conversation" in report and str(current) not in report and str(other) not in report
        report = run("read-mode", [call("denied", TOOL)], mode="read")["denied"]
        assert TOOL not in names(seen["read-mode"][0]) and "current native conversation" in report and str(current) not in report


if __name__ == "__main__":
    parser = ArgumentParser(description=__doc__)
    parser.add_argument("--package", type=Path, required=True)
    args = parser.parse_args()
    with TemporaryDirectory(prefix="am-chat-recovery-status-") as directory:
        verify(args.package.resolve(strict=True), Path(directory))
    print("Native Chat read bounded Recovery state and withheld workspace data outside the confirmed conversation.")
