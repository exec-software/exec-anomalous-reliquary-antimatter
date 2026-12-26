"""Verify standalone Remote settings and redacted saved device records."""

from argparse import ArgumentParser
import fcntl
import json
from pathlib import Path
from socket import socket
from tempfile import TemporaryDirectory

from elf_package import bridge, packaged_server, private_env, unused_port
from movie_workbench import OWNER


def private(path, value):
    contents = (json.dumps(value) + "\n").encode()
    path.write_bytes(contents)
    path.chmod(0o600)
    return contents


def pairing_record():
    row = {"name": "Previous phone", "clientVersion": "0.55.0",
           "capabilities": ["chat", "approvals"], "maxAccess": "ask",
           "createdAt": 1750000000000, "lastSeenAt": 1750000010000, "revokedAt": None}
    return {"version": 1, "host": {"id": "fixture", "name": "Private host",
                                   "createdAt": 1750000000000, "secretCiphertext": "PRIVATE-HOST-SECRET"},
            "devices": [
                row | {"id": "ABCDEFGHIJKLMNOPQRSTUV", "tokenHash": "PRIVATE-DEVICE-HASH"},
                row | {"id": "abcdefghijklmnopqrstuv", "name": "Revoked phone", "revokedAt": 1750000020000,
                       "tokenHash": "PRIVATE-REVOKED-HASH", "unrecognized": "PRIVATE-DEVICE-DETAIL"},
            ]}


