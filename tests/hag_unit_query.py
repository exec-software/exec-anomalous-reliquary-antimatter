#!/usr/bin/env python3
"""Exercise a D-Bus unit query against a private, synthetic manager peer."""

from argparse import ArgumentParser
import os
from pathlib import Path
import select
import struct
import subprocess
from tempfile import TemporaryDirectory

from elf_package import private_env
from hag_service_resources import synthetic_service_host
from hag_session import socket_fixture, synthetic_user_manager


ROOT = Path(__file__).resolve().parents[1]
MANAGER = "/org/freedesktop/systemd1"
UNIT = "antimatter-hag-0123456789abcdef0123456789abcdef.service"
UNIT_PATH = MANAGER + "/unit/antimatter_2dhag_2d0123456789abcdef0123456789abcdef_2eservice"
GUID = b"abcdef0123456789abcdef0123456789"
INVALID = "Invalid or unsupported D-Bus message."
WRONG_SERIAL = "D-Bus reply serial did not match the request."
WRONG_UNIT = "The HAG unit name or object path was invalid."
AUTH_REJECTED = "The D-Bus peer did not accept EXTERNAL authentication."


def wire_string(value, order):
    payload = value.encode("utf-8")
    return struct.pack(order + "I", len(payload)) + payload + b"\0"


def message(kind, fields, body, *, serial=1, order="<"):
    encoded = bytearray()
    for code, signature, field in fields:
        encoded.extend(b"\0" * (-len(encoded) % 8))
        encoded.extend(bytes((code, 1, ord(signature), 0)))
        if signature == "u":
            encoded.extend(struct.pack(order + "I", field))
        elif signature == "g":
            encoded.extend(bytes((len(field),)) + field.encode() + b"\0")
        else:
            encoded.extend(wire_string(field, order))
    prefix = struct.pack(order + "4BIII", ord("l" if order == "<" else "B"), kind, 0, 1, len(body), serial, len(encoded))
    header = prefix + encoded
    return header + b"\0" * (-len(header) % 8) + body


REQUEST = message(1, [(1, "o", MANAGER), (2, "s", "org.freedesktop.systemd1.Manager"), (3, "s", "GetUnit"), (8, "g", "s")],
                  wire_string(UNIT, "<"))


def recv_exact(connection, count):
    data = bytearray()
    while len(data) < count:
        chunk = connection.recv(count - len(data))
        assert chunk, (data, count)
        data.extend(chunk)
    return bytes(data)


def accept(listener):
    connection, _ = listener.accept()
    connection.settimeout(4)
    return connection


