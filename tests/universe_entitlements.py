#!/usr/bin/env python3
"""Exercise the trusted Universe bridge and isolated synthetic Ed25519 licences."""

from argparse import ArgumentParser
from base64 import b64encode
from pathlib import Path
from tempfile import TemporaryDirectory
import json
import shutil
import stat
import subprocess

from agent_tasks import application
from elf_package import bridge, request
from movie_media import private_dir, put_private
from movie_workbench import OWNER

ROOT = Path(__file__).resolve().parents[1]
OTHER_OWNER = "f" * 48
UNKNOWN = "This licence could not be verified. Ask whoever issued it for a fresh copy."


def rejected(port, channel, *args, status, reason=None):
    actual, raw = request(port, "POST", "/api/bridge", body=json.dumps({"channel": channel, "args": args}),
                          headers={"Origin": f"http://127.0.0.1:{port}", "Content-Type": "application/json"})
    payload = json.loads(raw)
    assert actual == status and not payload["ok"], (actual, payload)
    if reason is not None:
        assert reason in json.dumps(payload), payload


def expansion(profile, id, kind="included", version="1.2", *, claimed=None):
    folder = profile / "universes/expansions" / id
    folder.mkdir(parents=True, exist_ok=True)
    parent = {"version": 1, "id": claimed or id, "name": "An offline expansion", "entitlement": kind, "release": version,
              "panels": [{"id": "unknown", "kind": "proprietary-code"},
                         {"id": "work", "kind": "viewer", "open": False, "region": "main", "title": "Work"}],
              "stages": [{"id": "draft", "panels": ["work", "missing"], "name": "Draft"}],
              "generators": ["image", "image"], "unknownSecret": "The bridge does not project unknown fields."}
    put_private(folder / "universe.json", json.dumps(parent).encode())
    return folder


def profile_fixture(profile, outside):
    private_dir(profile / "universes")
    expansion(profile, "free-universe")
    expansion(profile, "paid-universe", "licensed")
    expansion(profile, "code", "included")
    expansion(profile, "mismatch", claimed="other")
    private_dir(outside)
    outside_manifest = {"id": "linked", "panels": [{"id": "work", "kind": "viewer"}]}
    put_private(outside / "universe.json", json.dumps(outside_manifest).encode())
    target = profile / "universes/expansions"
    (target / "linked").symlink_to(outside, target_is_directory=True)
    private_dir(target / "link-file")
    (target / "link-file/universe.json").symlink_to(outside / "universe.json")


def read_registry(port):
    result = bridge(port, "universes:expansions", OWNER)
    assert {row["manifest"]["id"] for row in result} == {"free-universe", "paid-universe"}, result
    return {row["manifest"]["id"]: row for row in result}


def issue(directory, target="paid-universe", expires="2099-11-08T09:30:00.000Z", through="1.2.0"):
    issued = "2024-12-02T00:00:00.000Z"
    holder = "Zoë 研究 🚀"
    canonical = ["antimatter-universe-licence", 1, target, holder, "studio", issued, expires, 25, through, "fixture-signer"]
    document = directory / "canonical.json"
    document.write_text(json.dumps(canonical, ensure_ascii=False, separators=(",", ":")), encoding="utf-8")
    result = subprocess.run(
        ["openssl", "pkeyutl", "-sign", "-rawin", "-inkey", directory / "fixture.pem", "-in", document],
        capture_output=True, check=True, timeout=10,
    )
    return {"version": 1, "universeId": target, "holder": holder, "edition": "studio", "issuedAt": issued[:-5] + "Z",
            "expiresAt": expires, "seats": 25, "throughRelease": through, "keyId": "fixture-signer",
            "signature": b64encode(result.stdout).decode()}


def fixture_package(package, directory, compiler, stdlib, web, raw_key):
    patched = directory / "bundle"
    shutil.copytree(package, patched)
    backend = directory / "backend"
    shutil.copytree(ROOT / "backend", backend)
    verifier = backend / "antimatter/universe_entitlements.matrix"
    source = verifier.read_text()
    marker = "constant signing-keys as array of Universe-signing-key is []"
    assert source.count(marker) == 1
    trusted = f'[build Universe-signing-key with id being "fixture-signer", base64-raw-key being "{raw_key}"]'
    verifier.write_text(source.replace(marker, "constant signing-keys as array of Universe-signing-key is " + trusted))
    subprocess.run([compiler, "--quiet", "--emit-binary-nil", "--no-bundle", "-I", stdlib, "-I", web / "src", "-I", backend,
                    "-o", patched / "share/antimatter/server.nil", backend / "main.matrix"], check=True, timeout=90)
    return patched


