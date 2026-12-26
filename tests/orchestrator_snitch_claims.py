"""Exercise Snitch claims across independently running NIL interpreters."""

from argparse import ArgumentParser
from contextlib import ExitStack
import os
from pathlib import Path
from select import select
import subprocess
from tempfile import TemporaryDirectory

from elf_package import private_env


SOURCE = (
    "\ufeff---\r\nid: {identifier}\r\ntitle: \"Claim fixture\"\r\nstatus: in_progress\r\n"
    "severity: medium\r\ncreated: 2026-02-01T00:00:00Z\r\npipeline: queued\r\n"
    "pipeline_generation: 7\r\npipeline_attempt: 0\r\n{held}"
    "unknown_key: untouched\r\n---\r\n\r\nA report.\r\n\r\n## Actual Behavior\r\n\r\nUnchanged body.\r\n"
)


class Fixture:
    def __init__(self, directory, sdk, program, *, local=False, held=False):
        self.folder = directory
        self.env = private_env(directory / "session")
        self.state = directory / "profile"
        self.state.mkdir(mode=0o700)
        self.records = (self.state / "snitch-local" if local else
                        Path(self.env["HOME"]) / ".antimatter/snitch")
        self.records.mkdir(parents=True, mode=0o700)
        self.project = self.records / "Default.yaml"
        self.identifier = "BUG-DEADBEEF" if local else "BUG-FIXTURE"
        if not local:
            self.project.write_text(
                "name: Default\nissues_dir: issues\nrepo: /unapproved/workspace\n", encoding="utf-8"
            )
        self.item = self.records / "issues" / (self.identifier + ".md")
        self.item.parent.mkdir(mode=0o700)
        self.original = SOURCE.format(identifier=self.identifier,
                                      held="pipeline_next_held: true\r\n" if held else "").encode()
        self.item.write_bytes(self.original)
        self.sdk = sdk
        self.program = program

    def command(self, mode):
        return [self.sdk / "nilinterpreter", "--no-ai", self.program, "--",
                mode, self.state, self.records, self.identifier]

    def run(self, mode):
        result = subprocess.run(self.command(mode), env=self.env, text=True, capture_output=True, timeout=15)
        assert result.returncode == 0, result.stderr
        return result.stdout.strip()

    def spawn(self, mode, resources):
        result = resources.enter_context(
            subprocess.Popen(self.command(mode), env=self.env, text=True, stdin=subprocess.PIPE,
                             stdout=subprocess.PIPE, stderr=subprocess.PIPE)
        )
        resources.callback(lambda: result.kill() if result.poll() is None else None)
        assert select([result.stdout], [], [], 15)[0], "Synthetic claim did not report readiness."
        assert result.stdout.readline().strip() == "ready", result.communicate(timeout=10)[1]
        return result

    def verify_record(self, *, stage, status=b"in_progress"):
        saved = self.item.read_bytes()
        assert saved.startswith(b"\xef\xbb\xbf---\r\n")
        assert b"\r\npipeline: " + stage + b"\r\n" in saved
        assert b"\r\nstatus: " + status + b"\r\n" in saved
        assert b"pipeline_next_workflow_" not in saved
        assert b"PRIVATE-REMOTE-ERROR" not in saved and b"PRIVATE-CANCELLATION-DETAIL" not in saved
        assert b"\r\nunknown_key: untouched\r\n" in saved
        assert saved.split(b"\r\n---\r\n", 1)[1] == self.original.split(b"\r\n---\r\n", 1)[1]
        return saved


def finish(proc):
    output, error = proc.communicate(timeout=15)
    assert proc.returncode == 0, error
    return output.strip()


def replace(path, contents=None):
    before = path.read_bytes() if contents is None else contents
    source = path.with_suffix(".swap")
    source.write_bytes(before)
    os.replace(source, path)


