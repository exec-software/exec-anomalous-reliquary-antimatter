#!/usr/bin/env python3
"""Verify explicit v55 Prompt Studio migration in a disposable native profile."""

from argparse import ArgumentParser
from hashlib import sha256
import json
from pathlib import Path
from tempfile import TemporaryDirectory
from time import monotonic

from elf_package import HOST, bridge, packaged_server, private_env, request
from movie_media import private_dir, put_private
from movie_workbench import OWNER

FIRST = "0f7cd521-5a25-7750-9084-235650352000"
SECOND = "0f7cd521-5a25-7750-9084-235650352001"
IGNORED = "synthetic non-prompt field"


def prompt(id, title, body, updated=1730000000200):
    return {"id": id, "title": title, "body": body,
            "variables": {"name": "A café", "second value": "two\nlines"},
            "createdAt": 1729999999999, "updatedAt": updated}


def source_file(path, rows, *, revision=41, version=1):
    text = json.dumps({"version": version, "revision": revision, "entries": rows, "notPromptData": IGNORED},
                      ensure_ascii=False, indent=2)
    path.write_text(text + "\n", encoding="utf-8")
    path.chmod(0o600)


def acknowledge(exchange, receipt, path):
    put_private(exchange / "folder-reply", json.dumps({
        "id": receipt, "kind": "file", "path": str(path) if path is not None else None, "error": "",
    }).encode())


def refusal(app, operation, *args, expected=422):
    status, raw = request(app, "POST", "/api/bridge", headers={
        "Origin": f"http://{HOST}:{app}", "Content-Type": "application/json",
    }, body=json.dumps({"channel": "prompt-library:import-" + operation, "args": args}))
    payload = json.loads(raw)
    assert status == expected and not payload["ok"], (status, payload)
    return payload["error"]


def picked(app, exchange, path, *, expected=200):
    receipt = bridge(app, "prompt-library:import-choose", OWNER)
    assert bridge(app, "prompt-library:import-poll", OWNER, receipt) == {"done": False}
    acknowledge(exchange, receipt, path)
    if expected != 200:
        return refusal(app, "poll", OWNER, receipt, expected=expected)
    return bridge(app, "prompt-library:import-poll", OWNER, receipt)


