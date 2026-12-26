"""Verify the standalone Impulse gate preview without any sampler or provider calls."""

from argparse import ArgumentParser
import json
import os
from pathlib import Path
import subprocess
from tempfile import TemporaryDirectory

from agent_tasks import application
from elf_package import bridge, private_env
from impulse_preferences import DEFAULTS, INACTIVE
from movie_media import private_dir, put_private
from movie_workbench import OWNER


ROOT = Path(__file__).resolve().parents[1]
SAMPLE_AT = 1700000000000
DRIVES = ("vigilance", "curiosity", "diligence", "company", "rest")


def verify_math(room, compiler, interpreter, stdlib):
    environment = private_env(room / "runtime")

    def run_fixture(name, mode):
        program = room / f"{name}.nil"
        fixture = ROOT / "tests" / f"{name}.matrix"
        subprocess.run([compiler, "--quiet", "--no-bundle", *mode, "-I", stdlib,
                        "-I", ROOT / "backend", "--output", program, fixture], check=True, timeout=50, env=environment)
        return subprocess.check_output([interpreter, "--no-ai", program], text=True, timeout=10, env=environment)

    for mode in ([], ["--emit-binary-nil"]):
        assert run_fixture("impulse_bus", mode).strip() == "Impulse bus parity passed."
        assert run_fixture("impulse_deliberation", mode).strip() == "Impulse deliberation parity passed."
        assert run_fixture("impulse_journal", mode).strip() == "Impulse journal parity passed."
        assert run_fixture("impulse_beat", mode).strip() == "Impulse beat parity passed."
        output = run_fixture("impulse_gate_preview", mode)
        quiet, pressure, blocked = [json.loads(text) for text in output.splitlines()]
        untouched = [{"id": kind, "level": 0, "updatedAt": SAMPLE_AT} for kind in DRIVES]
        assert quiet == {"deliberate": False, "driver": None, "reason": "Nothing on the bus.", "salience": 0,
                         "signalCount": 0, "drives": untouched}
        # v55 scales fractional memory and disk readings with a denominator floor of 1.
        weights = (0.736, 0.55, 0.43, 0.52)
        expected = 1
        for weight in weights:
            expected *= 1 - weight
        expected = round(1 - expected, 3)
        assert pressure == {"deliberate": True, "driver": "vigilance", "reason": "vigilance at 0.97.", "salience": expected,
                            "signalCount": 4, "drives": [{**untouched[0], "level": expected}, *untouched[1:]]}, pressure
        assert blocked == pressure | {"deliberate": False, "reason": "Deliberation budget is zero."}
        assert "PRIVATE-" not in output


def verify_bridge(bundle, room):
    profile = private_dir(room / "profile")
    journal = profile / "impulse.json"
    record = b'{"version":1,"journal":[{"reason":"Synthetic saved history"}]}'
    put_private(journal, record)
    preference = profile / "impulse-preferences.json"
    watched = [journal, preference, profile / "tasks.json", profile / "conversations.json"]

    def files():
        return [path.read_bytes() if path.exists() else None for path in watched]

    with application(bundle, room / "first", profile) as (port, _):
        assert bridge(port, "impulse:settings", OWNER) == DEFAULTS
        bridge(port, "impulse:preview-beat", status=403)
        bridge(port, "impulse:preview-beat", "f" * 48, status=403)
        bridge(port, "impulse:preview-beat", OWNER, {"at": SAMPLE_AT}, status=403)
        bridge(port, "impulse:preview-beat", OWNER, status=409)
        assert not preference.exists()
        saved = DEFAULTS | {"enabled": True, "gateProvider": "fixture-unavailable", "gateModel": "fixture-unavailable",
                            "mayAct": True, "maySpeak": True, "actAgentId": "fixture-unavailable"}
        assert bridge(port, "impulse:set-settings", OWNER, saved) == saved
        original = files()
        for _ in range(2):
            bridge(port, "impulse:preview-beat", OWNER, status=422)
        assert files() == original and journal.read_bytes() == record
        assert bridge(port, "impulse:state") == INACTIVE and bridge(port, "impulse:counters") is None
        for channel in ("impulse:tick", "impulse:forget", "impulse:publish"):
            bridge(port, channel, status=501)

    with application(bundle, room / "restart", profile) as (port, _):
        assert bridge(port, "impulse:settings", OWNER) == saved
        bridge(port, "impulse:preview-beat", OWNER, status=422)
        assert files() == original and bridge(port, "impulse:state") == INACTIVE
        assert bridge(port, "impulse:set-settings", OWNER, DEFAULTS) == DEFAULTS
        bridge(port, "impulse:preview-beat", OWNER, status=409)
        assert journal.read_bytes() == record


if __name__ == "__main__":
    parser = ArgumentParser(description=__doc__)
    parser.add_argument("--package", type=Path, required=True)
    parser.add_argument("--compiler", type=Path, required=True)
    parser.add_argument("--stdlib", type=Path, required=True)
    options = parser.parse_args()
    package = options.package.resolve(strict=True)
    with TemporaryDirectory(prefix="antimatter-impulse-gate-preview-") as folder:
        scratch = Path(folder)
        verify_math(scratch, options.compiler.resolve(strict=True), package / "bin/nilinterpreter", options.stdlib.resolve(strict=True))
        verify_bridge(package, scratch)
    print("Standalone Impulse Gate matched v55 arithmetic on synthetic Vitals and preserved opt-in, native scope, and inactive runtime.")
