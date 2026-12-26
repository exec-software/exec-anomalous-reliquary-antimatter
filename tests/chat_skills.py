"""Verify admitted skill catalogs and read_skill in packaged ordinary Chat."""

from argparse import ArgumentParser
import json
from pathlib import Path
from tempfile import TemporaryDirectory

from elf_package import bridge, packaged_server, private_env
from image_preview import choose
from local_chat import MODEL, add_source
from local_skill_plugins import write_json
from local_skills import skill_id
from memory_tools import Turn, call, names, provider, tool_results
from movie_media import private_dir, put_private
from movie_workbench import OWNER
from workspace_bridge import create_threads


def write_skill(path, contents):
    path.mkdir(parents=True)
    (path / "SKILL.md").write_text(contents, encoding="utf-8")
    return path


def scope(request):
    prompt = "\n".join([message["content"] for message in request["messages"] if message["role"] == "system"])
    return {
        value["name"]: value for line in prompt.splitlines()
        if line.startswith('{"id":"skill-') and (value := json.loads(line))
    }, prompt


def verify(bundle, root):
    env = private_env(root / "runtime")
    profile = private_dir(root / "profile")
    exchange = private_dir(root / "exchange")
    put_private(exchange / "window-authority", OWNER.encode())
    env |= {"ANTIMATTER_STATE_DIR": str(profile), "ANTIMATTER_FOLDER_EXCHANGE": str(exchange)}
    project = private_dir(root / "confirmed project")
    second = private_dir(root / "other project")
    personal = write_skill(Path(env["HOME"]) / ".antimatter/skills/personal-notes", "# Personal fixture body")
    project_skill = write_skill(project / ".agents/skills/project-notes",
                                "---\nname: release-notes\ndescription: >-\n  A project\n  metadata line.\n---\nProject instructions.")
    unrelated_skill = write_skill(second / ".agents/skills/unrelated", "# Unrelated project body")
    write_skill(project / ".agents/skills/invalid-frontmatter", "---\nname: [broken\n---\nMalformed metadata")
    write_skill(project / ".agents/skills/invalid-name", "---\nname: spaces are invalid\n---\nInvalid name")
    plugin = root / "local plugin"
    manifest = plugin / "plugin.json"
    declaration = {"name": "Fixture Plugin", "version": "1"}
    write_json(manifest, declaration)
    plugin_skill = write_skill(plugin / "skills/plugin-reading", "# Plugin fixture body")
    reference = plugin_skill / "references/guide.md"
    reference.parent.mkdir()
    reference.write_text("A linked private plugin resource. 🧪", encoding="utf-8")
    (reference.parent / "outside.md").symlink_to(unrelated_skill / "SKILL.md")
    project_id = skill_id("project", project_skill)
    personal_id = skill_id("personal", personal)
    other_id = skill_id("project", unrelated_skill)
    scenarios = {"tools-off": [], "not-native": [], "untethered": [], "no-skills": []}

    def alter_between_request_and_read(name, round_number):
        if round_number:
            return
        if name == "manifest-revoked":
            write_json(manifest, declaration | {"version": "2"})
        elif name == "plugin-relocated":
            plugin.rename(root / "old local plugin")
            write_json(manifest, declaration)
            write_skill(plugin_skill, "Replacement plugin fixture is private")
        elif name == "project-relocated":
            project.rename(root / "old confirmed project")
            write_skill(project_skill, "Replacement project fixture is private")
            personal.rename(root / "retired personal skill")

    with provider(scenarios, before_response=alter_between_request_and_read) as (url, requests),             packaged_server(bundle, root, env, use_fixture_exchange=True) as port:
        create_threads(port, "primary", "other", "untethered")
        choose(port, exchange, "primary", project)
        choose(port, exchange, "other", second)
        model = add_source(port, url, MODEL)

        receipt = bridge(port, "extensions:importPlugin", OWNER)
        details = plugin.stat()
        put_private(exchange / "folder-reply", json.dumps({
            "id": receipt, "kind": "verified-directory", "path": str(plugin),
            "identity": f"{details.st_dev}:{details.st_ino}",
        }).encode())
        imported = bridge(port, "extensions:pollPlugin", OWNER, receipt)["root"]
        plugin_id = skill_id(imported["id"], plugin_skill)
        scenarios.update({
            "disabled": [[call("disabled", "read_skill", id=plugin_id)]],
            "reviewed $plugin-reading": [[call("skill", "read_skill", id=plugin_id), call("personal", "read_skill", id=personal_id)],
                                        [call("guide", "read_skill", id=plugin_id, resource="references/guide.md")]],
            "invalid": [[call("outside", "read_skill", id=other_id),
                         call("traversal", "read_skill", id=plugin_id, resource="../plugin.json"),
                         call("symbolic", "read_skill", id=plugin_id, resource="references/outside.md")],
                        [call("unexpected", "read_skill", id=plugin_id, command="fixture"),
                         call("empty-resource", "read_skill", id=plugin_id, resource="")]],
            "manifest-revoked": [[call("approval-stale", "read_skill", id=plugin_id)]],
            "plugin-relocated": [[call("replaced-plugin", "read_skill", id=plugin_id)]],
            "project-relocated": [[call("replaced-project", "read_skill", id=project_id)]],
        })

        disabled = Turn(port, model, "disabled", mode="read", owner=OWNER)
        disabled.finish()
        expected = {"release-notes", "personal-notes"}
        listed, guidance = scope(requests["disabled"][0])
        assert set(listed) == expected, guidance
        assert listed["release-notes"] == {
            "id": project_id, "name": "release-notes", "description": "A project metadata line.", "source": "project",
        }
        assert "read_skill" in names(requests["disabled"][0])
        assert "plugin is disabled" in tool_results(requests["disabled"][-1])[0]["content"]
        assert not any(path in guidance for path in (str(project), str(plugin), str(personal), plugin_id, other_id))
        assert "Project instructions." not in guidance

        fingerprint = imported["fingerprint"]
        bridge(port, "extensions:setPluginEnabled", OWNER, imported["id"], True, fingerprint)
        def ask_with_skill(port, channel, *args):
            if channel == "chat:stream":
                payload, owner = args
                messages = [row | {"content": "reviewed $plugin-reading"} if row["role"] == "user" else row for row in payload["messages"]]
                args = (payload | {"messages": messages}, owner)
            return bridge(port, channel, *args)

        reviewed = Turn(port, model, "reviewed", mode="read", owner=OWNER, invoke_bridge=ask_with_skill)
        reviewed.finish()
        turns = requests["reviewed $plugin-reading"]
        assert set(scope(turns[0])[0]) == expected | {"plugin-reading"}
        assert "Plugin fixture body" not in scope(turns[0])[1] and "A linked private plugin resource" not in scope(turns[0])[1]
        body, authored = [row["content"] for row in tool_results(turns[1])]
        assert f"Skill plugin-reading ({plugin_id}), resource SKILL.md" in body
        assert '# Plugin fixture body' in body and '"references/guide.md"' in body
        assert "A linked private plugin resource" not in body and "references/outside.md" not in body
        assert "# Personal fixture body" in authored
        assert "A linked private plugin resource. 🧪" in tool_results(turns[-1])[-1]["content"]
        activities = reviewed.activities()
        assert [activity["status"] for activity in activities] == ["running", "done"] * 3
        assert all(row["tier"] == "read" and row["serverId"] == "antimatter.skills" and not row["awaitingApproval"] for row in activities)

        Turn(port, model, "invalid", mode="read", owner=OWNER).finish()
        results = [row["content"] for row in tool_results(requests["invalid"][-1])]
        assert "plugin is disabled" in results[0] and "relative text resource" in results[1]
        assert "Could not safely read" in results[2] and "skill id" in results[3] and "relative text resource" in results[4]
        assert "Unrelated project body" not in str(results)

        Turn(port, model, "tools-off", owner=OWNER, tools=False).finish()
        Turn(port, model, "not-native").finish()
        Turn(port, model, "untethered", thread="untethered", owner=OWNER).finish()
        for name in ("tools-off", "not-native"):
            assert "read_skill" not in names(requests[name][0]) and not scope(requests[name][0])[0]
        assert set(scope(requests["untethered"][0])[0]) == {"personal-notes", "plugin-reading"}

        for name in ("manifest-revoked", "plugin-relocated", "project-relocated"):
            if name == "plugin-relocated":
                write_json(manifest, declaration)
                assert bridge(port, "extensions:setPluginEnabled", OWNER, imported["id"], True, fingerprint)["enabled"]
            changed = Turn(port, model, name, owner=OWNER)
            changed.finish()
            turns = requests[name]
            key = "release-notes" if name == "project-relocated" else "plugin-reading"
            assert key in scope(turns[0])[0] and key not in scope(turns[-1])[0]
            result, = tool_results(turns[-1])
            assert "plugin is disabled" in result["content"], result
            assert "Replacement" not in result["content"] and changed.activities()[-1]["status"] == "failed"

        assert "read_skill" not in names(requests["project-relocated"][-1])
        Turn(port, model, "no-skills", thread="untethered", owner=OWNER).finish()
        assert "read_skill" not in names(requests["no-skills"][0]) and not scope(requests["no-skills"][0])[0]


if __name__ == "__main__":
    parser = ArgumentParser(description=__doc__)
    parser.add_argument("--package", type=Path, required=True)
    args = parser.parse_args()
    with TemporaryDirectory(prefix="antimatter-chat-skills-") as directory:
        verify(args.package.resolve(strict=True), Path(directory))
    print("Packaged Chat admitted scoped skill metadata and read linked resources, blocking disabled, changed, and replaced sources.")
