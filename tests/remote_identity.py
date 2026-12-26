"""Verify Remote's private identity in a disposable Linux Secret Service."""
from argparse import ArgumentParser
from base64 import b64encode
from hashlib import sha256
import json
import os
from pathlib import Path
import re
import ssl
import subprocess
import sys
from tempfile import TemporaryDirectory
import time

from elf_package import HOST, bridge, packaged_server, private_env, request
from keyring import keyring_daemon
from movie_workbench import OWNER
from remote_settings import private


def prepare(port):
    started = bridge(port, "remote:prepare-identity", OWNER)
    assert set(started) == {"receipt"} and re.fullmatch("[a-f0-9]{32}", started["receipt"])
    return started["receipt"]


def finish(port, receipt, *, success=True):
    deadline = time.monotonic() + 8
    while time.monotonic() < deadline:
        status, raw = request(port, "POST", "/api/bridge",
                              body=json.dumps({"channel": "remote:poll-identity", "args": [OWNER, receipt]}),
                              headers={"Origin": f"http://{HOST}:{port}", "Content-Type": "application/json"})
        assert b"PEM" not in raw and b"PRIVATE KEY" not in raw and b"BEGIN CERTIFICATE" not in raw
        assert b"keyStorage" not in raw and b"remote-tls:" not in raw
        body = json.loads(raw)
        if status == 422:
            assert not success and not body["ok"], body
            return
        assert status == 200 and body["ok"], (status, body)
        if not body["result"]["pending"]:
            assert success
            identity = body["result"]["identity"]
            assert set(identity) == {"hostId", "name", "createdAt", "certificatePin"}
            return identity
        time.sleep(0.025)
    raise AssertionError("Remote identity request timed out")


def offline(port):
    state = bridge(port, "remote:state", OWNER)
    assert all(state[key] is False for key in ("enabled", "running")), state
    assert all(state[key] is None for key in ("address", "endpoint", "certificatePin")), state


