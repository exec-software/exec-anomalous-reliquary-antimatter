"""Exercise Pensieve observations from the real compile-only NIL project driver."""

from argparse import ArgumentParser
from hashlib import sha256
import json
from pathlib import Path
from shlex import quote
from shutil import copy2, copytree
from tempfile import TemporaryDirectory

from chat_partial_recovery import prepare
from desktop_window_actions import until
from elf_package import bridge, packaged_server, private_env
from image_preview import choose
from memory_tools import MODEL, Turn, add_source, call, names, provider, tool_results
from movie_media import private_dir, put_private
from movie_workbench import OWNER
from project_workflow import manifest
from workspace_bridge import create_threads

PENSIEVE = "pensieve_check_project"
WRITE = "write_file"
COMMAND = "run_command"
PAGE = "pensieve-compiler-page"
SOURCE = '''book pensieve_fixture
main returns override integer begin paragraph
    say "This program was never executed by Pensieve"
    give 0
end paragraph
'''

RUNTIME = '''
from argparse import ArgumentParser
from pathlib import Path
import json
import sys

files = ArgumentParser()
files.add_argument("--store", type=Path, required=True)
files.add_argument("--curriculum", type=Path, required=True)
args = files.parse_args()
observed = json.load(sys.stdin)
if observed["op"] == "status":
    corpus = json.loads(args.curriculum.read_text())
    result = {"corpus": {"id": corpus["id"], "entryCount": len(corpus["entries"])}}
elif observed["op"] == "recall":
    assert set(observed) == {"op", "session", "task", "cue", "language", "budget_chars"}
    assert observed["session"] == "primary" and observed["task"] == "nil.project.json"
    assert observed["language"] == "matrix" and observed["budget_chars"] == 6000
    assert "missing_" in observed["cue"] and len(observed["cue"]) <= 2400, observed
    trace = Path(__file__).resolve().parent.parent / "diagnostic-recalls"
    with trace.open("a") as target:
        target.write(json.dumps(observed) + "\\n")
    result = {"curriculumId": "compile-fixture", "text": "RAW-FIXTURE-NEVER-SHOWN",
              "items": [{"source": "curriculum", "language": "matrix", "text": "REFERENCE-FOR-DIAGNOSTIC"}]}
else:
    assert observed["op"] == "observe", observed
    trace = Path(__file__).resolve().parent.parent / "observations"
    with trace.open("a") as target:
        target.write(json.dumps(observed) + "\\n")
    result = {"event_id": 1, "measured": True, "verified": observed["outcome"]["status"] == "passed"}
print(json.dumps({"ok": True, "result": result}))
'''


