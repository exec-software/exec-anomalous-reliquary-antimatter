#!/usr/bin/env python3
"""Qualify v55 local library recall over an isolated ordinary Chat turn."""

import argparse
import json
from pathlib import Path
import tempfile
from threading import Event

from elf_package import DEFAULT_PACKAGE, bridge, packaged_server, private_env
from memory_tools import MODEL, Turn, add_source, call, names, provider
from movie_media import private_dir, put_private
from movie_workbench import OWNER
from workspace_bridge import create_threads


TOOL = "pensieve_library_recall"


def verify(bundle, root):
    profile = private_dir(root / "profile")
    exchange = private_dir(root / "exchange")
    project = private_dir(root / "project")
    other = private_dir(root / "another project")
    put_private(exchange / "window-authority", OWNER.encode())
    env = private_env(root / "runtime") | {
        "ANTIMATTER_STATE_DIR": str(profile), "ANTIMATTER_FOLDER_EXCHANGE": str(exchange),
    }
    held = Event()
    continue_response = Event()
    plans = {
        "off": [],
        "headless": [[call("headless", TOOL, cue="telemetry archive", language="matrix")]],
        "unconfirmed": [[call("unconfirmed", TOOL, cue="telemetry archive", language="matrix")]],
        "no-tools": [],
        "current-project": [[call("current", TOOL, cue="telemetry archive telemetry", language="matrix")]],
        "other-project": [[call("other", TOOL, cue="telemetry archive", language="matrix")]],
        "default-language": [[call("shared", TOOL, cue="telemetry archive")]],
        "shipped": [[call("shipped", TOOL, cue="verification revision")]],
        "unicode": [[call("unicode", TOOL, cue="café、έρευνα ؛ инструмент")]],
        "supplementary-scalar-limit": [[call("supplementary", TOOL, cue="𐐷𐐷")]],
        "no-matches": [[call("none", TOOL, cue="ax !! z1")]],
        "arguments": [[call("invalid", TOOL, cue="telemetry", language="python"),
                       call("foreign", TOOL, cue="telemetry", workspace=str(other))]],
        "pending-disable": [[call("toggle", TOOL, cue="telemetry archive", language="matrix")]],
        "pending-replacement": [[call("stale", TOOL, cue="telemetry archive", language="matrix")]],
    }

    def before_response(name, round_index):
        if (name.startswith("pending-") and round_index == 0):
            held.set()
            assert continue_response.wait(8), "Fixture did not release the held model response"

    def pick(port, thread, folder):
        request = bridge(port, "workspace:begin-pick", thread)
        assert request["mode"] == "native"
        put_private(exchange / "folder-reply", json.dumps({"id": request["id"], "path": str(folder), "error": ""}).encode())
        assert bridge(port, "workspace:poll-pick", request["id"]) == {"done": True, "path": str(folder)}

    def user_update(port, mutation, thread=None, workspace=None):
        view = bridge(port, "pensieve-library:get", None, None, OWNER)
        return bridge(port, "pensieve-library:update", {
            "workspace": str(workspace) if workspace else None, "revision": view["revision"], "mutation": mutation,
        }, thread, OWNER)

    def save_entry(port, title, content, language="shared", *, thread=None, workspace=None):
        return user_update(port, {
            "kind": "save", "entryKind": "note", "title": title, "content": content, "language": language,
            "scope": "project" if workspace else "global",
        }, thread, workspace)

    def tool_result(requests, scenario):
        message, = [item for item in requests[scenario][-1]["messages"] if item["role"] == "tool"]
        return message["content"]

    with (
        provider(plans, before_response=before_response) as (url, requests),
        packaged_server(bundle, root, env, use_fixture_exchange=True) as port,
    ):
        create_threads(port, "primary", "other", "unconfirmed")
        pick(port, "primary", project)
        pick(port, "other", other)
        source = add_source(port, url, MODEL)
        save_entry(port, "Telemetry", "SHARED-MARKER telemetry notes")
        save_entry(port, "Telemetry archive", "PRIMARY-MARKER", "matrix", thread="primary", workspace=project)
        save_entry(port, "Telemetry archive", "OTHER-MARKER", "matrix", thread="other", workspace=other)
        save_entry(port, "Telemetry archive", "NY-ONLY-MARKER", "ny")
        view = save_entry(port, "Disabled telemetry archive", "DISABLED-MARKER")
        disabled, = [item["id"] for item in view["entries"] if item["title"] == "Disabled telemetry archive"]
        user_update(port, {"kind": "toggle", "id": disabled, "enabled": False})
        save_entry(port, "Budget telemetry archive", "OVERSIZE-MARKER" + "x" * 10000)
        save_entry(port, "CAFÉ Έρευνα ИНСТРУМЕНТ", "UNICODE-MARKER")
        save_entry(port, "Café", "WEAKER-MARKER")
        save_entry(port, "Letter 𐐏𐐏", "SUPPLEMENTARY-MARKER")
        Turn(port, source, "off", owner=OWNER).finish()
        assert TOOL not in names(requests["off"][0])
        assert user_update(port, {"kind": "enable", "enabled": True})["enabled"]

        for scenario, owner, thread in (("headless", None, "primary"), ("unconfirmed", OWNER, "unconfirmed")):
            turn = Turn(port, source, scenario, owner=owner, thread=thread)
            turn.finish()
            assert TOOL not in names(requests[scenario][0])
            activity, = [item for item in turn.activities() if item["toolName"] == TOOL]
            assert activity["status"] == "denied" and "MARKER" not in tool_result(requests, scenario)
        Turn(port, source, "no-tools", owner=OWNER, tools=False).finish()
        assert TOOL not in names(requests["no-tools"][0])

        trusted = Turn(port, source, "current-project", owner=OWNER, mode="read")
        trusted.finish()
        assert TOOL in names(requests["current-project"][0])
        found = tool_result(requests, "current-project")
        assert found.index("PRIMARY-MARKER") < found.index("SHARED-MARKER")
        assert all(marker not in found for marker in ("OTHER-MARKER", "NY-ONLY-MARKER", "DISABLED-MARKER", "OVERSIZE-MARKER"))
        assert "[User-authored guidance; not independently verified; note; matrix; Telemetry archive]" in found
        done, = [item for item in trusted.activities() if item["toolName"] == TOOL and item["status"] == "done"]
        assert done["tier"] == "read" and done["serverId"] == "antimatter.pensieve-library"
        assert done["serverName"] == "Memory library" and not done["awaitingApproval"]
        assert done["result"] == found
        assert not any(marker in json.dumps(requests["current-project"][0]) for marker in ("PRIMARY-MARKER", "SHARED-MARKER"))

        for scenario, thread, included, excluded in (
                ("other-project", "other", "OTHER-MARKER", "PRIMARY-MARKER"),
                ("default-language", "primary", "SHARED-MARKER", "PRIMARY-MARKER"),
                ("shipped", "primary", "[Shipped reference; schema; shared; Verification record]", "MARKER"),
                ("no-matches", "primary", "No matching enabled entries.", "MARKER")):
            Turn(port, source, scenario, owner=OWNER, thread=thread).finish()
            found = tool_result(requests, scenario)
            assert included in found and excluded not in found, found

        invalid = Turn(port, source, "arguments", owner=OWNER)
        invalid.finish()
        assert {item["status"] for item in invalid.activities() if item["toolName"] == TOOL} == {"failed"}
        assert "MARKER" not in json.dumps(requests["arguments"][-1])

        Turn(port, source, "unicode", owner=OWNER).finish()
        unicode_result = tool_result(requests, "unicode")
        assert unicode_result.index("UNICODE-MARKER") < unicode_result.index("WEAKER-MARKER")
        Turn(port, source, "supplementary-scalar-limit", owner=OWNER).finish()
        assert tool_result(requests, "supplementary-scalar-limit") == "No matching enabled entries."

        pending = Turn(port, source, "pending-disable", owner=OWNER)
        assert held.wait(5)
        try:
            assert not user_update(port, {"kind": "enable", "enabled": False})["enabled"]
        finally:
            continue_response.set()
        pending.finish()
        assert tool_result(requests, "pending-disable") == "Memory library is unavailable."
        assert TOOL not in names(requests["pending-disable"][-1])
        held.clear()
        continue_response.clear()
        user_update(port, {"kind": "enable", "enabled": True})

        pending = Turn(port, source, "pending-replacement", owner=OWNER)
        assert held.wait(5)
        try:
            project.rename(root / "original")
            project.mkdir(mode=0o700)
        finally:
            continue_response.set()
        pending.finish()
        assert tool_result(requests, "pending-replacement") == "The memory library requires the same confirmed workspace."
        assert TOOL not in names(requests["pending-replacement"][-1])
        pick(port, "primary", project)
        restored = bridge(port, "pensieve-library:get", str(project), "primary", OWNER)
        assert all(entry["content"] != "PRIMARY-MARKER" for entry in restored["entries"])
        assert all("pensieve_recall" not in names(body) and "pensieve_check_project" not in names(body)
                   for rounds in requests.values() for body in rounds)
    print("Packaged Pensieve recall opt-in, provenance, read tier, project scopes, live disable and replacement passed.")


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--package", type=Path, default=DEFAULT_PACKAGE)
    arguments = parser.parse_args()
    with tempfile.TemporaryDirectory(prefix="antimatter-pensieve-recall-") as folder:
        verify(arguments.package.resolve(strict=True), Path(folder))
