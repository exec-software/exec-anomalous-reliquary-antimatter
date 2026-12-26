#!/usr/bin/env python3
"""Exercise trusted Snitch receipt callbacks across independent ELF processes."""

import argparse
from contextlib import contextmanager
from dataclasses import astuple, dataclass, replace
import fcntl
import hashlib
import json
from pathlib import Path
import select
import subprocess
from tempfile import TemporaryDirectory
import zlib


PRIMARY_WORKER = "a" * 48
RESTARTED_WORKER = "b" * 48
BEFORE = "The fixture colour is blue.\n"
AFTER = "The fixture colour is green.\n"


def edit_arguments(path="approved.txt", previous="blue", replacement="green", **extra):
    return json.dumps(dict(path=path, old_string=previous, new_string=replacement, **extra))


@dataclass(frozen=True)
class Run:
    id: str
    workspace: str
    stage: str
    generation: str
    attempt: str
    worker: str
    revision: str


class Fixture:
    def __init__(self, interpreter, program, profile, workspace):
        self.command = [interpreter, "--no-ai", program, "--"]
        self.profile = profile
        self.workspace = workspace

    def invoke(self, action, *args, status=0):
        if action in ("queue", "stop") and len(args) == 2:
            args += (PRIMARY_WORKER,)
        result = subprocess.run([*self.command, action, self.profile, *args],
                                text=True, capture_output=True, timeout=10)
        assert result.returncode == status, (action, result.returncode, result.stdout, result.stderr)
        return result.stdout.strip()

    def add(self, kind="issue"):
        return json.loads(self.invoke("add", kind))

    def path(self, identifier, kind="issue"):
        return self.profile / "snitch-local" / f"{kind}s" / f"{identifier}.md"

    def source(self, identifier, kind="issue"):
        return self.path(identifier, kind).read_text()

    def begin(self, identifier, kind="issue", *, status=0, revision=None, worker=PRIMARY_WORKER):
        digest = hashlib.sha256(self.path(identifier, kind).read_bytes()).hexdigest()
        output = self.invoke("begin", kind, identifier, revision or digest, self.workspace, worker, status=status)
        return Run(*output.splitlines()) if status == 0 else output

    def settle(self, identifier, run, outcome, kind="issue", *, status=0, worker=None):
        return self.invoke("settle", kind, identifier, *astuple(run), outcome, worker or run.worker, status=status)

    def fix(self, identifier, run, kind="issue", *, arguments=None, status=0):
        target = self.workspace / "approved.txt"
        if arguments is None:
            target.write_text(BEFORE)
            arguments = edit_arguments()
        result = self.invoke("fix", kind, identifier, *astuple(run), arguments, run.worker, status=status)
        if not status:
            assert result.splitlines()[0] == "advanced", result
        return result

    @contextmanager
    def review(self, identifier, run, arguments=None):
        command = [*self.command, "review", self.profile, "issue", identifier, *astuple(run),
                   arguments or edit_arguments(), run.worker]
        with subprocess.Popen(command, text=True, stdin=subprocess.PIPE, stdout=subprocess.PIPE,
                              stderr=subprocess.PIPE) as process:
            assert select.select([process.stdout], [], [], 10)[0], "review did not become ready"
            approval = process.stdout.readline().strip()
            assert len(approval) == 48, approval
            assert process.stdout.readline().strip() == "approved.txt"
            assert process.stdout.readline().strip() == hashlib.sha256(BEFORE.encode()).hexdigest()
            assert process.stdout.readline().strip() == hashlib.sha256(AFTER.encode()).hexdigest()

            def apply(status=0, response=approval):
                output, error = process.communicate(response + "\n", timeout=10)
                assert process.returncode == status, (process.returncode, output, error)
                return output.strip()

            yield apply


