#!/usr/bin/env python3
"""Test incremental Vitals process sampling on the standalone ELF interpreter."""

import json
import os
from pathlib import Path
from statistics import quantiles
import subprocess
import sys
import tempfile


ROOT = Path(__file__).resolve().parents[1]


def stat_line(*, pid=17, name="has ) spaces\nand (brackets)", utime=200, stime=90,
              started=3780, pages=100):
    fields = ["S"] + ["0"] * 49
    for column, value in ((14, utime), (15, stime), (22, started), (24, pages)):
        fields[column - 3] = str(value)
    return f"{pid} ({name}) " + " ".join(fields)


def main():
    sdk = Path(os.environ.get("NIL_SDK", ROOT / "build/nil-sdk"))
    stdlib = Path(os.environ.get("NIL_STD", ROOT / "build/deps/nil/nilstd/src"))
    compiler = Path(os.environ.get("NIL_COMPILER", sdk / "bin/nilcompiler"))
    interpreter = Path(os.environ.get("NIL_INTERPRETER", sdk / "bin/nilinterpreter"))
    with tempfile.TemporaryDirectory(prefix="vitals-processes-") as scratch:
        artifact = Path(scratch) / "vitals-processes.nil"
        subprocess.run([
            compiler, "--quiet", "--no-bundle", "-I", stdlib, "-I", ROOT / "backend",
            "-o", artifact, ROOT / "tests/vitals_processes.matrix",
        ], check=True, timeout=30)
        command = [interpreter, "--no-ai", artifact, "--"]

        def run(*args):
            completed = subprocess.run(
                [*command, *args], capture_output=True, text=True, check=True, timeout=10,
            )
            assert not completed.stderr, completed.stderr
            return json.loads(completed.stdout)

        default = stat_line()
        later = stat_line(utime=260, stime=110, pages=120)
        result = run("delta", default, later, "17")
        assert result == [{
            "pid": 17, "name": "has ) spaces\nand (brackets)", "cpu": 0.1, "memory": 120 * 4096,
        }], result
        assert run("delta", default, later, "18") == []
        assert run("delta", default, stat_line(started=4090), "17") == []
        assert run("delta", default, "17 (truncated) S 1", "17") == []
        assert run("delta", default, stat_line(utime=2**63 - 1, stime=1), "17") == []
        assert run("delta", default, stat_line(pages=-1, utime=1), "17")[0]["memory"] == 0
        assert [entry["pid"] for entry in run("rank")] == [1, 2, 7, 3, 4, 5, 6, 8]

        # A temporary CPU worker supplies a measurable process independent of other workloads.
        with subprocess.Popen([sys.executable, "-c", "while True: pass"]) as worker:
            try:
                with subprocess.Popen([*command, "live"], stdout=subprocess.PIPE,
                                      stderr=subprocess.PIPE, text=True) as live:
                    own_pid = live.pid
                    output, error = live.communicate(timeout=20)
                    assert live.returncode == 0 and not error, error
            finally:
                worker.terminate()
        windows = [line for line in output.splitlines() if line.startswith("slice ")]
        examined = [int(line.split()[1]) for line in output.splitlines() if line.startswith("examined ")]
        samples = [json.loads(line) for line in output.splitlines() if line.startswith("[")]
        assert len(samples) == 4 and samples[0] == [] and len(examined) == 2, output
        for app in samples[1::2]:
            assert len(app) == 1 and app[0]["type"] == "NIL server" and app[0]["pid"] == own_pid, app
            assert app[0]["cpu"] >= 0 and app[0]["memory"] > 0, app
        assert 1 <= len(samples[2]) <= 8 and all(1 <= count <= 8192 for count in examined), samples[2]
        assert len(windows) >= sum((count + 23) // 24 for count in examined), (examined, windows)
        worker_readings = [reading for reading in samples[2] if reading["pid"] == worker.pid]
        assert worker_readings and worker_readings[0]["cpu"] > 0, samples[2]
        timings = [int(line.split()[1]) for line in windows]
        p95 = quantiles(timings, n=20)[-1] if len(timings) > 1 else timings[0]
        print(f"Process sampling passed. PIDs per pass {examined}, slices {len(timings)}, "
              f"p95 {p95:.1f} ms, longest {max(timings)} ms.")


if __name__ == "__main__":
    main()
