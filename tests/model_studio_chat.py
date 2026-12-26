#!/usr/bin/env python3
"""Exercise 3D Studio admission, custom shaders and unavailable jobs with a local Chat provider."""

import argparse
from functools import partial
import json
from pathlib import Path
from tempfile import TemporaryDirectory

from agent_tasks import application
from elf_package import DEFAULT_PACKAGE, bridge
from local_chat import MODEL as CHAT_MODEL, add_source
from memory_tools import Turn, call, names, provider, tool_results
from model_studio_bridge import MODEL, model, studio as studio_action
from movie_media import private_dir
from movie_workbench import OWNER
from workspace_bridge import create_threads


studio = partial(studio_action, owner=OWNER)
STACK = "model_studio_stack_status"
STATUS = "model_studio_generation_status"
EDIT = "model_studio_edit"
GENERATE = "model_studio_generate"
TEXTURE = "model_studio_texture"
CANCEL = "model_studio_cancel_generation"
READ = {STACK, STATUS, "model_studio_read"}
WRITE = {EDIT, GENERATE, TEXTURE, CANCEL, "model_studio_history"}


def verify(package, root):
    scenarios = {"closed": [], "unauthorized": [], "empty": [[call("stack", STACK)]],
                 "read": [[call("status", STATUS), call("denied", GENERATE, expectedDocumentId=MODEL, prompt="test")]]}
    with provider(scenarios) as (url, requests), application(package, root / "app", private_dir(root / "profile")) as (port, _):
        source = add_source(port, url, CHAT_MODEL)
        create_threads(port, "primary")

        def run(name, *, tool=None, mode="ask", owner=OWNER):
            turn = Turn(port, source, name, owner=owner, mode=mode,
                        invoke_bridge=partial(bridge, timeout=30), wait_seconds=40)
            if tool:
                approval = turn.approval(tool)
                assert approval["serverName"] == "3D Studio" and approval["tier"] == "write"
                assert turn.invoke("tools:approve", approval["approvalId"], True)
            turn.finish()
            offered = {n for n in names(requests[name][0]) if n.startswith("model_studio_")}
            return offered, turn

        offered, _ = run("closed")
        assert not offered
        assert studio(port, "select", id="", panel=True)
        offered, _ = run("empty", mode="read")
        assert offered == {STACK}, offered
        stack = json.loads(tool_results(requests["empty"][-1])[0]["content"])
        assert stack["blocked"] and not stack["ready"] and len(stack["components"]) == 6
        assert stack["downloadBytes"] == sum(item["downloadBytes"] for item in stack["toInstall"]) == 17_580_000_000
        assert len(stack["licences"]) == 3 and "root" not in stack and str(root) not in json.dumps(stack)
        assert studio(port, "create", document=model(), revision=0)["document"]["revision"] == 0
        assert studio(port, "select")
        offered, _ = run("unauthorized", owner=None)
        assert not offered
        offered, turn = run("read", mode="read")
        assert offered == READ, offered
        assert turn.activities()[-1]["status"] == "denied", turn.activities()
        state = json.loads(tool_results(requests["read"][-1])[0]["content"])
        assert state["blocked"] and not state["jobs"]

        fragment = "void main() { gl_FragColor=vec4(0.75); }" + " " * 620 + "// end"
        shader = {"id": "paint", "name": "Paint", "kind": "custom", "doubleSided": True,
                  "transparent": False, "wireframe": False, "uniforms": {"old": True},
                  "fragmentSource": fragment, "vertexSource": None}
        edits = [{"op": "add-shader", "shader": shader},
                 {"op": "update-shader", "shaderId": "paint", "patch": {"uniforms": {"gain": 0.5}}},
                 {"op": "apply-shader", "materialId": "mat", "shaderId": "paint"}]
        scenarios["shader"] = [[call("shader", EDIT, expectedDocumentId=MODEL, revision=0, edits=edits)]]
        offered, turn = run("shader", tool=EDIT)
        assert offered == READ | WRITE, offered
        assert turn.activities()[-1]["status"] == "done", turn.activities()
        assert any(event["kind"] == "model-studio-changed" and event["content"] == MODEL for event in turn.events)
        report = json.loads(tool_results(requests["shader"][-1])[-1]["content"])
        clipped = report["document"]["shaders"][-1]
        assert clipped["fragmentSource"] == fragment[:600] and clipped["sourceTruncated"]
        current = studio(port, "read")["document"]
        assert current["revision"] == 1 and current["materials"][0]["shaderId"] == "paint"
        assert current["shaders"][-1]["uniforms"] == {"old": True, "gain": 0.5}
        assert current["shaders"][-1]["fragmentSource"] == fragment

        for name, tool, args, reason in [
            ("blocked", GENERATE, {"expectedDocumentId": MODEL, "prompt": "a stool", "seed": 7}, state["blocked"]),
            ("missing", TEXTURE, {"expectedDocumentId": MODEL, "meshId": "missing", "prompt": "oak"}, "no such mesh"),
            ("cancel", CANCEL, {"id": "missing-job"}, "No such generation job"),
        ]:
            scenarios[name] = [[call(name, tool, **args)]]
            _, turn = run(name, tool=tool)
            activity = turn.activities()[-1]
            assert activity["status"] == "failed" and reason in activity["result"], activity
            assert not any(event["kind"] == "model-studio-changed" for event in turn.events)
        assert studio(port, "read")["document"] == current
        assert studio(port, "generation") == state

        assert studio(port, "select", id="", previous=MODEL)
        scenarios["again"] = []
        offered, _ = run("again")
        assert not offered


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--package", type=Path, default=DEFAULT_PACKAGE)
    args = parser.parse_args()
    with TemporaryDirectory(prefix="studio-chat-check-") as directory:
        verify(args.package.resolve(), Path(directory))
    print("Packaged Studio Chat admission, custom shader edits and unavailable generation checks passed.")