def verify_reviewed_edit(fixture):
    def reserve():
        item = fixture.add()
        fixture.invoke("queue", "issue", item)
        return item, fixture.begin(item)

    target = fixture.workspace / "approved.txt"
    target.write_text(BEFORE)
    item, run = reserve()
    issued = fixture.path(item).read_bytes()
    assert "verified workspace edit" in fixture.settle(item, run, "fix-completed", status=1)
    assert "does not change" in fixture.fix(item, run, arguments=edit_arguments(replacement="blue"), status=1)
    assert "exactly" in fixture.fix(item, run, arguments=edit_arguments(replace_all=True), status=1)
    assert "invalid character" in fixture.fix(item, run, arguments=edit_arguments("approved\n.txt"), status=1)
    fixture.fix(item, run, arguments=edit_arguments("../outside"), status=1)
    fixture.fix(item, run, arguments=edit_arguments(str(target)), status=1)
    outside = fixture.workspace.parent / "outside"
    outside.write_text(BEFORE)
    (fixture.workspace / "linked.txt").symlink_to(outside)
    fixture.fix(item, run, arguments=edit_arguments("linked.txt"), status=1)
    target.write_text(BEFORE * 2)
    assert "appears 2 times" in fixture.fix(item, run, arguments=edit_arguments(), status=1)
    target.write_text(BEFORE)
    for response, message in [("1" * 48, "different approval"), ("discard", "no longer pending")]:
        with fixture.review(item, run) as apply:
            assert message in apply(1, response)
    with fixture.review(item, run) as apply:
        fixture.path(item).write_bytes(issued + b"Later issue edit.\n")
        assert "changed during the run" in apply(1)
    assert target.read_text() == BEFORE and outside.read_text() == BEFORE

    item, run = reserve()
    with fixture.review(item, run) as apply:
        substitute = target.with_suffix(".substitute")
        substitute.write_text(BEFORE)
        substitute.replace(target)
        assert "reviewed file or its path changed" in apply(1)
    assert target.read_text() == BEFORE and "pipeline: fixing" in fixture.source(item)

    item, run = reserve()
    with fixture.review(item, run) as apply:
        moved = fixture.workspace.with_name("moved-for-review")
        fixture.workspace.rename(moved)
        try:
            fixture.workspace.mkdir()
            target.write_text(BEFORE)
            fixture.invoke("admit", fixture.workspace)
            assert "no longer matches" in apply(1)
            assert target.read_text() == BEFORE and (moved / target.name).read_text() == BEFORE
        finally:
            target.unlink()
            fixture.workspace.rmdir()
            moved.rename(fixture.workspace)
            fixture.invoke("admit", fixture.workspace)

    item, run = reserve()
    issued = fixture.path(item).read_bytes()
    with fixture.review(item, run) as apply:
        with fixture.path(item).open("r+b") as held:
            fcntl.flock(held, fcntl.LOCK_EX | fcntl.LOCK_NB)
            proof = apply().splitlines()
    assert proof == ["workspace-only", "approved.txt", hashlib.sha256(BEFORE.encode()).hexdigest(),
                     hashlib.sha256(AFTER.encode()).hexdigest(),
                     "The workspace edit was saved, but the Snitch QA handoff could not be confirmed. "
                     "This Snitch item changed. Reload it before saving."]
    assert target.read_text() == AFTER and fixture.path(item).read_bytes() == issued
    assert "verified workspace edit" in fixture.settle(item, run, "fix-completed", status=1)

    fixture.invoke("history")
    item, run = reserve()
    unicode_target = fixture.workspace / 'colour "é".txt'
    before = "青\n"
    after = "綠\n"
    unicode_target.write_text(before)
    result = fixture.fix(item, run, arguments=edit_arguments(unicode_target.name, before, after)).splitlines()
    assert result[1:] == [unicode_target.name, hashlib.sha256(before.encode()).hexdigest(),
                          hashlib.sha256(after.encode()).hexdigest()]
    assert unicode_target.read_text() == after
    source = fixture.source(item)
    recorded = next(line for line in source.splitlines() if line.startswith("pipeline_next_fix: "))
    assert json.loads(recorded.split(": ", 1)[1])["path"] == unicode_target.name
    timeline, = (fixture.profile / "workspace-history").glob("*/timeline.jsonl")
    entry = json.loads(timeline.read_text())
    digest = result[2]
    assert (entry["tool"], entry["turn"], entry["path"], entry["blob"]) == ("edit_file", run.id, unicode_target.name, digest)
    assert zlib.decompress((timeline.parent / "blobs" / digest[:2] / digest[2:]).read_bytes()) == before.encode()