def verify(bundle, room, interfaces_fixture=None):
    state = room / "profile"
    state.mkdir(mode=0o700)
    exchange = room / "exchange"
    exchange.mkdir(mode=0o700)
    authority = exchange / "window-authority"
    authority.write_text(OWNER)
    authority.chmod(0o600)
    env = private_env(room / "environment") | {"ANTIMATTER_STATE_DIR": str(state), "ANTIMATTER_FOLDER_EXCHANGE": str(exchange)}
    if interfaces_fixture:
        env |= {"LD_PRELOAD": str(interfaces_fixture), "NIL_TEST_INTERFACE_MODE": "fixture"}
    directory = state / "remote"
    settings = directory / "settings.json"
    pairing = directory / "pairing.json"
    chosen = unused_port()

    def application():
        return packaged_server(bundle, room, env, use_fixture_exchange=True)

    def read(port):
        reply = bridge(port, "remote:state", OWNER)
        for member in ("hostAvailable", "enabled", "running"):
            assert reply[member] is False, reply
        for member in ("address", "endpoint", "certificatePin"):
            assert reply[member] is None, reply
        if interfaces_fixture:
            assert reply["interfacesAvailable"] is True
            assert reply["interfaces"] == [
                {"name": "ether0", "address": "198.51.100.8", "family": "IPv4", "internal": False},
                {"name": "vpn0", "address": "2001:db8::42", "family": "IPv6", "internal": False},
            ]
        else:
            assert isinstance(reply["interfacesAvailable"], bool)
            assert all(not row["internal"] and row["family"] in ("IPv4", "IPv6") for row in reply["interfaces"])
        return reply

    with application() as port:
        bridge(port, "remote:state", status=403)
        bridge(port, "remote:state", "_" * 48, status=403)
        bridge(port, "remote:configure", "_" * 48, {"port": chosen}, status=403)
        bridge(port, "remote:state", OWNER, "extra", status=400)
        initial = read(port)
        assert initial["port"] == 43128 and initial["keepAwake"] is False and initial["devices"] == []
        assert initial["savedAddress"] is None
        assert not directory.exists()
        for patch in ({"enabled": True}, {"address": "192.0.2.3"}, {"port": 0}, {"port": "44555"},
                      {"port": 43128.2}, {"keepAwake": None}, {"keepAwake": 1}, {}):
            bridge(port, "remote:configure", OWNER, patch, status=422)
            assert not directory.exists()
        for route in ("remote:pairing-offer", "remote:pairing-copy", "remote:pairing-cancel", "remote:device-revoke"):
            bridge(port, route, OWNER, status=501)
        bridge(port, "remote:configure", OWNER, {"port": chosen, "keepAwake": True})
        assert settings.stat().st_mode & 0o777 == 0o600
        assert directory.stat().st_mode & 0o777 == 0o700
        assert json.loads(settings.read_bytes()) == {"version": 1, "enabled": False, "address": None, "port": chosen, "keepAwake": True}

    old = json.loads(settings.read_bytes()) | {"enabled": True, "address": "198.51.100.8" if interfaces_fixture else "not-an-address"}
    private(settings, old)
    records = pairing_record()
    original_pairing = private(pairing, records)
    with application() as port:
        restored = read(port)
        assert restored["port"] == chosen and restored["keepAwake"] is True
        assert restored["error"] is None and len(restored["devices"]) == 2
        for row, source in zip(restored["devices"], records["devices"]):
            assert row == {key: source[key] for key in ("id", "name", "clientVersion", "capabilities", "maxAccess", "createdAt", "lastSeenAt", "revokedAt")}
        assert "PRIVATE-" not in json.dumps(restored) and "not-an-address" not in json.dumps(restored)
        assert restored["savedAddress"] == ("198.51.100.8" if interfaces_fixture else None)
        with socket() as local:
            local.bind(("127.0.0.1", chosen))
        with settings.open("rb") as locked:
            fcntl.flock(locked, fcntl.LOCK_EX)
            bridge(port, "remote:configure", OWNER, {"keepAwake": False}, status=422)
        assert json.loads(settings.read_bytes()) == old
        bridge(port, "remote:configure", OWNER, {"keepAwake": False})
        assert read(port)["keepAwake"] is False
        assert json.loads(settings.read_bytes()) == old | {"keepAwake": False}
        assert pairing.read_bytes() == original_pairing

        outside = room / "unrelated-pairing.json"
        private(outside, records)
        pairing.unlink()
        pairing.symlink_to(outside)
        rejected = read(port)
        assert rejected["devices"] == [] and rejected["error"] == "The saved Remote device records could not be read."
        assert outside.read_bytes() == original_pairing and pairing.is_symlink()
        pairing.unlink()
        private(pairing, records)
        pairing.chmod(0o644)
        assert read(port)["devices"] == []

        unrelated_settings = room / "unrelated-settings.json"
        before = private(unrelated_settings, old)
        settings.unlink()
        settings.symlink_to(unrelated_settings)
        bridge(port, "remote:state", OWNER, status=422)
        bridge(port, "remote:configure", OWNER, {"keepAwake": True}, status=422)
        assert unrelated_settings.read_bytes() == before and settings.is_symlink()

    if interfaces_fixture:
        settings.unlink()
        private(settings, old)
        pairing.chmod(0o600)
        for mode, available in (("empty", True), ("failure", False)):
            env["NIL_TEST_INTERFACE_MODE"] = mode
            with application() as port:
                reply = bridge(port, "remote:state", OWNER)
                assert reply["interfaces"] == [] and reply["interfacesAvailable"] is available
                assert reply["savedAddress"] is None and not reply["running"]
                assert reply["port"] == chosen and reply["devices"] == restored["devices"]


if __name__ == "__main__":
    parser = ArgumentParser(description=__doc__)
    parser.add_argument("--package", type=Path, required=True)
    parser.add_argument("--interfaces-fixture", type=Path)
    arguments = parser.parse_args()
    with TemporaryDirectory(prefix="antimatter-remote-settings-") as temporary:
        shim = arguments.interfaces_fixture.resolve(strict=True) if arguments.interfaces_fixture else None
        verify(arguments.package.resolve(strict=True), Path(temporary), shim)
    print("Standalone Remote saves private preferences and displays redacted records with hosting off.")
