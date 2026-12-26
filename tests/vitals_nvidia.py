#!/usr/bin/env python3
"""Exercise NVIDIA Vitals with a fixture executable and no physical GPU."""

import json
import os
from pathlib import Path
import subprocess
import sys
import tempfile


ROOT = Path(__file__).resolve().parents[1]
QUERY = [
    "--query-gpu=name,utilization.gpu,memory.used,memory.total,temperature.gpu,power.draw",
    "--format=csv,noheader,nounits",
]
CSV = (
    "NVIDIA Fixture, 37, 512, 8192, 52, 17.25\r\n"
    "\"NVIDIA, Lab \"\"model\"\"\", [N/A], 0, 4096, [Not Supported], N/A\n"
    "ignoring diagnostic noise\n"
)
READINGS = [
    {"name": "NVIDIA Fixture", "usage": 0.37, "memoryUsed": 512 * 1048576,
     "memoryTotal": 8192 * 1048576, "celsius": 52, "watts": 17.25},
    {"name": 'NVIDIA, Lab "model"', "usage": None, "memoryUsed": 0,
     "memoryTotal": 4096 * 1048576, "celsius": None, "watts": None},
]


def main():
    sdk = Path(os.environ.get("NIL_SDK", ROOT / "build/nil-sdk"))
    stdlib = Path(os.environ.get("NIL_STD", ROOT / "build/deps/nil/nilstd/src"))
    compiler = Path(os.environ.get("NIL_COMPILER", sdk / "bin/nilcompiler"))
    interpreter = Path(os.environ.get("NIL_INTERPRETER", sdk / "bin/nilinterpreter"))
    with tempfile.TemporaryDirectory(prefix="vitals-nvidia-") as scratch:
        directory = Path(scratch)
        package = directory / "antimatter"
        package.mkdir()
        executable = directory / "fixed nvidia-smi fixture"
        calls = directory / "calls"
        stopped = directory / "stopped"
        artifact = directory / "vitals-nvidia.nil"
        module = ROOT / "backend/antimatter/vitals_nvidia.matrix"
        source = module.read_text()
        # Substitute only the production executable literal in this private
        # build. The production bridge and environment expose no override.
        constant = 'constant nvidia-smi as text is "/usr/bin/nvidia-smi"'
        assert source.count(constant) == 1
        copy = package / module.name
        copy.write_text(source.replace(constant, f'constant nvidia-smi as text is "{executable}"'))
        subprocess.run([
            compiler, "--quiet", "--no-bundle", "-I", stdlib, "-I", directory, "-I", ROOT / "backend",
            "-o", artifact, ROOT / "tests/vitals_nvidia.matrix",
        ], check=True, timeout=30)
        command = [interpreter, "--no-ai", artifact, "--"]

        def run(*args, mode="success"):
            completed = subprocess.run(
                [*command, *args], capture_output=True, text=True, check=True, timeout=9,
                env=os.environ | {"FIXTURE_NVIDIA_MODE": mode},
            )
            assert not completed.stderr, completed.stderr
            return [json.loads(line) for line in completed.stdout.splitlines()]

        def launch_case(mode, decoded, absent, call_count, action="probe"):
            calls.unlink(missing_ok=True)
            stopped.unlink(missing_ok=True)
            additional = [calls] if action == "cancel" else []
            result = run(action, directory, *additional, mode=mode)
            assert result == [[], *decoded, absent], (mode, result)
            actual = [json.loads(line) for line in calls.read_text().splitlines()] if calls.exists() else []
            assert actual == [QUERY] * call_count, (mode, actual)

        assert run("parse", CSV) == [READINGS]
        assert run("parse", "   , 1,2,3,4,5\nempty\n") == [[]]
        assert run("parse", "GPU, bad, Infinity, 1e308, -2, NaN")[0] == [
            {"name": "GPU", "usage": None, "memoryUsed": None, "memoryTotal": None,
             "celsius": -2, "watts": None},
        ]
        launch_case("absent", [[]], True, 0)
        executable.write_text(f"""#!{sys.executable}
import json
import os
from pathlib import Path
import signal
import sys
import time

assert Path.cwd() == Path({str(directory)!r})
assert not os.read(0, 1)
assert not any(os.isatty(fd) for fd in range(3))
mode = os.environ["FIXTURE_NVIDIA_MODE"]
if mode == "deadline":
    def stop(*_):
        Path({str(stopped)!r}).touch()
        sys.exit(0)
    signal.signal(signal.SIGTERM, stop)
calls = Path({str(calls)!r})
count = len(calls.read_text().splitlines()) if calls.exists() else 0
with calls.open("a") as log:
    log.write(json.dumps(sys.argv[1:]) + "\\n")
assert sys.argv[1:] == {QUERY!r}
if mode == "fail" or (mode == "error-after-success" and count):
    raise SystemExit(7)
if mode == "empty":
    raise SystemExit(0)
if mode == "limit":
    sys.stdout.write("NVIDIA Fixture, 37, 512, 8192, 52, 17.25\\n" * 2000)
    raise SystemExit(0)
if mode == "deadline":
    time.sleep(30)
sys.stdout.buffer.write({CSV.encode()!r})
""")
        executable.chmod(0o600)
        launch_case("not-executable", [[]], True, 0)
        executable.chmod(0o700)
        launch_case("success", [READINGS], False, 1)
        launch_case("empty", [[]], True, 1)
        launch_case("fail", [[]], True, 1)
        launch_case("limit", [[]], True, 1)
        launch_case("deadline", [[]], True, 1)
        assert stopped.is_file()
        launch_case("deadline", [[]], True, 1, action="cancel")
        assert stopped.is_file()
        launch_case("error-after-success", [READINGS, []], False, 2, action="refresh")
    print("NVIDIA Vitals passed fixed argv, CSV conversion, cache, backoff, output cap and timeout with fixtures.")


if __name__ == "__main__":
    main()