def verify(args, room):
    package = args.package.resolve(strict=True)
    binaries = args.binaries.resolve(strict=True)
    runtime = private_dir(room / "runtime")
    py = private_dir(runtime / "pensieve")
    put_private(py / "__init__.py", b"")
    put_private(py / "bridge.py", RUNTIME.encode())
    put_private(runtime / "curriculum.json", b'{"schema_version":1,"id":"compile-fixture","entries":[{"language":"matrix"}]}')
    sdk = private_dir(room / "sdk")
    runtime_bin = private_dir(sdk / "bin")
    for name in ("nilcompiler", "nilinterpreter"):
        copy2(binaries / name, runtime_bin / name)
    actual_builder = runtime_bin / "nilbuild-real"
    copy2(binaries / "nilbuild", actual_builder)
    hold = room / "hold-check"
    checking = room / "checking"
    resume = room / "resume-check"
    wrapper = runtime_bin / "nilbuild"
    wrapper.write_text(
        "#!/bin/sh\n"
        f"if [ \"$1\" = check ] && [ -f {quote(str(hold))} ]; then\n"
        f"    touch {quote(str(checking))}\n"
        f"    while [ ! -f {quote(str(resume))} ]; do sleep .05; done\n"
        "fi\n"
        f"exec {quote(str(actual_builder))} \"$@\"\n"
    )
    wrapper.chmod(0o700)
    copytree(args.stdlib.resolve(strict=True), sdk / "nilstd")
    profile = private_dir(room / "profile")
    exchange = private_dir(room / "exchange")
    project = private_dir(room / "project")
    source = project / "main.matrix"
    source.write_text(SOURCE)
    definition = project / "nil.project.json"
    manifest(definition, source.name, "pensieve_fixture")
    put_private(exchange / "window-authority", OWNER.encode())
    env = private_env(room / "state") | {
        "ANTIMATTER_STATE_DIR": str(profile), "ANTIMATTER_FOLDER_EXCHANGE": str(exchange),
        "ANTIMATTER_PENSIEVE_RUNTIME": str(runtime), "NIL_SDK_PATH": str(sdk),
    }
    valid_edit = SOURCE.replace("give 0", "give 4")
    broken_edit = SOURCE.replace("give 0", "give missing_after_approved_edit")
    plans = {
        "good": [[call("check-good", PENSIEVE, path="main.matrix")]],
        "failed": [[call("check-failed", PENSIEVE)]],
        "stale": [[call("check-stale", PENSIEVE)]],
        "escape": [[call("escape", PENSIEVE, path="../outside.matrix")]],
        "headless": [[call("headless", PENSIEVE)]],
        "auto-good": [[call("write-good", WRITE, path="main.matrix", content=valid_edit)]],
        "auto-bad": [[call("write-bad", WRITE, path="main.matrix", content=broken_edit)]],
        "auto-cancel": [[call("write-cancel", WRITE, path="main.matrix", content=valid_edit)]],
        "auto-text": [[call("write-note", WRITE, path="notes.txt", content="No compile for this file")]],
        "auto-disabled": [[call("write-disabled", WRITE, path="main.matrix", content=SOURCE)]],
        "command-good": [[call("terminal-good", COMMAND, command=f"{wrapper} check --project nil.project.json")]],
        "command-bad": [[call("terminal-bad", COMMAND, command=f"{wrapper} check --project nil.project.json")]],
        "command-other": [[call("terminal-other", COMMAND, command="printf 'nilbuild check'")]],
    }
    with provider(plans) as (url, calls), packaged_server(package, room, env, use_fixture_exchange=True) as port:
        create_threads(port, "primary")
        choose(port, exchange, "primary", project)
        model = add_source(port, url, MODEL)
        assert bridge(port, "pensieve:setEnabled", OWNER, True)["enabled"]
        log = runtime / "observations"
        recalls = runtime / "diagnostic-recalls"
        checked = Turn(port, model, "good", owner=OWNER, mode="read", wait_seconds=25)
        checked.finish()
        answer, = [value["content"] for value in tool_results(calls["good"][-1])]
        assert PENSIEVE in names(calls["good"][0])
        assert "compiler check recorded" in answer and '"success":true' in answer, answer
        assert not (project / "build").exists() and not (project / ".antimatter").exists()
        good, = [json.loads(line) for line in log.read_text().splitlines()]
        assert good["program"] == {"main.matrix": SOURCE}
        assert good["session"] == "primary" and good["language"] == "matrix"
        evidence = good["outcome"]
        assert evidence["status"] == "passed" and evidence["verification"] == "compile"
        assert evidence["source_hashes"]["main.matrix"] == sha256(SOURCE.encode()).hexdigest()
        assert evidence["source_hashes"]["nil.project.json"] == sha256(definition.read_bytes()).hexdigest()

        broken = SOURCE.replace("give 0", "give missing_compiler_fixture")
        source.write_text(broken)
        Turn(port, model, "failed", owner=OWNER, mode="read", wait_seconds=25).finish()
        answer, = [value["content"] for value in tool_results(calls["failed"][-1])]
        assert "compiler check recorded" in answer and '"success":false' in answer, answer
        prior, failed = [json.loads(line) for line in log.read_text().splitlines()]
        assert prior == good and failed["outcome"]["status"] == "failed"
        assert failed["program"]["main.matrix"] == broken

        source.write_text(SOURCE)
        hold.touch()
        stale = Turn(port, model, "stale", owner=OWNER, mode="read", wait_seconds=25)
        try:
            until(checking.exists, "the actual project check is held after source admission")
            source.write_text(SOURCE.replace("give 0", "give 2"))
        finally:
            resume.touch()
        stale.finish()
        answer, = [value["content"] for value in tool_results(calls["stale"][-1])]
        assert "changed during the check" in answer and "compiler check recorded" not in answer, answer

        for case, owner in (("escape", OWNER), ("headless", None)):
            Turn(port, model, case, owner=owner, mode="read").finish()
            result, = [value["content"] for value in tool_results(calls[case][-1])]
            assert "compiler check recorded" not in result
        assert PENSIEVE not in names(calls["headless"][0])
        assert len(log.read_text().splitlines()) == 2

        def approve_edit(case):
            turn = Turn(port, model, case, owner=OWNER, mode="ask", wait_seconds=25)
            review = turn.approval(WRITE)
            assert review["tier"] == "write" and turn.invoke("tools:approve", review["approvalId"], True)
            turn.finish()
            answer, = [value["content"] for value in tool_results(calls[case][-1])]
            return answer

        assert not recalls.exists(), "explicit checks do not automatically request diagnostic recall"
        for status, edited, success in (("good", valid_edit, True), ("bad", broken_edit, False)):
            case = "auto-" + status
            before = len(log.read_text().splitlines())
            answer = approve_edit(case)
            assert "characters to main.matrix" in answer and "compiler check recorded" in answer, answer
            assert ('"success":true' if success else '"success":false') in answer, answer
            assert "RAW-FIXTURE-NEVER-SHOWN" not in answer
            assert ("REFERENCE-FOR-DIAGNOSTIC" in answer) is not success, answer
            assert source.read_text() == edited
            entries = [json.loads(line) for line in log.read_text().splitlines()]
            assert len(entries) == before + 1 and entries[-1]["outcome"]["status"] == ("passed" if success else "failed")
            assert entries[-1]["program"] == {"main.matrix": edited}

        checking.unlink()
        resume.unlink()
        cancelled = Turn(port, model, "auto-cancel", owner=OWNER, mode="ask", wait_seconds=25)
        review = cancelled.approval(WRITE)
        assert cancelled.invoke("tools:approve", review["approvalId"], True)
        try:
            until(checking.exists, "compile-only feedback started after the committed edit")
            assert source.read_text() == valid_edit and cancelled.invoke("chat:cancel")
        finally:
            resume.touch()
        cancelled.finish("cancelled")
        applied = cancelled.activities()[-1]
        assert applied["toolName"] == WRITE and applied["status"] == "done" and applied["outputReceipt"], applied
        assert "characters to main.matrix" in applied["result"]
        assert len(log.read_text().splitlines()) == 4

        answer = approve_edit("auto-text")
        assert "characters to notes.txt" in answer and "compiler check" not in answer
        assert (project / "notes.txt").read_text() == "No compile for this file"
        assert not bridge(port, "pensieve:setEnabled", OWNER, False)["enabled"]
        answer = approve_edit("auto-disabled")
        assert "characters to main.matrix" in answer and "compiler check" not in answer
        assert source.read_text() == SOURCE and len(log.read_text().splitlines()) == 4
        assert not (project / "build").exists()

        assert bridge(port, "pensieve:setEnabled", OWNER, True)["enabled"]
        assert bridge(port, "chat:renderer-ready", OWNER, PAGE)
        def run_command(case):
            def desktop_bridge(local_port, channel, *arguments):
                if channel == "chat:stream":
                    request = prepare(local_port, model, case, arguments[0]["requestId"], "primary")
                    return bridge(local_port, channel, request | {"useTools": True, "accessMode": "ask"}, OWNER, PAGE)
                return bridge(local_port, channel, *arguments)
            turn = Turn(port, model, case, owner=OWNER, wait_seconds=30, invoke_bridge=desktop_bridge)
            assert COMMAND in turn.approval(COMMAND)["toolName"]
            approval = next(activity["approvalId"] for activity in turn.activities()
                            if activity["toolName"] == COMMAND and activity["awaitingApproval"])
            assert turn.invoke("tools:approve", approval, True, OWNER, PAGE)
            turn.finish()
            answer, = [value["content"] for value in tool_results(calls[case][-1])]
            return answer, turn.activities()[-1]

        answer, terminal = run_command("command-good")
        assert "Exit status 0" in answer and "compiler check recorded" in answer and terminal["status"] == "done", answer
        source.write_text(broken)
        answer, terminal = run_command("command-bad")
        assert "Exit status " in answer and "Exit status 0" not in answer and terminal["status"] == "failed", answer
        assert "compiler check recorded" in answer and '"success":false' in answer, answer
        assert "REFERENCE-FOR-DIAGNOSTIC" in answer and "RAW-FIXTURE-NEVER-SHOWN" not in answer, answer
        answer, terminal = run_command("command-other")
        assert "nilbuild check" in answer and "compiler check recorded" not in answer and terminal["status"] == "done", answer
        records = [json.loads(line) for line in log.read_text().splitlines()]
        assert len(records) == 6 and [row["outcome"]["status"] for row in records[-2:]] == ["passed", "failed"]
        first_cue, other_cue = [json.loads(line)["cue"] for line in recalls.read_text().splitlines()]
        assert "missing_after_approved_edit" in first_cue and "missing_compiler_fixture" in other_cue
        assert not (project / "build").exists()


if __name__ == "__main__":
    parser = ArgumentParser(description=__doc__)
    for option in ("package", "binaries", "stdlib"):
        parser.add_argument("--" + option, type=Path, required=True)
    with TemporaryDirectory(prefix="antimatter-pensieve-compiler-") as folder:
        verify(parser.parse_args(), Path(folder))
    print("Pensieve retained passed and failed compile observations from explicit checks and approved NIL edits.")
