#!/usr/bin/env python3
"""Exercise the native Engine Profiles catalog with a disposable direct engine."""

from argparse import ArgumentParser
from hashlib import sha256
import json
from pathlib import Path
import stat
from tempfile import TemporaryDirectory

from elf_package import packaged_server
from runtime_profile_capture import OWNER
from runtime_profiles_apply import add_source, apply_fixture, profiles, receipt_state


def manage(app, row, action, revision, patch=None, *, owner=OWNER, status=200):
    return profiles(app, "manage", row, action, patch, revision, owner, status=status)


def verify(args, scratch):
    with apply_fixture(args, scratch) as (env, bundle, port, fragment, drop, override, config, profile):
        original = fragment.read_bytes(), drop.read_bytes()
        initial_manager = json.loads(config.read_bytes())
        with packaged_server(bundle, scratch, env, use_fixture_exchange=True) as app:
            add_source(app, port)
            captured = profiles(app, "capture", OWNER)
            baseline, orchestration = [row["id"] for row in captured["profiles"]]
            capture_file, = (profile / "engine-profile-captures").glob("*.json")
            immutable = capture_file.read_bytes()

            # Seed the exact previous standby allocation document without a catalog.
            directory = profile / "engine-profile-settings"
            directory.mkdir(mode=0o700)
            previous = directory / capture_file.name
            previous.write_text(json.dumps({
                "version": 1, "captureSha": sha256(immutable).hexdigest(), "profileId": orchestration,
                "updatedAt": json.loads(immutable)["capturedAt"] + 1, "contextTokens": 8192, "parallel": 4,
            }))
            previous.chmod(0o600)

            old = profiles(app, "state", OWNER)
            first_revision = old["profileRevision"]
            assert old["profiles"][1]["contextTokens"] == 8192 and old["profiles"][1]["parallel"] == 4
            manage(app, baseline, "copy", first_revision, owner="f" * 48, status=403)
            manage(app, baseline, "remove", first_revision, status=422)
            manage(app, baseline, "update", first_revision, {"name": "Changed original"}, status=422)
            manage(app, baseline, "unknown", first_revision, status=422)
            assert json.loads(previous.read_text())["version"] == 1

            copied = manage(app, baseline, "copy", first_revision)
            saved_copy = copied["profiles"][-1]
            identity = saved_copy["id"]
            assert identity not in {baseline, orchestration}
            assert (saved_copy["name"], saved_copy["contextTokens"], saved_copy["parallel"], saved_copy["baseline"]) == (
                "Straight shot copy", 65536, 1, False,
            )
            catalog = json.loads(previous.read_text())
            assert catalog["version"] == 2 and catalog["profiles"][0]["id"] == orchestration
            assert stat.S_IMODE(previous.stat().st_mode) == 0o600
            assert stat.S_IMODE(directory.stat().st_mode) == 0o700
            revision = copied["profileRevision"]
            assert revision != first_revision
            manage(app, identity, "remove", first_revision, status=422)
            for label in ("", "x" * 101, "🙂" * 51, "label\nwith control"):
                manage(app, identity, "update", revision, {"name": label}, status=422)

            label = "Café compact"
            edited = manage(app, identity, "update", revision, {"name": f"  {label}  "})
            assert edited["profiles"][-1]["name"] == label and edited["profiles"][-1]["contextTokens"] == 65536
            wanted = {"contextTokens": 24576, "parallel": 3}
            edited = manage(app, identity, "update", edited["profileRevision"], wanted)
            assert edited["profiles"][-1]["name"] == label
            assert json.loads(config.read_bytes()) == initial_manager and not override.exists()
            assert capture_file.read_bytes() == immutable and not (scratch / "restarts").exists()

            plan = profiles(app, "preview-apply", identity, OWNER)
            assert plan["profileName"] == label and plan["expected"] == wanted, plan
            changed = manage(app, orchestration, "copy", edited["profileRevision"])
            extra = changed["profiles"][-1]["id"]
            profiles(app, "confirm-apply", identity, plan["confirmation"], OWNER, status=422)
            assert not override.exists() and not (scratch / "restarts").exists()

            plan = profiles(app, "preview-apply", identity, OWNER)
            applied = profiles(app, "confirm-apply", identity, plan["confirmation"], OWNER)
            assert applied["activeProfileId"] == identity and applied["actual"] == wanted
            receipt = receipt_state(profile)
            assert receipt["profileId"] == identity and receipt["profileName"] == label
            assert len((scratch / "restarts").read_text().splitlines()) == 1
            applied_bytes = override.read_bytes()
            applied_manager = json.loads(config.read_bytes())
            for protected in (baseline, identity):
                manage(app, protected, "update", applied["profileRevision"], {"name": "Changed active"}, status=422)
                manage(app, protected, "remove", applied["profileRevision"], status=422)

            active_copy = manage(app, identity, "copy", applied["profileRevision"])
            assert active_copy["profiles"][-1]["name"] == f"{label} copy"
            assert active_copy["profiles"][-1]["parallel"] == 3
            assert active_copy["activeProfileId"] == identity
            revision = active_copy["profileRevision"]
            after_delete = manage(app, extra, "remove", revision)
            assert extra not in {row["id"] for row in after_delete["profiles"]}
            alternate = profiles(app, "preview-apply", orchestration, OWNER)
            assert alternate["mode"] == "apply" and not alternate["rollback"]["dropInWasAbsent"]
            assert override.read_bytes() == applied_bytes and receipt_state(profile) == receipt
            assert json.loads(config.read_bytes()) == applied_manager

        with packaged_server(bundle, scratch, env, use_fixture_exchange=True) as app:
            reopened = profiles(app, "state", OWNER)
            assert reopened["activeProfileId"] == identity and reopened["actual"] == wanted
            assert extra not in {row["id"] for row in reopened["profiles"]}
            plan = profiles(app, "preview-apply", baseline, OWNER)
            restored = profiles(app, "confirm-apply", baseline, plan["confirmation"], OWNER)
            assert restored["activeProfileId"] == baseline and restored["actual"] == {
                "contextTokens": 65536, "parallel": 1,
            }
            removed = manage(app, identity, "remove", restored["profileRevision"])
            assert identity not in {row["id"] for row in removed["profiles"]}
            profiles(app, "preview-apply", identity, OWNER, status=422)
            assert not override.exists() and len((scratch / "restarts").read_text().splitlines()) == 2
            assert (fragment.read_bytes(), drop.read_bytes()) == original and capture_file.read_bytes() == immutable

            packed = json.loads(previous.read_text())
            template = packed["profiles"][0]
            packed["profiles"] = [template | {"id": f"{idx:032x}", "name": f"Fixture profile {idx}"} for idx in range(1, 24)]
            previous.write_text(json.dumps(packed))
            maximum = profiles(app, "state", OWNER)
            assert len(maximum["profiles"]) == 24
            manage(app, baseline, "copy", maximum["profileRevision"], status=422)
            assert json.loads(previous.read_text()) == packed


if __name__ == "__main__":
    parser = ArgumentParser(description=__doc__)
    for name in ("package", "compiler", "stdlib", "web"):
        parser.add_argument(f"--{name}", required=True, type=lambda path: Path(path).resolve())
    with TemporaryDirectory(prefix="am-engine-profile-lifecycle-") as folder:
        verify(parser.parse_args(), Path(folder))
    print("Verified native profile copies, renames and deletions, caller and generation checks, legacy catalog upgrade, live copied-profile Apply and exact Restore.")
