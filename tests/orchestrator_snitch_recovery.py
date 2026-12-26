"""Verify explicit Snitch restart and clean Stop through the packaged native bridge."""

from argparse import ArgumentParser
from contextlib import contextmanager
from fcntl import flock, LOCK_EX, LOCK_NB, LOCK_UN
from os import close, open as open_file, O_CLOEXEC, O_NOFOLLOW, O_RDWR
from pathlib import Path
from tempfile import TemporaryDirectory

from elf_package import bridge, packaged_server, private_env
from image_preview import choose
from movie_media import private_dir, put_private
from orchestrator_execution import MODEL, OWNER, SOURCE, provider, wait
from orchestrator_snitch_preview import put_item
from workspace_bridge import create_threads


def saved_claim(item):
    return {
        prefix: value.strip()
        for line in item.read_text(encoding="utf-8").splitlines()
        if line.startswith("pipeline_next_workflow_")
        for prefix, value in [line.split(":", 1)]
    }


def owner_lock(profile, claim):
    owner = claim["pipeline_next_workflow_owner"]
    path = profile / "snitch-workflow-owners" / (owner + ".lock")
    assert path.stat().st_mode & 0o777 == 0o600
    return path


@contextmanager
def locked(path):
    fd = open_file(path, O_RDWR | O_NOFOLLOW | O_CLOEXEC)
    try:
        try:
            flock(fd, LOCK_EX | LOCK_NB)
        except BlockingIOError:
            yield False
        else:
            try:
                yield True
            finally:
                flock(fd, LOCK_UN)
    finally:
        close(fd)


def verify(bundle, root):
    project = private_dir(root / "project")
    profile = private_dir(root / "profile")
    exchange = private_dir(root / "exchange")
    records = private_dir(private_dir(profile / "snitch-local") / "issues")
    put_private(exchange / "window-authority", OWNER.encode())
    record = put_item(records, "queue.md", "BUG-RECOVER", "Recover this fixture", "queued", 7,
                      body="Synthetic report retained across restart.\n", pipeline_attempt=1, pipeline_failures=1)
    legacy = put_item(records, "legacy.md", "BUG-LEGACY", "Leave this older receipt", "fixing", 7,
                      severity="critical", pipeline_next_workflow_claim="a" * 48,
                      pipeline_next_workflow_owner="b" * 48)
    record.chmod(0o600)
    legacy.chmod(0o600)
    original_legacy = legacy.read_bytes()
    (project / "WORKFLOW.md").write_text(
        '---\ntracker: {kind: snitch, active_states: [Fixing, QA], terminal_states: [Verified, Failed]}\n'
        'workspace: {root: issues}\npolling: {interval_ms: 1000}\nagent: {max_concurrent_agents: 1}\n'
        f'codex: {{provider_id: {SOURCE}, model: {MODEL}}}\n---\n'
        'HOLD {{ issue.identifier }} {{ issue.state }} {{ issue.description }}\n', encoding="utf-8",
    )
    env = private_env(root / "session") | {
        "ANTIMATTER_STATE_DIR": str(profile), "ANTIMATTER_FOLDER_EXCHANGE": str(exchange),
    }
    with provider() as (endpoint, seen, held):
        with packaged_server(bundle, root, env, use_fixture_exchange=True, abrupt_shutdown=True) as first:
            bridge(first, "providers:add", {"id": SOURCE, "name": "Recovery fixture", "kind": "openai-compatible",
                   "protocol": "openai-chat", "baseUrl": endpoint, "apiKey": "",
                   "models": [{"id": MODEL, "name": MODEL}]})
            create_threads(first, "snitch-recovery")
            choose(first, exchange, "snitch-recovery", project)
            assert bridge(first, "orchestrator:start", OWNER)["active"]
            assert held.wait(12) and len(seen) == 1
            prior = saved_claim(record)
            assert len(prior) == 3 and prior["pipeline_next_workflow_lease"].endswith(":fixing:7")
            prior_lock = owner_lock(profile, prior)
            with locked(prior_lock) as available:
                assert not available, "Running scheduler must hold its versioned owner lock."
            assert seen[0][0].startswith("HOLD BUG-RECOVER Fixing ")
            prior_source = record.read_bytes()

        assert record.read_bytes() == prior_source, "A crash must leave the durable claim for explicit recovery."

        with packaged_server(bundle, root, env, use_fixture_exchange=True) as restarted:
            assert not bridge(restarted, "orchestrator:snapshot")["active"]
            bridge(restarted, "orchestrator:start", status=403)
            assert record.read_bytes() == prior_source and len(seen) == 1
            # The app profile itself is single-instance. Use a genuine competing
            # flock on the crashed process's exact inode to exercise live-owner
            # refusal without bypassing the profile's separate startup lock.
            with locked(prior_lock) as available:
                assert available, "Process death must release the exact owner lock."
                assert bridge(restarted, "orchestrator:start", OWNER)["active"]
                assert not bridge(restarted, "orchestrator:tick", OWNER)["running"]
                assert record.read_bytes() == prior_source and legacy.read_bytes() == original_legacy
                assert not (project / "issues" / "BUG-LEGACY").exists()
                assert not bridge(restarted, "orchestrator:stop", OWNER)["active"]
                assert record.read_bytes() == prior_source and len(seen) == 1
            second = put_item(records, "second.md", "BUG-SECOND", "Claim this second fixture", "queued", 2, severity="low")
            second.chmod(0o600)
            assert bridge(restarted, "orchestrator:start", OWNER)["active"]
            wait(lambda: len(seen) == 2, "Explicit Start did not dispatch the recovered Snitch stage.")
            current = saved_claim(record)
            assert len(current) == 3 and current != prior
            assert current["pipeline_next_workflow_owner"] != prior["pipeline_next_workflow_owner"]
            current_lock = owner_lock(profile, current)
            assert seen[1][0].startswith("HOLD BUG-RECOVER Fixing ")
            with locked(current_lock) as available:
                assert not available
            stopped = bridge(restarted, "orchestrator:stop", OWNER)
            assert not stopped["active"] and not stopped["running"]
            assert not saved_claim(record), "Normal Stop must release the exact current claim."
            assert not saved_claim(second) and "pipeline: queued\n" in second.read_text()
            with locked(current_lock) as available:
                assert available, "Normal Stop kept the owner lock after releasing the claim."
            text = record.read_text()
            for expected in ("pipeline: fixing\n", "pipeline_generation: 7\n", "pipeline_attempt: 1\n",
                             "pipeline_failures: 1\n", "Synthetic report retained across restart.\n"):
                assert expected in text
            assert legacy.read_bytes() == original_legacy and len(seen) == 2


if __name__ == "__main__":
    parser = ArgumentParser(description=__doc__)
    parser.add_argument("--package", type=Path, required=True)
    package = parser.parse_args().package.resolve(strict=True)
    with TemporaryDirectory(prefix="antimatter-snitch-scheduler-recovery-") as disposable:
        verify(package, Path(disposable))
    print("Snitch scheduler required explicit recovery, fenced a live owner and released its lease on Stop.")
