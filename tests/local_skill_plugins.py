#!/usr/bin/env python3
"""Exercise the native local Plugins bridge without live profiles or plugin processes."""

import argparse
from hashlib import sha256
import json
from pathlib import Path
from tempfile import TemporaryDirectory

from desktop_window_actions import reject
from elf_package import bridge, packaged_server, private_env
from local_skills import skill_id
from movie_media import private_dir, put_private
from movie_workbench import OWNER


def write_json(path, value):
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(value, ensure_ascii=False) + "\n", encoding="utf-8")


def verify(bundle, root):
    profile = private_dir(root / "profile")
    exchange = private_dir(root / "exchange")
    put_private(exchange / "window-authority", OWNER.encode())
    env = private_env(root / "runtime") | {
        "ANTIMATTER_STATE_DIR": str(profile),
        "ANTIMATTER_FOLDER_EXCHANGE": str(exchange),
    }
    plugin = root / "chosen plugin 🧪"
    manifest = plugin / ".codex-plugin/plugin.json"
    declarations = {
        "name": "Release Notes", "description": "Local release template", "version": "1.0",
        "skills": ["./templates/", "templates"],
    }
    write_json(manifest, declarations)
    write_json(plugin / "plugin.json", {"name": "Fallback must only apply when preferred is absent"})
    skill = plugin / "templates" / "release-note"
    guide = skill / "references/format.md"
    guide.parent.mkdir(parents=True)
    (skill / "SKILL.md").write_text("---\nname: release-note\n---\n# Release Note\n", encoding="utf-8")
    guide.write_text("Write the version first. 🧪", encoding="utf-8")
    outside = root / "outside.md"
    outside.write_text("Outside the selected plugin", encoding="utf-8")
    (guide.parent / "outside.md").symlink_to(outside)
    identifier = "plugin-" + sha256(str(plugin).encode()).hexdigest()[:24]
    selected_skill = skill_id(identifier, skill)
    registry_file = profile / "extensions.json"

    def application():
        return packaged_server(bundle, root, env, use_fixture_exchange=True)

    def catalog(port):
        return bridge(port, "extensions:catalog", None)

    def pick(port, folder, status=200, *, identity=None):
        receipt = bridge(port, "extensions:importPlugin", OWNER)
        assert bridge(port, "extensions:pollPlugin", OWNER, receipt) == {"done": False, "root": None}
        reject(port, "extensions:pollPlugin", 403, "0" * 48, receipt)
        details = folder.stat() if folder else None
        put_private(exchange / "folder-reply", json.dumps({
            "id": receipt, "kind": "verified-directory", "path": str(folder) if folder else None,
            "identity": identity or (f"{details.st_dev}:{details.st_ino}" if details else ""),
        }).encode())
        outcome = bridge(port, "extensions:pollPlugin", OWNER, receipt, status=status)
        reject(port, "extensions:pollPlugin", 422, OWNER, receipt)
        return outcome["root"] if outcome else None

    with application() as port:
        assert catalog(port)["plugins"] == []
        reject(port, "extensions:importPlugin", 403)
        reject(port, "extensions:importPlugin", 400, OWNER, str(plugin))
        reject(port, "extensions:setPluginEnabled", 403, "0" * 48, identifier, True, "0" * 64)
        assert pick(port, None) is None and not registry_file.exists()
        assert pick(port, plugin, 422, identity="1:2") is None and not registry_file.exists()
        imported = pick(port, plugin)
        digest_input = ".codex-plugin/plugin.json\n" + manifest.read_text() + "\n.mcp.json\n<absent>"
        reviewed = sha256(digest_input.encode()).hexdigest()
        assert imported["id"] == identifier and not imported["enabled"]
        assert imported["name"] == "Release Notes" and imported["fingerprint"] == reviewed
        assert imported["servers"] == [] and registry_file.stat().st_mode & 0o777 == 0o600
        assert pick(port, plugin)["id"] == identifier
        initial = catalog(port)
        assert len(initial["plugins"]) == 1 and initial["plugins"][0]["skills"] == 1 and initial["errors"] == []
        row, = initial["skills"]
        assert row["id"] == selected_skill and row["pluginId"] == identifier and row["source"] == "plugin"
        assert not row["enabled"] and row["error"] is None
        reject(port, "extensions:readSkill", 422, None, selected_skill)
        reject(port, "extensions:setPluginEnabled", 422, OWNER, identifier, True, "0" * 64)
        assert bridge(port, "extensions:setPluginEnabled", OWNER, identifier, True, reviewed)["enabled"]
        read = bridge(port, "extensions:readSkill", None, selected_skill, "references/format.md")
        assert read["content"] == "Write the version first. 🧪"
        assert read["resources"] == ["SKILL.md", "references/format.md"]
        reject(port, "extensions:readSkill", 422, None, selected_skill, "references/outside.md")
        reject(port, "extensions:readSkill", 422, None, selected_skill, "../plugin.json")

    with application() as port:
        assert catalog(port)["plugins"][0]["enabled"]
        write_json(manifest, declarations | {"version": "1.1"})
        reject(port, "extensions:readSkill", 422, None, selected_skill)
        reject(port, "extensions:setPluginEnabled", 422, OWNER, identifier, True, reviewed)
        write_json(manifest, declarations)
        restored = catalog(port)["plugins"][0]
        assert not restored["enabled"] and restored["fingerprint"] == reviewed
        assert not json.loads(registry_file.read_text())["plugins"][0]["enabled"]
        bridge(port, "extensions:setPluginEnabled", OWNER, identifier, True, reviewed)
        assert not bridge(port, "extensions:setPluginEnabled", OWNER, identifier, False)["enabled"]
        reject(port, "extensions:readSkill", 422, None, selected_skill)

        fixture = root / "rejected plugin"
        for extra in ({"skills": ".."}, {"skills": "linked"}, {"skills": None},
                      {"mcpServers": ".mcp.json"}, {"hooks": None}, {"commands": []}):
            write_json(fixture / "plugin.json", {"name": "Unsupported fixture"} | extra)
            if not (fixture / "linked").exists():
                (fixture / "linked").symlink_to(skill, target_is_directory=True)
            assert pick(port, fixture, 422) is None
        write_json(fixture / "plugin.json", {"name": "Unsupported fixture"})
        (fixture / ".mcp.json").write_text('{"mcpServers":{"fixture":{"type":"http","url":"https://invalid.example","command":"unused"}}}')
        assert pick(port, fixture, 422) is None
        assert len(catalog(port)["plugins"]) == 1

        bridge(port, "extensions:setPluginEnabled", OWNER, identifier, True, reviewed)
        old = root / "previous plugin"
        plugin.rename(old)
        write_json(manifest, declarations | {"skills": []})
        replaced = catalog(port)["plugins"][0]
        assert not replaced["enabled"] and "folder changed" in replaced["error"]
        reject(port, "extensions:setPluginEnabled", 422, OWNER, identifier, True, reviewed)
        reimported = pick(port, plugin)
        assert reimported["id"] == identifier and not reimported["enabled"]

        legacy = root / "existing v55 registration"
        write_json(legacy / "plugin.json", {"name": "Legacy Notes"})
        rows = json.loads(registry_file.read_text())
        legacy_id = "plugin-" + sha256(str(legacy).encode()).hexdigest()[:24]
        rows["plugins"].append({
            "id": legacy_id, "root": str(legacy), "enabled": True, "approvedFingerprint": reviewed,
            "createdAt": 12345, "activationError": None,
        })
        put_private(registry_file, json.dumps(rows).encode())
        old_entry = next(row for row in catalog(port)["plugins"] if row["id"] == legacy_id)
        assert not old_entry["enabled"] and "verified" in old_entry["error"]
        assert not pick(port, legacy)["enabled"]
        assert next(row for row in json.loads(registry_file.read_text())["plugins"] if row["id"] == legacy_id)["createdAt"] == 12345

        snapshot = registry_file.read_bytes()
        registry_file.chmod(0o644)
        bad_catalog = catalog(port)
        assert bad_catalog["plugins"] == [] and bad_catalog["errors"]
        assert pick(port, legacy, 422) is None
        assert registry_file.read_bytes() == snapshot


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--package", required=True, type=Path)
    args = parser.parse_args()
    with TemporaryDirectory(prefix="antimatter-local-skill-plugins-") as temporary:
        verify(args.package.resolve(strict=True), Path(temporary))
    print("Local Plugins passed native chooser authority, approval, persistence, revocation, rooted resources, and inert declarations.")
