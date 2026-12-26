#!/usr/bin/env python3
"""Exercise the native Skills reader against disposable local workspaces and HOME."""

import argparse
from contextlib import contextmanager
from hashlib import sha256
from pathlib import Path
import tempfile

from elf_package import packaged_server, private_env
from smoke import bridge, serve
from workspace_bridge import create_threads, pick

PROJECT_BODY = (
    '---\r\nname: release-review\r\ndescription: >-\r\n  Examples for reviewing\r\n  a release.\r\n'
    '---\r\n# Review fixture\r\n\r\n<script>window.skillExecuted = true</script>\r\n'
)
REFERENCE = "# Reference 🧪\n\nAn authored directive stays text.\n"


def create_fixture(root, env):
    home = Path(env["HOME"])
    personal = home / ".antimatter/skills/quick-note"
    personal.mkdir(parents=True)
    (personal / "SKILL.md").write_text("# Personal skill\n\nKeep a release note.", encoding="utf-8")
    second = home / ".antimatter/skills/empty-metadata"
    second.mkdir()
    (second / "SKILL.md").write_text("---\n---\n# Blank metadata", encoding="utf-8")

    work = root / "project folder 🧪"
    skill = work / ".agents/skills/release-check-source"
    references = skill / "references"
    references.mkdir(parents=True)
    (skill / "SKILL.md").write_bytes(PROJECT_BODY.encode())
    (references / "guide.md").write_text(REFERENCE, encoding="utf-8")
    (skill / "binary.dat").write_bytes(b"plain\x00hidden")
    (skill / "malformed.dat").write_bytes(b"invalid\xc0\xaf")
    (skill / "large.txt").write_text("x" * (256 * 1024 + 1), encoding="utf-8")
    (skill / ".hidden").write_text("hidden", encoding="utf-8")
    (work / "SKILL.md").write_text("Unrelated workspace file", encoding="utf-8")
    outside = root / "outside"
    outside.mkdir()
    (outside / "SKILL.md").write_text("Outside data", encoding="utf-8")
    (references / "outside.md").symlink_to(outside / "SKILL.md")
    (skill / "linked").symlink_to(outside, target_is_directory=True)
    (work / ".agents/skills/link-skill").symlink_to(outside, target_is_directory=True)

    other = root / "other"
    other_root = other / ".agents/skills"
    other_root.mkdir(parents=True)
    (other_root / "SKILL.md").write_text("---\nname: standalone\n---", encoding="utf-8")
    return work, other, personal, skill


def skill_id(source, path):
    return "skill-" + sha256(f"{source}:{path}".encode()).hexdigest()[:24]


def run(root, server):
    env = private_env(root / "isolated-runtime")
    work, other, personal, skill = create_fixture(root, env)
    project_id = skill_id("project", skill)
    personal_id = skill_id("personal", personal)

    with server(root / "profile", env) as port:
        read = lambda workspace, identifier, resource=None, thread=None, **options: bridge(
            port, "extensions:readSkill", workspace, identifier, resource, thread, **options
        )
        catalog = lambda workspace, thread=None: bridge(port, "extensions:catalog", workspace, thread)
        initial = catalog(None)
        assert initial["projectSkillsRoot"] is None and initial["plugins"] == [] and initial["errors"] == []
        assert initial["personalSkillsRoot"] == str(personal.parent)
        assert {item["name"] for item in initial["skills"]} == {"quick-note", "empty-metadata"}
        assert next(item for item in initial["skills"] if item["id"] == personal_id)["description"] == "Keep a release note."
        assert next(item for item in initial["skills"] if item["name"] == "empty-metadata")["header"] == ""
        assert read(None, personal_id)["content"] == "# Personal skill\n\nKeep a release note."
        assert catalog(str(work))["errors"]
        read(str(work), project_id, status=422)
        bridge(port, "extensions:catalog", None, 123, headers={"Origin": "https://invalid.example"}, status=403)

        create_threads(port, "one", "two", "unconfirmed")
        assert pick(port, str(work), "one") == str(work)
        assert pick(port, str(other), "two") == str(other)
        actual = catalog(str(work), "one")
        assert [item["source"] for item in actual["skills"]] == ["project", "personal", "personal"]
        assert actual["projectSkillsRoot"] == str(skill.parent) and actual["errors"] == []
        listed = actual["skills"][0]
        assert listed["id"] == project_id and listed["root"] == str(skill)
        assert listed["header"] == "name: release-review\ndescription: >-\n  Examples for reviewing\n  a release."
        assert actual == catalog(str(work), "one")
        assert catalog(str(other), "two")["skills"][0]["header"] == "name: standalone"
        assert all(item["source"] == "personal" for item in catalog(str(work), "two")["skills"])
        read(str(work), project_id, thread="two", status=422)
        read(str(work), project_id, thread="unconfirmed", status=422)

        document = read(str(work), project_id, thread="one")
        assert document["content"] == PROJECT_BODY and document["resource"] == "SKILL.md"
        assert document["resources"] == ["SKILL.md", "binary.dat", "malformed.dat", "references/guide.md"]
        assert document["resourcesTruncated"] is False
        assert read(str(work), project_id, "references/guide.md", "one")["content"] == REFERENCE
        for denied in ("binary.dat", "malformed.dat", "large.txt", ".hidden", "linked/SKILL.md",
                       "references/outside.md", "../SKILL.md", "references//guide.md",
                       "references/./guide.md", "references\\guide.md", str(skill / "SKILL.md")):
            read(str(work), project_id, denied, "one", status=422)

        depth = skill
        for _ in range(9):
            depth = depth / "nested"
        depth.mkdir(parents=True)
        (depth / "too-deep.md").write_text("Outside the resource depth", encoding="utf-8")
        read(str(work), project_id, "nested/" * 9 + "too-deep.md", "one", status=422)
        for index in range(258):
            (skill / f"bounded-{index:03d}.txt").write_text("Fixture", encoding="utf-8")
        document = read(str(work), project_id, thread="one")
        assert len(document["resources"]) == 256 and document["resourcesTruncated"] is True

        work.rename(root / "moved-project")
        work.mkdir()
        (work / ".agents").symlink_to(root / "moved-project" / ".agents", target_is_directory=True)
        assert catalog(str(work), "one")["projectSkillsRoot"] is None
        read(str(work), project_id, thread="one", status=422)
        assert read(None, personal_id)["content"].endswith("Keep a release note.")
        personal.parent.rename(root / "moved-skills")
        personal.parent.symlink_to(root / "moved-skills", target_is_directory=True)
        assert catalog(None)["skills"] == [] and catalog(None)["errors"]
        read(None, personal_id, status=422)
        bridge(port, "extensions:importPlugin", status=403)


if __name__ == "__main__":
    parser = argparse.ArgumentParser()
    parser.add_argument("--package", type=Path)
    bundle = parser.parse_args().package
    with tempfile.TemporaryDirectory(prefix="antimatter-local-skills-") as temporary:
        root = Path(temporary)
        if bundle:
            bundle = bundle.resolve()

            @contextmanager
            def server(profile, env):
                with packaged_server(bundle, root, env | {"ANTIMATTER_STATE_DIR": str(profile)}) as port:
                    yield port
        else:
            server = serve
        run(root, server)
    print("Local Skills catalog, authored text, resource bounds and workspace isolation passed.")