def verify(package, room):
    profile = private_dir(room / "isolated Next profile")
    exchange = private_dir(room / "isolated native chooser")
    sources = private_dir(room / "synthetic legacy files")
    legacy = sources / "prompt-library.json"
    current = profile / "prompt-library.json"
    put_private(exchange / "window-authority", OWNER.encode())
    base = {"ANTIMATTER_STATE_DIR": str(profile), "ANTIMATTER_FOLDER_EXCHANGE": str(exchange),
            "ANTIMATTER_KEYRING": "off"}
    authored = prompt(FIRST, "Plan a migration", "Review {{name}} and {{second value}}.\nKeep the literal text.  ")
    later = prompt(SECOND, "Second example", "A different saved draft.", 1730000001300)
    with packaged_server(package, room, private_env(room / "initial runtime") | base, use_fixture_exchange=True) as app:
        for verb, args in (("choose", []), ("poll", []), ("commit", [OWNER, "unreviewed", [FIRST]])):
            bridge(app, "prompt-library:import-" + verb, *args, status=403 if verb != "commit" else 422)
        bridge(app, "prompt-library:import-choose", OWNER, str(legacy), status=403)
        assert picked(app, exchange, None) == {"done": True, "preview": None} and not current.exists()
        source_file(legacy, [authored | {"credential": IGNORED}, later])
        old_bytes = legacy.read_bytes()
        staged = picked(app, exchange, legacy)["preview"]
        assert staged["rows"] == [{"id": FIRST, "title": authored["title"], "alreadyPresent": False},
                                  {"id": SECOND, "title": later["title"], "alreadyPresent": False}]
        assert staged["availableSlots"] == 200 and staged["invalid"] == 0
        assert authored["body"] not in json.dumps(staged) and IGNORED not in json.dumps(staged)
        assert legacy.read_bytes() == old_bytes and not current.exists()
        bridge(app, "workspace:poll-file", staged["receipt"], OWNER, status=422)
        bridge(app, "prompt-library:import-commit", "x" * 48, staged["receipt"], [FIRST], status=403)
        bridge(app, "prompt-library:import-commit", OWNER, staged["receipt"], ["123"], status=422)
        bridge(app, "prompt-library:import-commit", OWNER, staged["receipt"], [FIRST, FIRST], status=422)
        assert not current.exists()
        bridge(app, "prompt-library:import-discard", OWNER, staged["receipt"])
        bridge(app, "prompt-library:import-commit", OWNER, staged["receipt"], [FIRST], status=422)

        staged = picked(app, exchange, legacy)["preview"]
        source_file(legacy, [authored | {"body": "Replacement after the review"}])
        changed_digest = sha256(legacy.read_bytes()).hexdigest()
        result = bridge(app, "prompt-library:import-commit", OWNER, staged["receipt"], [FIRST])
        assert result == {"library": {"revision": 1, "entries": [authored]}, "imported": 1, "alreadyPresent": 0}
        assert current.stat().st_mode & 0o777 == 0o600
        assert sha256(legacy.read_bytes()).hexdigest() == changed_digest
        assert IGNORED not in current.read_text()
        bridge(app, "prompt-library:import-commit", OWNER, staged["receipt"], [FIRST], status=422)

        current_library = bridge(app, "prompt-library:save", {"id": FIRST, "title": "Current edited copy", "body": "Keep this later edit."})
        first = current_library["entries"][0]
        assert first["createdAt"] == authored["createdAt"]
        bad_variables = prompt("0f7cd521-5a25-7750-9084-235650352003", "Invalid variables", "Bad") | {"variables": ["bad"]}
        source_file(legacy, [authored, later | {"unrelated": IGNORED}, later, bad_variables, {"id": "../forged"}])
        saved_sha = sha256(legacy.read_bytes()).hexdigest()
        staged = picked(app, exchange, legacy)["preview"]
        assert [row["alreadyPresent"] for row in staged["rows"]] == [True, False] and staged["invalid"] == 3
        ordinary = bridge(app, "prompt-library:save", {"title": "Saved while reviewing", "body": "Preserve new work."})
        concurrent = ordinary["entries"][0]
        result = bridge(app, "prompt-library:import-commit", OWNER, staged["receipt"], [SECOND, FIRST])
        combined = {"revision": ordinary["revision"] + 1, "entries": [concurrent, first, later]}
        assert result == {"library": combined, "imported": 1, "alreadyPresent": 1}
        assert sha256(legacy.read_bytes()).hexdigest() == saved_sha
        stored = current.read_bytes()
        staged = picked(app, exchange, legacy)["preview"]
        assert all(row["alreadyPresent"] for row in staged["rows"])
        repeated = bridge(app, "prompt-library:import-commit", OWNER, staged["receipt"], [FIRST, SECOND])
        assert repeated == {"library": combined, "imported": 0, "alreadyPresent": 2}
        assert current.read_bytes() == stored

        source_file(legacy, [later], version=2)
        assert "version 1" in picked(app, exchange, legacy, expected=422)
        legacy.write_text("{", encoding="utf-8")
        assert "prompt-library.json" in picked(app, exchange, legacy, expected=422)
        alias = sources / "selected link.json"
        alias.symlink_to(legacy)
        assert "regular v55" in picked(app, exchange, alias, expected=422)
        legacy.write_bytes(b"0" * (8 * 1024 * 1024 + 1))
        assert "8 MiB" in picked(app, exchange, legacy, expected=422)
        large_rows = [prompt(f"184a7200-c250-4172-8050-{index:012x}", f"Large {index}", "a" * 65536)
                      for index in range(18)]
        source_file(legacy, large_rows)
        started = monotonic()
        staged = picked(app, exchange, legacy)["preview"]
        print(f"Reviewed {legacy.stat().st_size:,} bytes in {monotonic() - started:.2f}s.")
        assert len(staged["rows"]) == len(large_rows)
        ids = [row["id"] for row in staged["rows"]]
        assert "1 MiB" in refusal(app, "commit", OWNER, staged["receipt"], ids)
        assert current.read_bytes() == stored
        result = bridge(app, "prompt-library:import-commit", OWNER, staged["receipt"], ids[:1])
        assert result["imported"] == 1 and result["library"]["entries"][-1] == large_rows[0]
        combined = result["library"]

    with packaged_server(package, room, private_env(room / "restarted runtime") | base, use_fixture_exchange=True) as app:
        assert bridge(app, "prompt-library:get") == combined
        assert current.stat().st_mode & 0o777 == 0o600


if __name__ == "__main__":
    parser = ArgumentParser(description=__doc__)
    parser.add_argument("--package", type=Path, required=True)
    args = parser.parse_args()
    with TemporaryDirectory(prefix="antimatter-prompt-import-") as directory:
        verify(args.package.resolve(strict=True), Path(directory))
    print("Explicit v55 Prompt Studio import passed chooser authority, selection, literal content, no-clobber merge, bounds and restart.")
