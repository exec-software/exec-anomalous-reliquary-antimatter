"""Plan a v55 local issue file without starting jobs, tools, or tracker requests."""

from argparse import ArgumentParser
import json
from pathlib import Path
from tempfile import TemporaryDirectory

from elf_package import packaged_server, private_env
from orchestrator_workflow import select
from smoke import bridge
from workspace_bridge import create_threads, pick


PREVIEW_PROMPT = (
    'Task for {{ issue.identifier }}\n'
    '{% for blocker in issue.blockedBy %}'
    '{% if blocker.state == "Done" %}{{ blocker.identifier | downcase }}{% else %}waiting{% endif %}'
    '{% endfor %}\n'
    '{{ "a|b" }} {{ issue.labels | join: " | " }} {{ attempt | default: "first" }}\n'
    '{% if issue.priority > -0.5 %}{{ 1.25 }}{% endif %}\n'
    'PRIVATE-PROMPT-BODY'
)


def workflow(endpoint, prompt=PREVIEW_PROMPT, kind="file"):
    return (
        f'---\ntracker:\n  kind: {kind}\n  endpoint: {json.dumps(str(endpoint))}\n'
        '  active_states: [Todo, In Progress, Done]\n'
        '  terminal_states: [Resolved, Done]\n'
        'hooks:\n  before_run: PRIVATE-HOOK-BODY\n'
        f'---\n{prompt}\n'
    )


def issue(identifier, *, state="Todo", **extra):
    return {"id": f"fixture-{identifier}", "identifier": identifier, "title": f"Task {identifier}",
            "state": state, "description": "PRIVATE-ISSUE-DESCRIPTION", **extra}


def verify(bundle, root):
    project, other = root / "project", root / "other"
    project.mkdir()
    other.mkdir()
    fixture = project / "state/issues.json"
    fixture.parent.mkdir()
    definition = project / "WORKFLOW.md"
    definition.write_text(workflow("./state/issues.json"), encoding="utf-8")
    rows = [
        issue("AM-5", priority="1"),
        issue("AM-4", priority=2, createdAt="2026-03-02T00:00:00Z"),
        issue("AM-3", priority=2, created_at="2026-02-01T00:00:00Z",
              blocked_by=[{"identifier": "AM-0", "state": "resolved"}]),
        issue("AM-2", state=" in PROGRESS ", priority=1, blockedBy=[{"state": "Todo"}]),
        issue("AM-1", priority=2, createdAt="2026-02-01T00:00:00Z"),
        issue("HOLD-2", priority=2, blockedBy=[{"identifier": "unresolved", "state": "Todo"}]),
        issue("HOLD-1", priority=1, blocked_by=[{"identifier": "uninspected"}]),
        issue("DONE-1", state="done"),
        issue("CLOSED-1", state="Closed"),
        {"id": "invalid"},
    ]
    fixture.write_text(json.dumps({"issues": rows}), encoding="utf-8")
    outside = other / "issues.json"
    outside.write_text(json.dumps([issue("OUTSIDE-SECRET")]), encoding="utf-8")
    other.joinpath("WORKFLOW.md").write_text(workflow("issues.json"), encoding="utf-8")
    environment = private_env(root / "session") | {"ANTIMATTER_STATE_DIR": str(root / "profile")}
    with packaged_server(bundle, root, environment) as port:
        plan = lambda: bridge(port, "orchestrator:plan")
        bridge(port, "orchestrator:plan", status=422)
        create_threads(port, "fixture", "other")
        assert pick(port, str(project), "fixture") == str(project)
        assert pick(port, str(other), "other") == str(other)
        bridge(port, "orchestrator:plan", str(outside), status=400)
        bridge(port, "orchestrator:plan", status=403, headers={"Origin": "https://example.invalid"})

        clean = plan()
        assert clean["path"] == str(definition) and clean["endpoint"] == "state/issues.json"
        assert clean["promptChars"] == len(PREVIEW_PROMPT)
        assert [row["identifier"] for row in clean["candidates"]] == ["AM-2", "AM-1", "AM-3", "AM-4", "AM-5"], clean
        assert [row["identifier"] for row in clean["blocked"]] == ["HOLD-1", "HOLD-2"], clean
        assert (clean["candidateCount"], clean["blockedCount"], clean["invalidCount"]) == (5, 2, 1)
        assert "PRIVATE-" not in json.dumps(clean) and "OUTSIDE-SECRET" not in json.dumps(clean)
        assert bridge(port, "orchestrator:snapshot")["running"] == []
        bridge(port, "orchestrator:start", status=403)
        bridge(port, "orchestrator:tick", status=403)

        fixture.write_text(json.dumps(rows), encoding="utf-8")
        definition.write_text(workflow(fixture), encoding="utf-8")
        assert plan() == clean
        for blocked_prompt in (
            "{{ issue.missing }}", "{{ issue.title | imaginary }}", "{% for item in issue.labels %}{{ item }}",
            "{% if attempt %}a{% else %}b{% else %}c{% endif %}", "{{ 1x25 }}", "ending }}",
        ):
            definition.write_text(workflow("state/issues.json", blocked_prompt), encoding="utf-8")
            bridge(port, "orchestrator:plan", status=422)
        definition.write_text(workflow("state/issues.json", ""), encoding="utf-8")
        assert plan()["promptChars"] == 0

        for endpoint in (outside, "../other/issues.json", "linked.json"):
            definition.write_text(workflow(endpoint), encoding="utf-8")
            if endpoint == "linked.json":
                project.joinpath(endpoint).symlink_to(outside)
            bridge(port, "orchestrator:plan", status=422)
        definition.write_text(workflow("https://fixture.invalid/v1", kind="linear"), encoding="utf-8")
        bridge(port, "orchestrator:plan", status=422)
        select(port, "other")
        assert [row["identifier"] for row in plan()["candidates"]] == ["OUTSIDE-SECRET"]


if __name__ == "__main__":
    parser = ArgumentParser(description=__doc__)
    parser.add_argument("--package", type=Path, required=True)
    args = parser.parse_args()
    with TemporaryDirectory(prefix="antimatter-local-issue-plan-") as temporary:
        verify(args.package.resolve(strict=True), Path(temporary))
    print("Local Orchestrator planning verified v55 issue shapes, ordered eligibility, prompt validation, and rooted reads.")
