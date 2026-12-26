"""Exercise the dormant standalone Impulse preferences through the ELF bridge."""

from argparse import ArgumentParser
import json
from pathlib import Path
import stat
from tempfile import TemporaryDirectory

from agent_tasks import application
from elf_package import bridge
from movie_media import private_dir, put_private
from movie_workbench import OWNER


DEFAULTS = {
    "enabled": False,
    "tickSeconds": 60,
    "gateProvider": None,
    "gateModel": None,
    "budget": {"deliberationsPerHour": 20, "actsPerHour": 4, "speechPerHour": 2},
    "mayAct": False,
    "maySpeak": False,
    "actAgentId": None,
}
INACTIVE = {
    "available": False,
    "enabled": False,
    "running": False,
    "lastTickAt": None,
    "lastDeliberationAt": None,
    "nextTickAt": None,
    "drives": [],
    "pending": [],
    "workingSet": [],
    "spend": {"deliberations": 0, "acts": 0, "speech": 0},
    "lastGate": None,
    "error": None,
}


def assert_inactive(port):
    assert bridge(port, "impulse:state") == INACTIVE
    bridge(port, "impulse:journal", status=403)
    assert bridge(port, "impulse:journal", OWNER) == []
    assert bridge(port, "impulse:journal", OWNER, 25) == []
    assert bridge(port, "impulse:counters") is None
    bridge(port, "impulse:state", {"unexpected": True}, status=400)
    bridge(port, "impulse:journal", OWNER, 1, 2, status=400)
    bridge(port, "impulse:tick", status=501)
    bridge(port, "impulse:publish", {"key": "fixture.observe", "summary": "Synthetic", "weight": 1}, status=501)
    bridge(port, "impulse:forget", status=501)
    assert bridge(port, "impulse:state") == INACTIVE


def verify(bundle, room):
    profile = private_dir(room / "profile")
    file = profile / "impulse-preferences.json"
    legacy_journal = profile / "impulse.json"
    journal_fixture = b'{"version":1,"journal":[{"reason":"Synthetic v55 record"}]}'
    put_private(legacy_journal, journal_fixture)
    expected_agent = "🧪" * 60
    with application(bundle, room / "initial", profile) as (port, _):
        assert bridge(port, "impulse:settings", OWNER) == DEFAULTS
        assert_inactive(port)
        assert not file.exists()

        bridge(port, "impulse:settings", status=403)
        bridge(port, "impulse:settings", "f" * 48, status=403)
        bridge(port, "impulse:set-settings", {"enabled": True}, status=403)
        bridge(port, "impulse:set-settings", "f" * 48, {"enabled": True}, status=403)
        bridge(port, "impulse:set-settings", OWNER, [], status=422)
        assert not file.exists()

        configured = bridge(port, "impulse:set-settings", OWNER, {
            "enabled": True,
            "tickSeconds": 9000.5,
            "gateProvider": "\u00a0 demo-source \u3000",
            "gateModel": "🧪" * 151,
            "budget": {"deliberationsPerHour": " 12.8 ", "actsPerHour": -8, "speechPerHour": 900},
            "mayAct": "true",
            "maySpeak": True,
            "actAgentId": "  " + expected_agent + "  ",
            "token": "do not persist",
            "runtime": {"running": True, "spend": 50},
        })
        assert configured == DEFAULTS | {
            "enabled": True,
            "tickSeconds": 3600,
            "gateProvider": "demo-source",
            "budget": {"deliberationsPerHour": 12, "actsPerHour": 0, "speechPerHour": 60},
            "maySpeak": True,
            "actAgentId": expected_agent,
        }, configured
        assert json.loads(file.read_text()) == {"version": 1, "impulse": configured}
        assert stat.S_IMODE(file.stat().st_mode) == 0o600
        raw = file.read_bytes()
        assert_inactive(port)
        assert file.read_bytes() == raw
        assert legacy_journal.read_bytes() == journal_fixture
        assert not (profile / "impulse-journal.json").exists()

    with application(bundle, room / "restart", profile) as (port, _):
        assert bridge(port, "impulse:settings", OWNER) == configured
        assert_inactive(port)
        saved = bridge(port, "impulse:set-settings", OWNER, {
            "enabled": False, "tickSeconds": -1.0e308, "mayAct": True, "maySpeak": True,
            "budget": {"deliberationsPerHour": None, "actsPerHour": "invalid", "speechPerHour": 59.9},
            "gateModel": " fixture-model ",
        })
        assert saved == DEFAULTS | {
            "tickSeconds": 15,
            "gateModel": "fixture-model",
            "budget": {"deliberationsPerHour": 0, "actsPerHour": 4, "speechPerHour": 59},
            "mayAct": True,
            "maySpeak": True,
        }
        assert_inactive(port)

    with application(bundle, room / "restart-off", profile) as (port, _):
        assert bridge(port, "impulse:settings", OWNER) == saved
        assert_inactive(port)
        assert legacy_journal.read_bytes() == journal_fixture

    other = private_dir(room / "untrusted-entry-profile")
    sentinel = room / "do-not-read"
    put_private(sentinel, b"outside the profile")
    (other / "impulse-preferences.json").symlink_to(sentinel)
    with application(bundle, room / "untrusted-entry", other) as (port, _):
        bridge(port, "impulse:settings", OWNER, status=422)
        bridge(port, "impulse:set-settings", OWNER, DEFAULTS, status=422)
        assert_inactive(port)
        assert (other / "impulse-preferences.json").is_symlink() and sentinel.read_bytes() == b"outside the profile"


if __name__ == "__main__":
    parser = ArgumentParser(description=__doc__)
    parser.add_argument("--package", type=Path, required=True)
    args = parser.parse_args()
    with TemporaryDirectory(prefix="antimatter-impulse-preferences-") as directory:
        verify(args.package.resolve(strict=True), Path(directory))
    print("Standalone Impulse preferences persisted with native authority and stayed inactive through reload.")
