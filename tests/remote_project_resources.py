#!/usr/bin/env python3
"""Exercise scoped project Skills, Memory Library, and Code Review through the packaged Remote host."""

from argparse import ArgumentParser
import json
import os
from pathlib import Path
import subprocess
import sys
from tempfile import TemporaryDirectory
from urllib.parse import urlencode

from chat_skills import scope, write_skill
from code_review import create
from elf_package import HOST, bridge, packaged_server, private_env, unused_port
from image_preview import choose
from keyring import keyring_daemon
from local_chat import MODEL, add_source
from local_skill_plugins import write_json
from local_skills import skill_id
from memory_tools import call, names, provider, tool_results
from movie_media import private_dir, put_private
from movie_workbench import OWNER
from remote_readonly import pair
from remote_tls_host import network, wait_running
from workspace_bridge import create_threads


def verify(bundle, root):
    profile, exchange, project, other = (private_dir(root / name) for name in ("profile", "exchange", "Project", "Other"))
    put_private(exchange / "window-authority", OWNER.encode())
    put_private(exchange / "remote-pairing-window", b"f" * 48)
    env = os.environ | {"ANTIMATTER_KEYRING": "on", "ANTIMATTER_STATE_DIR": str(profile),
                        "ANTIMATTER_FOLDER_EXCHANGE": str(exchange)}
    skill_body = "Scoped skill document body"
    reference_body = "Scoped skill resource body λ"
    library_body = "Scoped library issue procedure"
    skill = write_skill(project / ".agents/skills/release-process", "# " + skill_body)
    foreign = write_skill(other / ".agents/skills/foreign-process", "# FOREIGN_SKILL_PRIVATE")
    personal = write_skill(Path(env["HOME"]) / ".antimatter/skills/personal-process", "# PERSONAL_SKILL_PRIVATE")
    plugin = root / "Approved local plugin"
    write_json(plugin / "plugin.json", {"name": "Fixture Plugin", "version": "1"})
    plugin_skill = write_skill(plugin / "skills/plugin-process", "# PLUGIN_SKILL_PRIVATE")
    references = private_dir(skill / "references")
    (references / "guide.md").write_text(reference_body)
    (references / "hidden-link.md").symlink_to(foreign / "SKILL.md")
    (skill / ".hidden.md").write_text("HIDDEN_RESOURCE_PRIVATE")
    identifier = skill_id("project", skill)
    positive = "Find the release procedure in the project skills and library"
    revoked = "Reread the project skill during its removal"
    disabled = "Read the opt-in library after disabling it"
    scripts = {
        revoked: [[call("revoked", "read_skill", id=identifier)]],
        disabled: [[call("disabled", "pensieve_library_recall", cue="fulgurite", language="matrix")]],
    }

    def remove_skill_before_read(prompt, round_number):
        if prompt == revoked and not round_number:
            skill.rename(root / "Retired skill")

    with provider(scripts, before_response=remove_skill_before_read) as (url, sent), \
            packaged_server(bundle, root, env, use_fixture_exchange=True) as port:
        create_threads(port, "project", "other")
        choose(port, exchange, "project", project)
        choose(port, exchange, "other", other)
        revision = 0
        for scope_name, thread, folder, body in (
                ("project", "project", project, library_body),
                ("project", "other", other, "FOREIGN_LIBRARY_PRIVATE"),
                ("global", "project", project, "GLOBAL_LIBRARY_PRIVATE")):
            mutation = {"kind": "save", "entryKind": "note", "scope": scope_name, "language": "matrix",
                        "title": "Fulgurite issue procedure", "content": body}
            saved = bridge(port, "pensieve-library:update", {"revision": revision, "workspace": str(folder), "mutation": mutation}, thread, OWNER)
            revision = saved["revision"]
        enabled = bridge(port, "pensieve-library:update", {"revision": revision, "mutation": {"kind": "enable", "enabled": True}}, None, OWNER)
        assert enabled["enabled"]

        receipt = bridge(port, "extensions:importPlugin", OWNER)
        stat = plugin.stat()
        put_private(exchange / "folder-reply", json.dumps({"id": receipt, "kind": "verified-directory", "path": str(plugin),
                    "identity": f"{stat.st_dev}:{stat.st_ino}"}).encode())
        imported = bridge(port, "extensions:pollPlugin", OWNER, receipt)["root"]
        assert bridge(port, "extensions:setPluginEnabled", OWNER, imported["id"], True, imported["fingerprint"])["enabled"]
        scripts[positive] = [
            [call("document", "read_skill", id=identifier),
             call("project-library", "pensieve_library_recall", cue="fulgurite", language="matrix"),
             call("foreign", "read_skill", id=skill_id("project", foreign)),
             call("personal", "read_skill", id=skill_id("personal", personal))],
            [call("reference", "read_skill", id=identifier, resource="references/guide.md"),
             call("plugin", "read_skill", id=skill_id(imported["id"], plugin_skill)),
             call("symlink", "read_skill", id=identifier, resource="references/hidden-link.md"),
             call("traversal", "read_skill", id=identifier, resource="../release-process/SKILL.md")],
            [call("schema", "pensieve_library_recall", cue="verification record"),
             call("hidden", "read_skill", id=identifier, resource=".hidden.md"),
             call("execute", "read_skill", id=identifier, command="/does-not-exist")],
        ]
        model = add_source(port, url, MODEL)
        tls = unused_port()
        bridge(port, "remote:configure", OWNER, {"address": HOST, "port": tls, "enabled": True})
        pin = wait_running(lambda: bridge(port, "remote:state", OWNER))["certificatePin"]
        headers = {"Authorization": "Bearer " + pair(port, tls, pin, exchange, ["chat"])}

        def get(route):
            return network(tls, "GET", route, pin=pin, fields=headers)

        initial = get("/v1/bootstrap")
        projects = {thread["id"]: thread["projectId"] for thread in initial["conversations"]}

        def command_for(name, prompt):
            current = get("/v1/threads/project")
            return {"protocolVersion": 1, "workspaceId": initial["workspace"]["id"], "projectId": projects["project"],
                    "commandId": name, "kind": "turn.start", "expectedThreadRevision": current["revision"],
                    "payload": {"threadId": "project", "requestId": name, "userMessageId": name + "-input",
                                "responseMessageId": name + "-answer", "content": prompt, "attachmentIds": [],
                                "model": {"providerId": model["id"], "modelId": MODEL}, "accessMode": "read"}}

        def submit(command, status=202, credentials=headers):
            return network(tls, "POST", "/v1/commands", pin=pin, body=command, fields=credentials, status=status)

        def finish(command, cursor):
            assert submit(command)["outcome"]["state"] == "applied"
            events = []
            for _ in range(16):
                batch = get("/v1/events?" + urlencode({"epoch": cursor["epoch"], "after": cursor["sequence"], "waitMs": 1500}))
                cursor = batch["cursor"]
                events.extend(row["event"] for row in batch["events"])
                terminals = [event for event in events if event["kind"] in {"turn.finished", "turn.failed"}]
                if terminals:
                    terminal, = terminals
                    assert terminal["kind"] == "turn.finished" and terminal["payload"]["finishReason"] == "finished", terminal
                    return cursor, events
            raise AssertionError(events)

        command = command_for("project-resources", positive)
        approvals = {"Authorization": "Bearer " + pair(port, tls, pin, exchange, ["approvals"])}
        submit(command, status=403, credentials=approvals)
        assert submit(command | {"projectId": projects["other"]}, status=403)["error"]["code"] == "PROJECT_MISMATCH"
        assert not sent
        cursor, events = finish(command, initial["cursor"])
        opened, *_, final = sent[positive]
        catalog, prompt = scope(opened)
        assert set(catalog) == {"release-process"} and catalog["release-process"]["id"] == identifier
        assert {"read_skill", "pensieve_library_recall"} <= names(opened)
        assert skill_body not in prompt and str(project) not in prompt
        result = {row["tool_call_id"]: row["content"] for row in tool_results(final)}
        assert skill_body in result["document"] and "references/guide.md" in result["document"]
        assert "hidden-link.md" not in result["document"] and reference_body in result["reference"]
        assert library_body in result["project-library"] and "Shipped reference" in result["schema"]
        for key in ("foreign", "personal", "plugin"):
            assert "unavailable in the confirmed project" in result[key], result[key]
        assert "Could not safely read" in result["symlink"]
        for key in ("traversal", "hidden"):
            assert "relative text resource" in result[key], result[key]
        assert "Provide a skill id" in result["execute"]
        assert "_PRIVATE" not in json.dumps(final)

        snapshot = get("/v1/threads/project")
        projected = [event["payload"]["activity"] for event in events if event["kind"] == "tool.changed"]
        assert {activity["toolName"] for activity in projected if activity["status"] == "done"} == {"read_skill", "pensieve_library_recall"}
        assert all(activity["tier"] == "read" and not activity["argumentsPreview"] for activity in projected)
        assert snapshot["messages"][-1]["content"] == "Fixture finished."
        projected_transcript = json.dumps([events, snapshot])
        for private in (skill_body, reference_body, library_body, "_PRIVATE", "references/guide.md", "fulgurite", str(project)):
            assert private not in projected_transcript

        cursor, _ = finish(command_for("revoked-skill", revoked), cursor)
        before, after = sent[revoked]
        assert "read_skill" in names(before) and "read_skill" not in names(after)
        assert "unavailable in the confirmed project" in tool_results(after)[0]["content"]
        assert skill_body not in json.dumps(after)

        bridge(port, "pensieve-library:update", {"revision": enabled["revision"], "mutation": {"kind": "enable", "enabled": False}}, None, OWNER)
        cursor, _ = finish(command_for("disabled-library", disabled), cursor)
        before, after = sent[disabled]
        assert "pensieve_library_recall" not in names(before) and library_body not in json.dumps(after)

        reviewed_source = project / "reviewed.txt"
        reviewed_source.write_text("PAIRED_CAPTURE_PRIVATE_SOURCE\n")
        (other / reviewed_source.name).write_text("FOREIGN_REVIEW_PRIVATE_SOURCE\n")
        first_review = create(port, str(project), {"kind": "file", "path": reviewed_source.name})
        unrelated = create(port, str(other), {"kind": "file", "path": reviewed_source.name})
        review_prompt = "Read and discuss a captured workspace review"
        scripts[review_prompt] = [[
            call("capture", "read_code_review", review_id=first_review["id"], view="file", path=reviewed_source.name, side="after"),
            call("foreign-review", "read_code_review", review_id=unrelated["id"], view="file", path=reviewed_source.name, side="after"),
        ], [
            call("finding", "add_review_finding", review_id=first_review["id"], revision=1, title="Check the first line",
                 body="Private paired annotation.", severity="info", anchor={"path": reviewed_source.name, "side": "after", "startLine": 1, "endLine": 1}),
        ]]
        _, events = finish(command_for("paired-review", review_prompt), cursor)
        review_opened, *_, review_final = sent[review_prompt]
        assert {"list_code_reviews", "read_code_review", "add_review_finding"} <= names(review_opened)
        results = {row["tool_call_id"]: row["content"] for row in tool_results(review_final)}
        assert "PAIRED_CAPTURE_PRIVATE_SOURCE" in results["capture"]
        assert "not found" in results["foreign-review"] and "FOREIGN_REVIEW_PRIVATE_SOURCE" not in json.dumps(review_final)
        updated = bridge(port, "code-review:read", str(project), first_review["id"])
        assert updated["revision"] == 2 and updated["decision"] == "open"
        assert bridge(port, "code-review:change-generation", str(project)) == 1
        assert bridge(port, "code-review:change-generation", str(other)) == 0
        author = updated["findings"][0]["author"]
        assert author["kind"] == "agent" and author["threadId"] == "project" and author["runId"] == "paired-review-answer", author
        actions = [event["payload"]["activity"] for event in events if event["kind"] == "tool.changed"]
        assert {item["toolName"] for item in actions if item["status"] == "done"} == {"read_code_review", "add_review_finding"}
        assert all(item["tier"] == "read" and not item["argumentsPreview"] for item in actions)
        projected = json.dumps([events, get("/v1/threads/project")])
        assert all(secret not in projected for secret in ("PAIRED_CAPTURE_PRIVATE_SOURCE", "Private paired annotation.", str(project)))
        assert reviewed_source.read_text() == "PAIRED_CAPTURE_PRIVATE_SOURCE\n"


if __name__ == "__main__":
    parser = ArgumentParser(description=__doc__)
    parser.add_argument("--package", type=Path, required=True)
    parser.add_argument("--isolated", type=Path)
    options = parser.parse_args()
    bundle = options.package.resolve(strict=True)
    if options.isolated:
        with keyring_daemon():
            verify(bundle, options.isolated)
    else:
        with TemporaryDirectory(prefix="antimatter-remote-project-resources-") as directory:
            root = Path(directory)
            subprocess.run(["dbus-run-session", "--", sys.executable, str(Path(__file__).resolve()),
                            "--package", bundle, "--isolated", root], check=True, timeout=100, env=private_env(root / "env"))
        print("Paired Chat verified confirmed project Skills, Memory Library, and scoped Code Review over pinned TLS.")