def verify(interpreter, program, root):
    profile = root / "profile"
    profile.mkdir(mode=0o700)
    workspace = root / "workspace"
    workspace.mkdir()
    alternate = root / "another"
    alternate.mkdir()
    fixture = Fixture(interpreter, program, profile, workspace)
    item = fixture.add()
    other = fixture.add("request")
    assert "held" not in fixture.source(item)
    fixture.invoke("queue", "issue", item)
    fixture.invoke("queue", "request", other)
    assert "confirm this folder" in fixture.begin(item, status=1)
    fixture.invoke("admit", workspace)
    fixture.invoke("admit", alternate)
    assert "changed" in fixture.begin(item, status=1, revision="a" * 64)

    # Two independent producers see the same revision. Only one can claim it.
    record = fixture.path(item)
    original = record.read_bytes().replace(b"\n---\n", b"\nprivate_extra: preserve\n---\n", 1).replace(b"\n", b"\r\n")
    record.write_bytes(original)
    revision = hashlib.sha256(original).hexdigest()
    arguments = [*fixture.command, "begin", profile, "issue", item, revision, workspace, PRIMARY_WORKER]
    with subprocess.Popen(arguments, stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True) as first:
        with subprocess.Popen(arguments, stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True) as second:
            claims = [(p, p.communicate(timeout=12)) for p in (first, second)]
    assert sorted(p.returncode for p, _ in claims) == [0, 1], claims
    run = Run(*next(output.splitlines() for p, (output, _) in claims if p.returncode == 0))
    assert (run.stage, run.generation, run.attempt) == ("fixing", "1", "0")
    assert run.id not in fixture.source(item)
    assert run.revision == hashlib.sha256(record.read_bytes()).hexdigest()
    assert run.worker == PRIMARY_WORKER
    assert "pipeline_next_receipt: " in fixture.source(item)
    active = record.read_bytes()
    fixture.begin(item, status=1)
    assert "live worker" in fixture.invoke("stop", "issue", item, PRIMARY_WORKER, status=1)
    fixture.settle(other, run, "fix-completed", "request", status=1)
    fixture.settle(item, run, "qa-passed", status=1)
    fixture.settle(item, replace(run, id="c" * 48), "fix-completed", status=1)
    fixture.settle(item, replace(run, generation="2"), "fix-completed", status=1)
    fixture.settle(item, replace(run, workspace=str(alternate)), "fix-completed", status=1)
    fixture.settle(item, replace(run, revision="c" * 64), "fix-completed", status=1)
    assert "interrupted worker" in fixture.settle(item, run, "fix-completed", status=1, worker=RESTARTED_WORKER)
    assert record.read_bytes() == active

    original_workspace = root / "moved"
    workspace.rename(original_workspace)
    workspace.mkdir()
    fixture.settle(item, run, "fix-completed", status=1)
    fixture.invoke("admit", workspace)
    fixture.settle(item, run, "fix-completed", status=1)
    workspace.rmdir()
    original_workspace.rename(workspace)
    fixture.invoke("admit", workspace)
    body = b"\r\nA later human edit.\nThe existing line breaks stay."
    record.write_bytes(active + body)
    assert "changed during the run" in fixture.settle(item, run, "fix-completed", status=1)
    assert record.read_bytes() == active + body
    fixture.invoke("stop", "issue", item, RESTARTED_WORKER)
    retired = record.read_bytes()
    assert b"pipeline: idle\r\n" in retired and b"pipeline_generation: 2\r\n" in retired
    assert b"Interrupted run stopped." in retired
    assert b"pipeline_next_receipt" not in retired and b"pipeline_next_worker" not in retired
    assert retired.split(b"\r\n---\r\n", 1)[1] == original.split(b"\r\n---\r\n", 1)[1] + body
    fixture.settle(item, run, "fix-completed", status=1)
    fixture.invoke("queue", "issue", item)
    new_run = fixture.begin(item, worker=RESTARTED_WORKER)
    assert new_run.id != run.id and new_run.generation == "3"
    fixture.fix(item, new_run)
    committed = record.read_bytes()
    assert b"pipeline: qa\r\n" in committed and b"pipeline_next_receipt" not in committed
    assert b"private_extra: preserve\r\n" in committed
    proof = next(line for line in committed.splitlines() if line.startswith(b"pipeline_next_fix: "))
    evidence = json.loads(proof.split(b": ", 1)[1])
    assert {key: evidence[key] for key in ("path", "beforeSha256", "afterSha256", "workspace")} == dict(
        path="approved.txt", beforeSha256=hashlib.sha256(BEFORE.encode()).hexdigest(),
        afterSha256=hashlib.sha256(AFTER.encode()).hexdigest(), workspace=str(workspace))
    assert evidence["workspaceIdentity"] and evidence["fileRevision"]
    assert (workspace / "approved.txt").read_text() == AFTER
    assert b"blue" not in committed and b"green" not in committed
    assert committed.split(b"\r\n---\r\n", 1)[1] == original.split(b"\r\n---\r\n", 1)[1] + body
    fixture.settle(item, run, "fix-completed", status=1)
    assert record.read_bytes() == committed

    qa = fixture.begin(item, worker=RESTARTED_WORKER)
    assert qa.stage == "qa" and qa.id != run.id
    assert "live worker" in fixture.invoke("stop", "issue", item, RESTARTED_WORKER, status=1)
    fixture.settle(item, qa, "qa-passed")
    assert "pipeline: verified\n" in fixture.source(item)
    assert "status: resolved\n" in fixture.source(item)
    assert proof in record.read_bytes()
    fixture.begin(item, status=1)

    # No stage starts on receipt arrival. A new reservation is required for
    # every retry and after explicit cancellation.
    finishing = fixture.begin(other, "request")
    fixture.settle(other, finishing, "cancelled", "request")
    resumed = fixture.begin(other, "request")
    assert resumed.id != finishing.id
    fixture.settle(other, finishing, "fix-completed", "request", status=1)
    for index in range(3):
        if index:
            resumed = fixture.begin(other, "request")
        fixture.settle(other, resumed, "run-failed", "request")
    assert "pipeline: failed\n" in fixture.source(other, "request")
    assert "pipeline_failures: 3\n" in fixture.source(other, "request")
    fixture.begin(other, "request", status=1)

    rework = fixture.add("request")
    fixture.invoke("queue", "request", rework)
    for cycle in range(3):
        fixing = fixture.begin(rework, "request")
        assert fixing.attempt == str(cycle)
        fixture.fix(rework, fixing, "request")
        reviewing = fixture.begin(rework, "request")
        fixture.settle(rework, reviewing, "qa-failed", "request")
    assert "pipeline: failed\n" in fixture.source(rework, "request")
    assert "pipeline_attempt: 3\n" in fixture.source(rework, "request")
    assert "status: in_progress\n" in fixture.source(rework, "request")

    legacy = fixture.add()
    fixture.invoke("queue", "issue", legacy)
    path = fixture.path(legacy)
    path.write_text(fixture.source(legacy).replace("pipeline: queued", "pipeline: qa")
                    .replace("pipeline_next_held: true", "pipeline_next_held: true\npipeline_next_receipt: " + "d" * 64))
    fixture.begin(legacy, status=1)
    fixture.invoke("stop", "issue", legacy, RESTARTED_WORKER)
    assert "pipeline: idle" in fixture.source(legacy) and "Interrupted run stopped." in fixture.source(legacy)
    assert "pipeline_next_receipt" not in fixture.source(legacy)
    verify_reviewed_edit(fixture)



def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--compiler", type=Path, required=True)
    parser.add_argument("--interpreter", type=Path, required=True)
    parser.add_argument("--stdlib", type=Path, required=True)
    args = parser.parse_args()
    app = Path(__file__).resolve().parents[1]
    with TemporaryDirectory(prefix="snitch-receipts-") as scratch:
        root = Path(scratch)
        for binary in (False, True):
            fixture_root = root / ("binary" if binary else "text")
            fixture_root.mkdir()
            program = fixture_root / "receipts.nil"
            subprocess.run([args.compiler, "--quiet", "--no-bundle", *(["--emit-binary-nil"] if binary else []),
                            "--sdk-path", args.stdlib, "-I", app / "backend", "-o", program,
                            app / "tests/snitch_pipeline_receipts.matrix"], check=True, timeout=25)
            verify(args.interpreter, program, fixture_root)
    print("Text and binary NIL verified Snitch claims, one-shot reviewed workspace edits, split publication, and durable provenance.")


if __name__ == "__main__":
    main()