def verified_publish(workspace, application):
    profile = workspace / "profile"
    tls_file = profile / "remote/tls.json"
    with application(profile) as port:
        offline(port)
        bridge(port, "remote:prepare-identity", status=403)
        bridge(port, "remote:prepare-identity", "_" * 48, status=403)
        bridge(port, "remote:prepare-identity", OWNER, "extra", status=400)
        bridge(port, "remote:poll-identity", OWNER, "unknown", status=422)
        assert not tls_file.parent.exists()
        receipt = prepare(port)
        bridge(port, "remote:poll-identity", "_" * 48, receipt, status=403)
        identity = finish(port, receipt)
        offline(port)
        assert re.fullmatch("[a-f0-9]{32}", identity["hostId"])
        assert identity["name"] == "Antimatter Remote"
        assert abs(identity["createdAt"] - time.time_ns() // 1_000_000) < 15000, identity
        assert tls_file.parent.stat().st_mode & 0o777 == 0o700
        assert tls_file.stat().st_mode & 0o777 == 0o600
        saved = tls_file.read_bytes()
        assert b"PRIVATE KEY" not in saved
        metadata = json.loads(saved)
        assert metadata == identity | {"version": 1, "keyStorage": "secret-service", "cert": metadata["cert"]}
        observed = "sha256/" + b64encode(sha256(ssl.PEM_cert_to_DER_cert(metadata["cert"])).digest()).decode()
        assert observed == identity["certificatePin"]
        assert finish(port, prepare(port)) == identity
        assert tls_file.read_bytes() == saved
    with application(profile) as port:
        receipt = prepare(port)
        assert finish(port, receipt) == identity
        assert tls_file.read_bytes() == saved
        offline(port)

        # A recorded result is scoped to the verified content and the original rooted directory.
        previous_directory = tls_file.parent.with_name("previous-remote")
        tls_file.parent.rename(previous_directory)
        tls_file.parent.mkdir(mode=0o700)
        private(tls_file, metadata)
        bridge(port, "remote:poll-identity", OWNER, receipt, status=422)
        finish(port, prepare(port), success=False)
        assert tls_file.read_bytes() != b"" and json.loads(tls_file.read_bytes()) == metadata
        tls_file.unlink()
        tls_file.parent.rmdir()
        previous_directory.rename(tls_file.parent)
        assert finish(port, prepare(port)) == identity

    # Another private profile cannot recover the key using copied public metadata.
    copied = workspace / "copied"
    copy_file = copied / "remote/tls.json"
    copied.mkdir(mode=0o700)
    copy_file.parent.mkdir(mode=0o700)
    copied_bytes = private(copy_file, metadata)
    with application(copied) as port:
        finish(port, prepare(port), success=False)
        assert copy_file.read_bytes() == copied_bytes
        offline(port)

    with application(profile) as port:
        bad_pin = private(tls_file, metadata | {"certificatePin": "sha256/incorrect"})
        bridge(port, "remote:prepare-identity", OWNER, status=422)
        assert tls_file.read_bytes() == bad_pin
        legacy = private(tls_file, {"version": 1, "certificatePin": observed, "cert": metadata["cert"],
                                    "keyCipher": "fixture-electron-sealed-key"})
        bridge(port, "remote:prepare-identity", OWNER, status=422)
        assert tls_file.read_bytes() == legacy
        original = private(tls_file, metadata)
        tls_file.chmod(0o644)
        bridge(port, "remote:prepare-identity", OWNER, status=422)
        assert tls_file.read_bytes() == original and tls_file.stat().st_mode & 0o777 == 0o644
        tls_file.unlink()
        tls_file.symlink_to(copy_file)
        bridge(port, "remote:prepare-identity", OWNER, status=422)
        assert tls_file.is_symlink() and copy_file.read_bytes() == copied_bytes
        offline(port)


def verify(bundle, workspace):
    exchange = workspace / "exchange"
    exchange.mkdir(mode=0o700)
    authority = exchange / "window-authority"
    authority.write_text(OWNER)
    authority.chmod(0o600)
    environment = private_env(workspace / "application-env") | {
        "ANTIMATTER_FOLDER_EXCHANGE": str(exchange), "DBUS_SESSION_BUS_ADDRESS": os.environ["DBUS_SESSION_BUS_ADDRESS"],
    }

    def application(profile, keyring="on", bus=None):
        profile.mkdir(mode=0o700, exist_ok=True)
        env = environment | {"ANTIMATTER_STATE_DIR": str(profile), "ANTIMATTER_KEYRING": keyring}
        if bus:
            env["DBUS_SESSION_BUS_ADDRESS"] = bus
        return packaged_server(bundle, workspace, env, use_fixture_exchange=True)

    disabled = workspace / "disabled"
    with application(disabled, "off") as port:
        bridge(port, "remote:prepare-identity", OWNER, status=422)
        offline(port)
        assert not (disabled / "remote").exists()
    unavailable = workspace / "unavailable"
    with application(unavailable, bus=f"unix:path={workspace / 'missing-bus'}") as port:
        finish(port, prepare(port), success=False)
        offline(port)
        assert not (unavailable / "remote").exists()
    with keyring_daemon():
        verified_publish(workspace, application)


def main():
    parser = ArgumentParser(description=__doc__)
    parser.add_argument("--package", required=True, type=Path)
    parser.add_argument("--isolated", type=Path)
    args = parser.parse_args()
    bundle = args.package.resolve()
    if args.isolated:
        assert Path(os.environ["XDG_DATA_HOME"]).is_relative_to(args.isolated)
        verify(bundle, args.isolated)
        return
    with TemporaryDirectory(prefix="antimatter-remote-identity-") as temporary:
        workspace = Path(temporary)
        subprocess.run(["dbus-run-session", "--", sys.executable, str(Path(__file__).resolve()), "--package", str(bundle),
                        "--isolated", str(workspace)], env=private_env(workspace / "keyring-env"), check=True, timeout=90)
    print("Remote remains Off. Private identity preparation, verified reopen, replacement, and legacy rejection passed.")


if __name__ == "__main__":
    main()