def exercise(stock, fixture, root, grant):
    production = private_dir(root / "production-profile")
    profile_fixture(production, root / "stock-outside")
    with application(stock, root / "stock", production) as (port, _):
        rejected(port, "universes:expansions", status=403)
        rejected(port, "universes:expansions", OTHER_OWNER, status=403)
        rows = read_registry(port)
        assert rows["free-universe"]["entitlement"]["reason"] == "Included with this release."
        assert rows["paid-universe"]["entitlement"]["state"] == "absent"
        assert rows["paid-universe"]["root"] == str(production / "universes/expansions/paid-universe")
        public = rows["paid-universe"]["manifest"]
        assert public["panels"] == [{"id": "work", "kind": "viewer", "title": "Work", "region": "main", "open": False}]
        assert public["stages"] == [{"id": "draft", "name": "Draft", "intent": "", "panels": ["work"]}]
        assert public["generators"] == ["image"]
        assert "unknownSecret" not in public
        rejected(port, "universes:installLicence", OTHER_OWNER, json.dumps(grant), status=403)
        rejected(port, "universes:installLicence", OWNER, "{not json", status=422, reason="does not look like a licence file")
        rejected(port, "universes:installLicence", OWNER, json.dumps(grant), status=422, reason=UNKNOWN)
        rejected(port, "universes:installLicence", OWNER, json.dumps(issue(root, "free-universe")), status=422, reason=UNKNOWN)
        assert not (production / "universes/licences").exists()
        code = bridge(port, "universes:removeLicence", OWNER, "code")
        assert code == {"universeId": "code", "state": "granted", "reason": "Part of Antimatter.", "grant": None, "daysRemaining": None}
        rejected(port, "universes:expansionLayout", OWNER, "paid-universe", {"open": {"work": True}}, status=422,
                 reason="No licence is installed")
        free = bridge(port, "universes:expansionLayout", OWNER, "free-universe", {"open": {"work": True}})
        assert free["open"] == {"work": True}

    profile = private_dir(root / "trusted-profile")
    profile_fixture(profile, root / "trusted-outside")
    grant_file = profile / "universes/licences/paid-universe.json"
    layout_file = profile / "universes/layouts/paid-universe.json"
    with application(fixture, root / "valid", profile) as (port, _):
        issue_reply = bridge(port, "universes:installLicence", OWNER, json.dumps(grant))
        assert issue_reply["state"] == "granted" and issue_reply["grant"]["holder"] == grant["holder"], issue_reply
        assert issue_reply["grant"]["issuedAt"] == "2024-12-02T00:00:00.000Z" and issue_reply["daysRemaining"] > 0
        assert stat.S_IMODE(grant_file.stat().st_mode) == 0o600
        original = grant_file.read_bytes()
        rejected(port, "universes:installLicence", OWNER, json.dumps(grant | {"holder": "Other"}), status=422, reason=UNKNOWN)
        assert grant_file.read_bytes() == original
        rejected(port, "universes:installLicence", OWNER, json.dumps(issue(root, "not-installed")), status=422, reason="which is not installed")
        bridge(port, "universes:expansionLayout", OWNER, "paid-universe", {"open": {"work": True}, "stageId": "draft"})
        changed = bridge(port, "universes:expansionLayout", OWNER, "paid-universe", {"regions": {"work": "right"}})
        assert changed["open"] == {"work": True} and changed["regions"] == {"work": "right"} and changed["stageId"] == "draft"
        layout_before = layout_file.read_bytes()
        expansion(profile, "paid-universe", "licensed", "1.3")
        incompatible = read_registry(port)["paid-universe"]["entitlement"]
        assert incompatible["state"] == "invalid" and "covers releases up to 1.2.0" in incompatible["reason"], incompatible
        rejected(port, "universes:expansionLayout", OWNER, "paid-universe", {"open": {"work": False}}, status=422,
                 reason="covers releases up to 1.2.0")
        assert layout_file.read_bytes() == layout_before
        expansion(profile, "paid-universe", "licensed")

    with application(fixture, root / "restarted", profile) as (port, _):
        assert read_registry(port)["paid-universe"]["entitlement"]["state"] == "granted"
        expired = issue(root, expires="2020-01-02T00:00:00.000Z")
        cut = bridge(port, "universes:installLicence", OWNER, json.dumps(expired))
        assert cut["state"] == "expired" and cut["daysRemaining"] == 0 and cut["reason"] == "This licence ended on 2020-01-02."
        assert layout_file.read_bytes() == layout_before
        removed = bridge(port, "universes:removeLicence", OWNER, "paid-universe")
        assert removed["state"] == "absent" and not grant_file.exists() and layout_file.read_bytes() == layout_before
        outside = profile / "different-private.json"
        put_private(outside, b'{"sentinel":"preserve"}')
        grant_file.symlink_to(outside)
        rejected(port, "universes:removeLicence", OWNER, "paid-universe", status=422, reason="private Universe record")
        assert grant_file.is_symlink() and outside.read_bytes() == b'{"sentinel":"preserve"}'


if __name__ == "__main__":
    parser = ArgumentParser(description=__doc__)
    for name in ("package", "compiler", "stdlib", "web"):
        parser.add_argument(f"--{name}", required=True, type=lambda value: Path(value).resolve(strict=True))
    options = parser.parse_args()
    with TemporaryDirectory(prefix="antimatter-universe-entitlement-") as folder:
        root = Path(folder)
        key = root / "fixture.pem"
        subprocess.run(["openssl", "genpkey", "-algorithm", "Ed25519", "-out", key], check=True, capture_output=True, timeout=10)
        pem = subprocess.run(["openssl", "pkey", "-in", key, "-pubout", "-outform", "DER"],
                             check=True, capture_output=True, timeout=10).stdout
        assert pem[:12] == bytes.fromhex("302a300506032b6570032100") and len(pem) == 44
        raw_key = b64encode(pem[12:]).decode()
        fixture = fixture_package(options.package, root, options.compiler, options.stdlib, options.web, raw_key)
        exercise(options.package, fixture, root, issue(root))
    print("Verified confined expansions, empty production trust, signed private grants, expiry, release limits and persistence.")
