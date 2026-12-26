#!/usr/bin/env python3
"""Run an isolated Nib workspace and process fixture on the ELF interpreter."""
import hashlib
import json
import os
from pathlib import Path
import subprocess
from tempfile import TemporaryDirectory

ROOT = Path(__file__).resolve().parents[1]
SDK = Path(os.environ.get("NIL_SDK", ROOT / "build/nil-sdk"))
COMPILER = os.environ.get("NIL_COMPILER", SDK / "bin/nilcompiler")
INTERPRETER = os.environ.get("NIL_INTERPRETER", SDK / "bin/nilinterpreter")
STDLIB = os.environ.get("NIL_STD", ROOT / "build/deps/nil/nilstd/src")

MANIFEST = r'''nildata 1
object
  schema is "nib.workspace.v1"
  name is "Demo"
  shared is an array
    item is an object
      id is "base"
      command is an array
        item is "job"
      end array
      watches is an array
        item is "game/src"
      end array
      produces is an array
        item is "base.bin"
      end array
      options is an array
        item is an object
          name is "JOBS"
          minimum is 1
          maximum is 4
          value is 2
        end object
      end array
    end object
  end array
  targets is an array
    item is an object
      id is "game"
      directory is "game"
      versionFile is "VERSION"
      versionGate is an array
        item is "job"
        item is "version"
      end array
      stages is an array
        item is an object
          id is "compile"
          command is an array
            item is "job"
          end array
          requires is an array
            item is "base"
          end array
          produces is an array
            item is "artifact"
          end array
        end object
      end array
      launches is an array
        item is an object
          id is "play"
          command is an array
            item is "job"
          end array
          acceptsArguments is true
        end object
        item is an object
          id is "check"
          command is an array
            item is "job"
          end array
        end object
      end array
    end object
  end array
  diagnostics is an array
    item is an object
      id is "matrix-warning"
      severity is "warning"
      pattern is "^\\s*(\\S+\\.(?:matrix|mat|ny)):(\\d+)(?::(\\d+))?:\\s*(warning\\b.*)$"
      file is 1
      line is 2
      column is 3
      message is 4
      base is "game"
    end object
    item is an object
      id is "compiler"
      pattern is "^(.+):([0-9]+): (.+)$"
      file is 1
      line is 2
      message is 3
      base is "game"
    end object
  end array
end object
'''
JOB = """#!/bin/sh
case "$1" in
    version) cat VERSION ;;
    stop) exec /bin/sleep 20 ;;
    fail) echo 'failure'; exit 17 ;;
    flood) i=0; while [ "$i" -lt 2100 ]; do echo "$i"; i=$((i + 1)); done ;;
    *) printf '%s\\n' "$JOBS" "$1" 'src/a.matrix:7: compiler says hello' 'src/a.matrix:8:2: warning: unused'; printf 'last line' ;;
esac
"""


def exercise(program, directory):
    project = directory / "project"
    other = directory / "other"
    state = directory / "profile"
    source = project / "game/src"
    source.mkdir(parents=True)
    state.mkdir(mode=0o700)
    other.mkdir()
    (project / "game/VERSION").write_text("v12\n")
    (project / "base.bin").touch()
    os.utime(project / "base.bin", (1, 1))
    (source / "a.matrix").touch()
    manifest = project / "nib.workspace.nildata"
    manifest.write_text(MANIFEST)
    job = project / "job"
    job.write_text(JOB)
    job.chmod(0o700)
    digest = hashlib.sha256(manifest.read_bytes()).hexdigest()
    base = {"targetId": "game", "digest": digest, "root": str(project)}

    def call(operation, args, opened=project, alternative=other):
        result = subprocess.run([INTERPRETER, program, opened, alternative, operation, state, json.dumps(args)],
                                check=True, capture_output=True, text=True, timeout=15)
        return [json.loads(line) for line in result.stdout.splitlines()]

    plain, target = call("tools", {"targetId": "game"})
    assert plain["workspace"]["name"] == "Demo" and target["target"]["id"] == "game"
    assert plain["workspace"]["selectedTargetId"] == "game"
    assert plain["targets"][0]["version"]["gate"] != "pass"
    child, approved = call("ascend", {}, source, project)
    assert child is None and approved["levelsUp"] == 2 and approved["suggestedTargetId"] == "game"
    assert approved["states"][0]["version"]["version"] == "v12"
    stages = approved["states"][0]["stages"]
    assert stages[0]["freshness"] == "stale" and stages[1]["blockedBy"] == ["base"], stages
    assert stages[1]["freshness"] == "missing"
    assert call("open-diagnostic", {"file": "game/src/a.matrix"}) == ["game/src/a.matrix"]
    assert "refused" in call("open-diagnostic", {"file": "../other/file"})[0]
    build = {**base, "stageId": "base", "options": {"JOBS": 3}}
    launch = {**base, "launchId": "play"}
    for route, args in [("build", {**build, "digest": "bad"}), ("build", {**build, "stageId": "unknown"}),
                        ("build", {**build, "options": {"JOBS": 9}}),
                        ("launch", {**launch, "launchId": "check", "arguments": ["bad"]})]:
        assert "refused" in call(route, args)[0]
    run, transcript, outside = call("build", build)
    assert run["phase"] == "done" and run["output"][0] == "3" and run["output"][-1] == "last line", run
    assert run["diagnostics"][0]["file"] == "game/src/a.matrix" and run["diagnostics"][0]["line"] == 7
    assert run["warnings"] == 1 and run["diagnostics"][1]["column"] == 2 and run["diagnostics"][1]["message"] == "warning: unused", run
    assert transcript["output"]["lines"] == run["output"] and not outside["recent"]
    assert call("version-gate", base)[0]["output"] == ["v12"]
    literal = "a b; echo unreachable"
    assert call("launch", {**launch, "arguments": [literal]})[0]["output"][1] == literal
    failed = call("launch", {**launch, "arguments": ["fail"]})[0]
    assert failed["phase"] == "failed" and failed["exitCode"] == 17
    stopped = call("cancel", {**launch, "arguments": ["stop"]})[0]
    assert stopped["phase"] == "cancelled"
    long_run, page, _ = call("launch", {**launch, "arguments": ["flood"]})
    assert len(long_run["output"]) == 2000 and long_run["outputTruncated"]
    assert page["output"]["lines"] == [str(i) for i in range(1980, 2100)]
    job.rename(other / "job")
    job.symlink_to(other / "job")
    assert "refused" in call("build", build)[0]
    manifest.rename(other / "manifest")
    manifest.symlink_to(other / "manifest")
    assert "refused" in call("workspace", {})[0]


def main():
    with TemporaryDirectory(prefix="antimatter-nib-") as temporary:
        root = Path(temporary)
        program = root / "fixture.nil"
        for index, flags in enumerate(([], ["--emit-binary-nil"])):
            subprocess.run([COMPILER, "--quiet", "--no-bundle", *flags, "-I", STDLIB, "-I", ROOT / "backend",
                            "-o", program, ROOT / "tests/nib_engine.matrix"], check=True, timeout=45)
            exercise(program, root / str(index))
    print("PASS Nib Engine workspace, tools, diagnostics, supervised stages, launches, gate, cancellation and isolation")


if __name__ == "__main__":
    main()
