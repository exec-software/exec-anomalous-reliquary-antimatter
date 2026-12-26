"""Review a disposable v55-format journal with the standalone ELF app."""

from argparse import ArgumentParser
import json
from pathlib import Path
import stat
from tempfile import TemporaryDirectory

from agent_tasks import application
from elf_package import bridge
from impulse_preferences import DEFAULTS, INACTIVE
from movie_media import private_dir, put_private
from movie_workbench import OWNER


BASE_TIME = 1700000000000
FIRST_REASON = "Reviewed <b>literal text</b>."
FIRST_RAW = "Reviewed <b>literal text</b>.\u202e\u0085\n"
LONG_REASON = "A previously recorded reason. " + "🧪" * 280 + "END-OF-UNBOUNDED-TEXT"


def decision(id, at, action, reason, **extra):
    return {
        "id": id, "at": at, "impulses": [{"key": "external.fixture", "summary": "PRIVATE-IMPULSE", "weight": 1}],
        "drives": [{"id": "rest", "level": 0, "updatedAt": at}],
        "deliberated": True, "action": action, "reason": reason,
        "memory": {"store": "fixture", "ref": "PRIVATE-REF"}, "taskId": "PRIVATE-TASK", "tokens": 10,
    } | extra


def fixture():
    return {
        "version": 1,
        "drives": [{"id": "rest", "level": 0, "updatedAt": BASE_TIME}],
        "concerns": [{"id": "hidden", "text": "PRIVATE-CONCERN", "weight": 0.5, "createdAt": BASE_TIME,
                      "updatedAt": BASE_TIME, "visits": 2, "origin": "self"}],
        "lastContactAt": BASE_TIME,
        "journal": [
            decision("fixture-first", BASE_TIME + 100, "note", FIRST_RAW, intended="act"),
            decision("fixture-next", BASE_TIME + 50, "sleep", LONG_REASON),
            decision("bad-action", BASE_TIME + 20, "request", "Unrecognized"),
            decision("fixture-first", BASE_TIME + 10, "speak", "Duplicate identity"),
            decision("bad-date", 9000000000000000, "note", "Out of date range"),
            decision("bad-reason", BASE_TIME + 5, "note", "Incompatible \u0000 reason"),
            decision("fixture-last", BASE_TIME, "speak", "Previously sent a notification.", intended=False),
        ],
    }


def payload(data):
    return (json.dumps(data, ensure_ascii=False, indent=2) + "\n").encode()


def verify(bundle, room):
    profile = private_dir(room / "profile")
    journal = profile / "impulse.json"
    original = payload(fixture())

    with application(bundle, room / "before", profile) as (port, _):
        assert bridge(port, "impulse:journal", OWNER) == []
        assert not journal.exists()
        bridge(port, "impulse:journal", status=403)
        bridge(port, "impulse:journal", "f" * 48, 25, status=403)
        bridge(port, "impulse:journal", OWNER, 1, "unrecognized-path", status=400)
        put_private(journal, original)
        displayed = bridge(port, "impulse:journal", OWNER, 25)
        assert displayed[0] == {
            "id": "fixture-first", "at": BASE_TIME + 100, "action": "note",
            "reason": FIRST_REASON, "intended": "act",
        }, displayed[0]
        assert displayed[1]["id"] == "fixture-next" and displayed[1]["action"] == "sleep"
        assert displayed[1]["reason"].startswith("A previously recorded reason.")
        assert len(displayed[1]["reason"].encode("utf-16-le")) <= 1000 and "END-OF-UNBOUNDED-TEXT" not in displayed[1]["reason"]
        assert displayed[2] == {"id": "fixture-last", "at": BASE_TIME, "action": "speak",
                                "reason": "Previously sent a notification."}
        assert len(displayed) == 3 and all("PRIVATE-" not in json.dumps(row) for row in displayed)
        assert bridge(port, "impulse:journal", OWNER, 1) == displayed[:1]
        assert bridge(port, "impulse:journal", OWNER, 0) == []
        assert bridge(port, "impulse:journal", OWNER, -5) == []
        assert bridge(port, "impulse:journal", OWNER, 9999) == displayed
        assert bridge(port, "impulse:settings", OWNER) == DEFAULTS
        assert bridge(port, "impulse:state") == INACTIVE
        assert bridge(port, "impulse:counters") is None
        for route in ("impulse:tick", "impulse:forget"):
            bridge(port, route, status=501)
        assert journal.read_bytes() == original
        assert stat.S_IMODE(journal.stat().st_mode) == 0o600

    with application(bundle, room / "restart", profile) as (port, _):
        assert bridge(port, "impulse:journal", OWNER, 25) == displayed
        assert bridge(port, "impulse:state") == INACTIVE

        impulses = [{"key": "fixture", "summary": "試" * 240, "weight": 1}] * 16
        large_rows = [decision(f"large-{index}", BASE_TIME - index, "note", "Saved reason.", impulses=impulses)
                      for index in range(100)]
        large_body = payload(fixture() | {"journal": fixture()["journal"] + large_rows})
        assert 1024 * 1024 < len(large_body) < 4 * 1024 * 1024
        put_private(journal, large_body)
        assert bridge(port, "impulse:journal", OWNER, 3) == displayed
        assert journal.read_bytes() == large_body

        for body in (
            payload(fixture() | {"version": 2}),
            payload({"version": 1, "journal": {"reason": "Not an array"}}),
            payload({"version": 1, "journal": [fixture()["journal"][0]] * 501}),
            b'{"version":1,"journal":[{"id":"invalid-utf8","reason":"\xff"}]}',
            b" " * (4 * 1024 * 1024) + original,
        ):
            put_private(journal, body)
            assert bridge(port, "impulse:journal", OWNER, 25) == []
            assert journal.read_bytes() == body

        put_private(journal, original)
        journal.chmod(0o644)
        assert bridge(port, "impulse:journal", OWNER, 25) == []
        assert journal.read_bytes() == original and stat.S_IMODE(journal.stat().st_mode) == 0o644
        journal.chmod(0o400)
        assert bridge(port, "impulse:journal", OWNER, 25) == displayed
        assert stat.S_IMODE(journal.stat().st_mode) == 0o400

        outside = room / "outside-journal"
        journal.rename(outside)
        journal.hardlink_to(outside)
        assert bridge(port, "impulse:journal", OWNER, 25) == []
        journal.unlink()
        journal.symlink_to(outside)
        assert bridge(port, "impulse:journal", OWNER, 25) == []
        assert outside.read_bytes() == original and journal.is_symlink()
        assert bridge(port, "impulse:state") == INACTIVE
        assert not (profile / "impulse-preferences.json").exists()

        journal.unlink()
        put_private(journal, original)
        replacement = "a" * 48 if OWNER != "a" * 48 else "b" * 48
        put_private(room / "restart" / "exchange" / "window-authority", replacement.encode())
        bridge(port, "impulse:journal", OWNER, 25, status=403)
        assert bridge(port, "impulse:journal", replacement, 25) == displayed


if __name__ == "__main__":
    parser = ArgumentParser(description=__doc__)
    parser.add_argument("--package", type=Path, required=True)
    options = parser.parse_args()
    with TemporaryDirectory(prefix="antimatter-impulse-journal-") as directory:
        verify(options.package.resolve(strict=True), Path(directory))
    print("Trusted Impulse journal review preserved v55 bytes, projected safe historical text, and stayed inactive.")
