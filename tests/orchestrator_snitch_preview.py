"""Verify the read-only Snitch tracker preview from an isolated ELF desktop bridge."""

from argparse import ArgumentParser
import json
from pathlib import Path
import subprocess
from tempfile import TemporaryDirectory

from elf_package import packaged_server, private_env
from image_preview import choose
from movie_media import private_dir, put_private
from movie_workbench import OWNER
from orchestrator_plan import PREVIEW_PROMPT
from smoke import bridge
from workspace_bridge import create_threads


def workflow(*, active="Fixing, QA", terminal="Verified, Failed", agents=1, prompt=PREVIEW_PROMPT):
    return (
        '---\ntracker:\n  kind: snitch\n  endpoint: "https://private.invalid/ignorable"\n'
        '  api_key: PRIVATE-TRACKER-KEY\n'
        f'  active_states: [{active}]\n  terminal_states: [{terminal}]\n'
        f'agent:\n  max_concurrent_agents: {agents}\nhooks:\n  before_run: PRIVATE-HOOK\n'
        f'---\n{prompt}\n'
    )


def put_item(directory, filename, identifier, title, stage, generation=0, *,
             body="PRIVATE-ITEM-DESCRIPTION\n", **fields):
    directory.mkdir(parents=True, exist_ok=True)
    data = {
        "id": identifier, "title": json.dumps(title, ensure_ascii=False), "pipeline": stage,
        "pipeline_generation": generation, "status": "open", "created": "2026-04-02T10:00:00Z",
        "pipeline_note": "PRIVATE-STAGE-NOTE", **fields,
    }
    source = "---\n" + "".join(f"{key}: {value}\n" for key, value in data.items()) + "---\n" + body
    file = directory / filename
    file.write_text(source, encoding="utf-8")
    return file


def configure(root):
    project = root / "workspace"
    project.mkdir()
    definition = project / "WORKFLOW.md"
    definition.write_text(workflow(), encoding="utf-8")
    home = root / "session/home"
    snitch = home / ".antimatter/snitch"
    snitch.mkdir(parents=True)
    (snitch / "Alpha.yaml").write_text("name: Alpha\nissues_dir: work/alpha\nrequests_dir: requests\nrepo: PRIVATE-REPO\n", encoding="utf-8")
    (snitch / "Beta.yml").write_text("name: Beta\n", encoding="utf-8")
    (snitch / "Bad.yaml").write_text("name: Bad\nissues_dir: ../outside\n", encoding="utf-8")
    (snitch / "Linked.yaml").write_text("name: Linked\nissues_dir: linked-directory\n", encoding="utf-8")
    (snitch / "Malformed.yaml").write_text("name: [\n", encoding="utf-8")
    outside = snitch.parent / "outside"
    outside.mkdir()
    outside_record = put_item(outside, "secret.md", "OUTSIDE-RECORD", "Outside fixture", "fixing")
    (snitch / "linked-directory").symlink_to(outside, target_is_directory=True)
    alpha = snitch / "work/alpha"
    put_item(alpha, "earlier.md", "BUG-1001", "Fixer \"first\" # label", "queued", 4,
             severity="high", created="2026-02-01T00:00:00Z", updated="2026-02-03T00:00:00Z",
             pipeline_next_held="true", pipeline_attempt=2, pipeline_failures=1,
             body="\nPRIVATE-ITEM-DESCRIPTION\n\nA second paragraph.\n"
                  "\n## Steps to Reproduce\n\n1. First step\n  9) Next step\n* \n\n- Third step\n* Last step\n"
                  "\n## Expected Behavior\n\nPRIVATE-EXPECTED\n"
                  "\n## Actual Behavior\n\nPRIVATE-ACTUAL\n")
    put_item(alpha, "later-duplicate.md", "BUG-1001", "DUPLICATE-WORK", "Fixing", 4, severity="high")
    put_item(alpha, "another-generation.md", "BUG-1001", "Separate generation", "fixing", 5, severity="medium")
    put_item(alpha, "same-issue-QA.md", "BUG-1001", "Separate QA stage", "qa", 4, severity="medium")
    put_item(alpha, "idle.md", "BUG-IDLE", "IDLE-ROW", "idle")
    put_item(alpha, "completed.md", "BUG-VERIFIED", "TERMINAL-ROW", "verified")
    put_item(alpha, "failed.md", "BUG-FAILED", "FAILED-ROW", "failed")
    put_item(alpha, "unsafe-id.md", "x/other", "INVALID-IDENTITY", "fixing")
    (alpha / "linked.md").symlink_to(outside_record)
    put_item(snitch / "requests", "request.md", "REQ-1001", "QA request", " QA ", 9,
             priority="critical", severity="low", status="closed")
    put_item(snitch / "Beta-issues", "same-bare-id.md", "BUG-1001", "Other project title", "fixing", 4, severity="low")
    profile = private_dir(root / "profile")
    local = private_dir(profile / "snitch-local")
    put_item(local / "issues", "private.md", "BUG-LOCAL", "Private profile QA", "qa", 3,
             severity="low", pipeline_note='""')
    put_item(local / "issues", "held.md", "BUG-10000001", "HELD-LOCAL", "queued", 1, pipeline_next_held="true")
    put_item(local / "issues", "held-qa.md", "BUG-10000002", "HELD-QA", "qa", 1,
             pipeline_next_held="true", pipeline_next_receipt="a" * 64)
    put_item(local / "requests", "idle.md", "REQ-IDLE", "PRIVATE-IDLE", "idle")
    return project, definition, snitch, local, outside_record