def verify(root, sdk, program):
    external = Fixture(root / "external", sdk, program)
    assert external.run("pass") == "passed"
    assert b'pipeline_note: "actually fixed"' in external.verify_record(stage=b"verified", status=b"resolved")

    local = Fixture(root / "local", sdk, program, local=True)
    assert local.run("qa-failure") == "qa-failed"
    assert b'QA failed 3 times. Last verdict: Still broken.' in local.verify_record(stage=b"failed")

    failures = Fixture(root / "failures", sdk, program)
    assert failures.run("errors") == "stage-failed"
    assert b"pipeline_failures: 3\r\n" in failures.verify_record(stage=b"failed")

    held = Fixture(root / "legacy-hold", sdk, program, held=True)
    assert held.run("held") == "refused"
    assert held.item.read_bytes() == held.original

    race = Fixture(root / "race", sdk, program)
    with ExitStack() as resources:
        first = race.spawn("race", resources)
        second = race.spawn("race", resources)
        for contender in (first, second):
            contender.stdin.write("\n")
            contender.stdin.flush()
        assert sorted((finish(first), finish(second))) == ["claimed", "refused"]
    assert race.item.read_bytes().count(b"pipeline_next_workflow_claim:") == 1
    assert race.run("recover") == "refused", "Legacy claims have no owner witness."

    for name, mode in (
        ("same-item", "preclaim-stale"), ("same-project", "preclaim-stale"),
        ("same-claimed-item", "claimed-stale"), ("removed", "claimed-stale"),
        ("new-stage", "claimed-stale"), ("new-generation", "claimed-stale"),
        ("root", "claimed-stale"), ("symlink", "claimed-stale"),
    ):
        fixture = Fixture(root / name, sdk, program)
        with ExitStack() as resources:
            process = fixture.spawn(mode, resources)
            if name in {"same-item", "same-claimed-item"}:
                replace(fixture.item)
            elif name == "same-project":
                replace(fixture.project)
            elif name == "removed":
                fixture.item.unlink()
            elif name == "new-stage":
                replace(fixture.item, fixture.item.read_bytes().replace(b"pipeline: fixing", b"pipeline: qa"))
            elif name == "new-generation":
                replace(fixture.item, fixture.item.read_bytes().replace(b"pipeline_generation: 7", b"pipeline_generation: 8"))
            elif name == "root":
                backup = fixture.records.with_suffix(".previous")
                fixture.records.rename(backup)
                fixture.item.parent.mkdir(parents=True)
                fixture.item.write_bytes(fixture.original)
                fixture.project.write_bytes((backup / fixture.project.name).read_bytes())
            else:
                outside = fixture.folder / "other.md"
                fixture.item.rename(outside)
                fixture.item.symlink_to(outside)
            before = fixture.item.read_bytes() if fixture.item.exists() else None
            process.stdin.write("\n")
            process.stdin.flush()
            assert finish(process) == ("refused" if mode == "preclaim-stale" else "stale")
            assert before == (fixture.item.read_bytes() if fixture.item.exists() else None)

    clean_stop = Fixture(root / "owned-stop", sdk, program)
    assert clean_stop.run("owned-stop") == "owner-closed"
    clean_stop.verify_record(stage=b"fixing")
    retired = Fixture(root / "retired-owner", sdk, program, local=True)
    assert retired.run("owner-fence") == "owner-closed"
    assert retired.run("recover") == "recovered"
    retired.verify_record(stage=b"fixing")

    for name in ("dead-owner", "replaced-lock", "changed-lease-stage"):
        fixture = Fixture(root / name, sdk, program)
        with ExitStack() as resources:
            owner = fixture.spawn("owned-crash", resources)
            assert fixture.run("recover") == "refused", "An active owner cannot be retired."
            owner.kill()
            owner.communicate(timeout=10)
            lock, = (fixture.state / "snitch-workflow-owners").glob("*.lock")
            assert lock.read_bytes() == b""
            if name == "replaced-lock":
                replace(lock)
                lock.chmod(0o600)
            elif name == "changed-lease-stage":
                replace(fixture.item, fixture.item.read_bytes().replace(b"pipeline: fixing", b"pipeline: qa"))
            before = fixture.item.read_bytes()
            if name == "dead-owner":
                assert fixture.run("recover") == "recovered"
                fixture.verify_record(stage=b"fixing")
                assert fixture.run("recover") == "refused", "The interrupted receipt was already retired."
                assert fixture.run("owned-stop") == "owner-closed", "A fresh owner should be able to claim after recovery."
            else:
                assert fixture.run("recover") == "refused"
                assert fixture.item.read_bytes() == before
    print("Snitch workflow claims passed assignment, interruption, QA progression, exact source checks and explicit dead-owner recovery.")


if __name__ == "__main__":
    parser = ArgumentParser(description=__doc__)
    parser.add_argument("--sdk", type=Path, required=True, help="Directory containing nilinterpreter.")
    parser.add_argument("--program", type=Path, required=True, help="Compiled orchestrator_snitch_claims.matrix.")
    args = parser.parse_args()
    with TemporaryDirectory(prefix="antimatter-snitch-claims-") as temporary:
        verify(Path(temporary), args.sdk.resolve(strict=True), args.program.resolve(strict=True))