def answer(listener, endpoint, mode):
    # Both checks of the admission receipt are independent metadata probes.
    for _ in range(2):
        with accept(listener) as connection:
            assert connection.recv(1) == b""
    if mode == "invalid-unit-name":
        return WRONG_UNIT
    with accept(listener) as connection:
        if mode == "cancel":
            assert connection.recv(1) == b""
            return "The HAG unit query was cancelled."
        expected = b"\0AUTH EXTERNAL " + str(os.geteuid()).encode().hex().encode() + b"\r\n"
        assert recv_exact(connection, len(expected)) == expected
        if mode == "auth-rejected":
            connection.sendall(b"REJECTED EXTERNAL\r\n")
            assert connection.recv(1) == b""
            return AUTH_REJECTED
        if mode == "timeout":
            assert connection.recv(1) == b""
            return "The verified HAG user manager timed out."
        for chunk in (b"O", b"K " + GUID[:5], GUID[5:] + b"\r", b"\n"):
            connection.sendall(chunk)
        begin = recv_exact(connection, 7)
        assert begin == b"BEGIN\r\n", begin
        request = recv_exact(connection, len(REQUEST))
        assert request == REQUEST, (request.hex(), REQUEST.hex())
        order = ">" if mode == "big-endian" else "<"
        expected = UNIT_PATH
        if mode in ("missing", "denied"):
            error = "org.freedesktop.systemd1.NoSuchUnit" if mode == "missing" else "org.freedesktop.DBus.Error.AccessDenied"
            response = message(3, [(4, "s", error), (5, "u", 1), (8, "g", "s")],
                               wire_string("Synthetic error.", order), order=order)
            expected = "missing" if mode == "missing" else "The verified HAG user manager rejected the unit query."
        elif mode == "oversize":
            response = struct.pack("<4BIII", ord("l"), 2, 0, 1, 65537, 9, 0)
            expected = INVALID
        else:
            path = UNIT_PATH
            serial = 1
            if mode == "wrong-unit":
                path = MANAGER + "/unit/other_2eservice"
                expected = WRONG_UNIT
            if mode == "wrong-serial":
                serial = 2
                expected = WRONG_SERIAL
            fields = [(8, "g", "o"), (5, "u", serial)]
            if mode == "duplicate-serial":
                fields.append((5, "u", serial))
                expected = INVALID
            if mode == "fd-count":
                fields.append((9, "u", 1))
                expected = INVALID
            response = message(2, fields, wire_string(path, order), serial=9, order=order)
            if mode == "bad-padding":
                response = response[:23] + b"\x01" + response[24:]
                expected = INVALID
        if mode == "replaced-endpoint":
            retired = endpoint.with_name("retired")
            endpoint.rename(retired)
            with socket_fixture(endpoint) as replacement:
                connection.sendall(response)
                assert connection.recv(1) == b""
                assert not select.select([replacement], [], [], 0)[0]
            endpoint.unlink()
            retired.rename(endpoint)
        else:
            for chunk in (response[:3], response[3:17], response[17:]):
                if chunk:
                    connection.sendall(chunk)
            assert connection.recv(1) == b""
        return expected


def verify(args, room, binary):
    host = synthetic_service_host(room / "host")
    host["FIXTURE_RUNTIME"] = str(room / "run")
    source = ROOT / "tests/hag_unit_query.matrix"
    artifact = room / "query.nil"
    options = ["--emit-binary-nil"] if binary else []
    subprocess.run([args.compiler, "--quiet", "--no-bundle", *options, "-I", args.stdlib, "-I", ROOT / "backend",
                    "-o", artifact, source], check=True, timeout=30)
    with synthetic_user_manager(host) as (listener, endpoint, _, _):
        listener.settimeout(5)
        for mode in ("replaced-endpoint", "big-endian", "missing", "denied", "wrong-unit", "invalid-unit-name", "wrong-serial",
                     "duplicate-serial", "fd-count", "bad-padding", "oversize", "auth-rejected", "cancel", "timeout"):
            unit = "ordinary.service" if mode == "invalid-unit-name" else UNIT
            environment = private_env(room / "environment") | host | {"FIXTURE_UNIT": unit, "FIXTURE_MODE": mode}
            command = [args.interpreter, "--no-ai", "--memory-mode=safe", artifact]
            with subprocess.Popen(command, env=environment, text=True, stdin=subprocess.DEVNULL,
                                  stdout=subprocess.PIPE, stderr=subprocess.PIPE) as launched:
                try:
                    expected = answer(listener, endpoint, mode)
                    out, error = launched.communicate(timeout=5)
                    assert (launched.returncode, out, error) == (0, expected + "\n", ""), (mode, out, error)
                    assert not select.select([listener], [], [], 0)[0]
                finally:
                    if launched.poll() is None:
                        launched.kill()
            assert not (room / "host/unexpected-launch").exists()


if __name__ == "__main__":
    parser = ArgumentParser(description=__doc__)
    for name in ("compiler", "interpreter", "stdlib"):
        parser.add_argument(f"--{name}", required=True, type=lambda path: Path(path).resolve(strict=True))
    args = parser.parse_args()
    with TemporaryDirectory(prefix="am-hag-unit-query-") as directory:
        for binary in (False, True):
            room = Path(directory) / ("binary" if binary else "text")
            room.mkdir()
            verify(args, room, binary)
    print("Verified bounded D-Bus EXTERNAL and GetUnit on one authenticated HAG peer in both NIL formats.")