def saved_bytes(folder):
    return {path.relative_to(folder): path.read_bytes() for path in folder.rglob("*")
            if path.is_file() and not path.is_symlink()}


def prepare_workspace(port, exchange, project):
    bridge(port, "setup:complete")
    create_threads(port, "fixture")
    choose(port, exchange, "fixture", project)


def verify(bundle, root, projection_program=None):
    project, definition, snitch, local, outside = configure(root)
    before = saved_bytes(snitch), saved_bytes(local), outside.read_bytes()
    exchange = private_dir(root / "window")
    put_private(exchange / "window-authority", OWNER.encode())
    env = private_env(root / "session") | {"ANTIMATTER_STATE_DIR": str(root / "profile"),
                                          "ANTIMATTER_FOLDER_EXCHANGE": str(exchange)}
    if projection_program is not None:
        command = [bundle / "bin/nilinterpreter", "--no-ai", projection_program, "--",
                   root / "profile", snitch, local]
        subprocess.run([*command, "queued"], check=True, env=env, timeout=20)
        item = snitch / "work/alpha/earlier.md"
        queued = item.read_bytes()
        try:
            item.write_bytes(queued.replace(b"pipeline: queued\n", b"pipeline: fixing\n"))
            subprocess.run([*command, "fixing"], check=True, env=env, timeout=20)
        finally:
            item.write_bytes(queued)
    with packaged_server(bundle, root, env, use_fixture_exchange=True) as port:
        plan = lambda **options: bridge(port, "orchestrator:snitch-plan", OWNER, **options)
        bridge(port, "orchestrator:snitch-plan", status=403)
        bridge(port, "orchestrator:snitch-plan", "incorrect", status=403)
        bridge(port, "orchestrator:snitch-plan", str(snitch), OWNER, status=403)
        plan(status=422)
        prepare_workspace(port, exchange, project)
        assert bridge(port, "orchestrator:workflow")["ok"]
        preview = plan()
        assert preview["path"] == str(definition) and preview["endpoint"] == "Snitch projects", preview
        assert preview["promptChars"] == len(PREVIEW_PROMPT)
        rows = [(row["id"], row["title"], row["state"]) for row in preview["candidates"]]
        assert rows == [
            ("snitch:Alpha/REQ-1001#qa@9", "QA request", "QA"),
            ("snitch:Alpha/BUG-1001#fixing@4", 'Fixer "first" # label', "Fixing"),
            ("snitch:Alpha/BUG-1001#fixing@5", "Separate generation", "Fixing"),
            ("snitch:Alpha/BUG-1001#qa@4", "Separate QA stage", "QA"),
            ("snitch:Beta/BUG-1001#fixing@4", "Other project title", "Fixing"),
            ("snitch:Local Snitch/BUG-LOCAL#qa@3", "Private profile QA", "QA"),
        ], preview
        assert (preview["candidateCount"], preview["blockedCount"], preview["invalidCount"]) == (6, 0, 4)
        assert set(preview) == {"path", "endpoint", "promptChars", "candidates", "blocked",
                                "candidateCount", "blockedCount", "invalidCount"}
        assert all(set(row) == {"id", "identifier", "title", "state"} for row in preview["candidates"])
        shown = json.dumps(preview)
        assert all(marker not in shown for marker in ("PRIVATE-", "private.invalid", "OUTSIDE-RECORD", "TERMINAL-ROW", "DUPLICATE-WORK", "IDLE-ROW", "HELD-LOCAL", "HELD-QA"))
        assert plan() == preview
        definition.write_text(workflow(active="QA", terminal="Fixing, Verified"), encoding="utf-8")
        assert [row["id"] for row in plan()["candidates"]] == [
            "snitch:Alpha/REQ-1001#qa@9", "snitch:Alpha/BUG-1001#qa@4", "snitch:Local Snitch/BUG-LOCAL#qa@3",
        ]
        definition.write_text(workflow(terminal="QA, Failed"), encoding="utf-8")
        assert all(row["state"] == "Fixing" for row in plan()["candidates"])
        definition.write_text(workflow(agents=2), encoding="utf-8")
        plan(status=422)
        definition.write_text(workflow(prompt="{{ issue.unsupported }}"), encoding="utf-8")
        plan(status=422)
        definition.write_text(workflow().replace("kind: snitch", "kind: file"), encoding="utf-8")
        plan(status=422)
        assert bridge(port, "orchestrator:snapshot")["running"] == []
        bridge(port, "orchestrator:start", status=403)
        bridge(port, "orchestrator:tick", status=403)
    assert before == (saved_bytes(snitch), saved_bytes(local), outside.read_bytes())


if __name__ == "__main__":
    parser = ArgumentParser(description=__doc__)
    parser.add_argument("--package", type=Path, required=True)
    parser.add_argument("--projection-program", type=Path,
                        help="Run the compiled Matrix fixture against the same disposable Snitch records.")
    args = parser.parse_args()
    program = args.projection_program.resolve(strict=True) if args.projection_program else None
    with TemporaryDirectory(prefix="antimatter-snitch-plan-") as temp:
        verify(args.package.resolve(strict=True), Path(temp), program)
    print("Snitch preview verified pipeline eligibility, identity deduplication, rooted reads, and unchanged fixture records.")
