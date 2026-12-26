#!/usr/bin/env python3
"""Inspect synthetic workflow front matter through the production read-only Matrix bridge."""

import argparse
import json
from pathlib import Path
import socket
import tempfile

from elf_package import packaged_server, private_env
from smoke import bridge, serve
from workspace_bridge import create_threads, pick


def select(port, thread):
    saved = bridge(port, "conversations:load")
    saved["activeThreadId"] = thread
    bridge(port, "conversations:save", saved)


def verify(root, package):
    first, second = (root / name for name in ("first", "second"))
    first.mkdir()
    second.mkdir()
    workflow = first / "WORKFLOW.md"
    unrelated = root / "WORKFLOW.md"
    unrelated.write_text("---\ntracker: {kind: file, endpoint: OUTSIDE-TRACKER}\n---\nPRIVATE-OUTSIDE-PROMPT\n")
    profile = root / "profile"
    env = private_env(root / "session") | {
        "ANTIMATTER_STATE_DIR": str(profile),
        "ANTIMATTER_WORKFLOW_PATH": str(unrelated),
        "SYNTHETIC_WORKFLOW_MODEL": "ENVIRONMENT-EXPANSION-SENTINEL",
    }
    server = packaged_server(package, root, env) if package else serve(profile, env, ready_timeout=45)
    with server as port, socket.socket() as sentinel:
        sentinel.bind(("127.0.0.1", 0))
        sentinel.listen()
        sentinel.setblocking(False)
        endpoint = f"127.0.0.1:{sentinel.getsockname()[1]}"
        read = lambda: bridge(port, "orchestrator:workflow")
        bridge(port, "orchestrator:workflow", str(unrelated), status=400)
        bridge(port, "orchestrator:workflow", {"threadId": "second", "path": str(unrelated)}, status=400)
        bridge(port, "orchestrator:workflow", status=403, headers={"Origin": "https://fixture.invalid"})
        assert "Select a saved conversation" in read()["problems"][0]
        create_threads(port, "first", "second", "unconfirmed")
        assert "Confirm a workspace" in read()["problems"][0]
        assert pick(port, str(first), "first") == str(first)
        assert pick(port, str(second), "second") == str(second)
        assert read()["path"] == str(workflow) and "Add WORKFLOW.md" in read()["problems"][0]

        workflow.write_bytes(("\ufeff---\n"
            "tracker:\n"
            "  kind: Linear\n"
            f'  endpoint: "http://FIXTURE-USER:FIXTURE-PASSWORD@{endpoint}/graphql?token=FIXTURE-QUERY#FIXTURE-FRAGMENT"\n'
            '  api_key: "FIXTURE-API-KEY"\n'
            '  project_slug: "PRIVATE-PROJECT-SLUG"\n'
            "  active_states: [Todo, 'In Progress', QA 🧪]\n"
            "  terminal_states:\n"
            "    - Closed\n"
            "    - Shipped\n"
            "polling: {interval_ms: '5000'}\n"
            "workspace: {root: '~/fixture-workspaces'}\n"
            "agent: {max_concurrent_agents: 3, max_turns: 12, max_retry_backoff_ms: 300000}\n"
            "codex:\n"
            "  provider_id: local-fixture\n"
            "  model: fixture/model-1\n"
            "  approval_policy: on-request\n"
            "  command: FIXTURE-RUNNER-COMMAND\n"
            "hooks:\n"
            "  after_create: |\n"
            "    FIXTURE-HOOK-BODY\n"
            "unknown_nested: {key: PRIVATE-UNKNOWN-VALUE}\n"
            "---\n"
            "PRIVATE-WORKFLOW-PROMPT 🧪\n"
            "---\n").replace("\n", "\r\n").encode("utf-8"))
        recorded = read()
        prompt = "PRIVATE-WORKFLOW-PROMPT 🧪\n---"
        assert recorded["ok"] and recorded["problems"] == [] and recorded["promptChars"] == len(prompt.encode("utf-16-le")) // 2, recorded
        assert recorded["path"] == str(workflow)
        assert recorded["config"] == {
            "tracker": {
                "kind": "linear", "endpoint": f"http://{endpoint}/graphql",
                "activeStates": ["Todo", "In Progress", "QA 🧪"], "terminalStates": ["Closed", "Shipped"],
            },
            "pollIntervalMs": 5000,
            "workspaceRoot": "~/fixture-workspaces",
            "agent": {"maxConcurrentAgents": 3, "maxTurns": 12},
            "runner": {"approvalPolicy": "on-request", "providerId": "local-fixture", "model": "fixture/model-1"},
        }, recorded
        wire = json.dumps(recorded)
        for forbidden in ("FIXTURE-USER", "FIXTURE-PASSWORD", "FIXTURE-QUERY", "FIXTURE-FRAGMENT", "FIXTURE-API-KEY",
                          "PRIVATE-PROJECT-SLUG", "FIXTURE-RUNNER-COMMAND", "FIXTURE-HOOK-BODY", "PRIVATE-UNKNOWN-VALUE",
                          "PRIVATE-WORKFLOW-PROMPT", "OUTSIDE-TRACKER"):
            assert forbidden not in wire, wire

        snapshot = bridge(port, "orchestrator:snapshot")
        assert snapshot == {"active": False, "running": [], "retrying": [],
                            "totals": {"inputTokens": 0, "outputTokens": 0, "totalTokens": 0, "secondsRunning": 0},
                            "rateLimits": None, "pollIntervalMs": 0, "maxConcurrentAgents": 0}
        for action in ("start", "tick", "stop"):
            bridge(port, "orchestrator:" + action, status=403)

        other = second / "WORKFLOW.md"
        other.write_text("---\ntracker: {kind: file, endpoint: issues.json}\ncodex: {model: $SYNTHETIC_WORKFLOW_MODEL}\n---\nOTHER-PRIVATE-PROMPT")
        (second / "issues.json").write_text("MARKER-THE-TRACKER-MUST-NEVER-READ")
        select(port, "second")
        alternate = read()
        assert alternate["ok"] and alternate["path"] == str(other), alternate
        assert alternate["config"]["tracker"]["endpoint"] == "issues.json"
        assert alternate["config"]["runner"]["model"] is None and "SYNTHETIC_WORKFLOW_MODEL" not in json.dumps(alternate)
        assert alternate["config"]["agent"] == {"maxConcurrentAgents": 10, "maxTurns": 20}
        assert alternate["config"]["pollIntervalMs"] == 30000
        select(port, "unconfirmed")
        assert read()["config"] is None and read()["path"] == "WORKFLOW.md"
        select(port, "first")
        assert read() == recorded

        for malformed, expected in (
            ("---\ntracker: [PRIVATE-INVALID-DATA\n---\n", "Fix the YAML front matter."),
            ("---\n- PRIVATE-LIST-CONTENT\n---\n", "YAML mapping"),
            ("---\ntracker: &unsafe {kind: snitch}\nalias: *unsafe\n---\n", "Fix the YAML front matter."),
            ("---\ntracker: {kind: file, kind: snitch}\n---\n", "Fix the YAML front matter."),
            ("---\ntracker: {kind: file}\n", "Close the WORKFLOW.md front matter"),
            ("---\n# " + "a" * 66000 + "\n---\n", "64 KiB"),
            ("#" + "a" * 262144, "256 KiB"),
        ):
            workflow.write_text(malformed)
            failure = read()
            assert not failure["ok"] and failure["config"] is None and expected in failure["problems"][0], failure
            assert "PRIVATE-" not in json.dumps(failure)
        workflow.write_bytes(b"---\n\xff\x00")
        assert "UTF-8" in read()["problems"][0]
        workflow.write_text("PRIVATE-MARKDOWN-BODY\n---\ntracker: {kind: file}")
        no_front_matter = read()
        assert not no_front_matter["ok"] and "tracker.kind" in no_front_matter["problems"][0]
        assert "PRIVATE-MARKDOWN-BODY" not in json.dumps(no_front_matter)
        workflow.write_text("---\ntracker: {kind: snitch}\nagent: {max_concurrent_agents: 4}\n---\n")
        assert "Set agent.max_concurrent_agents to 1" in read()["problems"][0]

        workflow.unlink()
        workflow.symlink_to(unrelated)
        assert read()["config"] is None and "regular WORKFLOW.md" in read()["problems"][0]
        workflow.unlink()
        workflow.mkdir()
        assert read()["config"] is None and "regular WORKFLOW.md" in read()["problems"][0]
        first.rename(root / "original-first")
        first.mkdir()
        workflow.write_text("---\ntracker: {kind: file, endpoint: STALE-REPLACEMENT}\n---\n")
        stale = read()
        assert stale["config"] is None and "Confirm the active conversation" in stale["problems"][0]
        assert "STALE-REPLACEMENT" not in json.dumps(stale)

        try:
            connection, _ = sentinel.accept()
        except BlockingIOError:
            pass
        else:
            connection.close()
            raise AssertionError("Workflow inspection contacted a configured tracker")


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--package", type=Path)
    options = parser.parse_args()
    with tempfile.TemporaryDirectory(prefix="antimatter-orchestrator-") as directory:
        verify(Path(directory), options.package.resolve() if options.package else None)
    print("Passed read-only workflow inspection, workspace scoping, redaction, and execution isolation.")


if __name__ == "__main__":
    main()
