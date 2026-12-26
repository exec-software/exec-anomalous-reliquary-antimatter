#!/usr/bin/env python3
"""Check typed unit creation and attestation through a private fake manager."""

from argparse import ArgumentParser
import array
from hashlib import sha256
import os
from pathlib import Path
import shutil
import socket
import struct
import subprocess
from tempfile import TemporaryDirectory

from elf_package import private_env, unused_port
from hag_checkpoint import BASE_BYTES, RELATIVE, checked_bytes
from hag_host_pressure import synthetic_hwmon
from hag_service_resources import synthetic_service_host
from hag_session import synthetic_user_manager
from hag_unit_query import GUID, MANAGER, UNIT, accept, message, recv_exact, wire_string


ROOT = Path(__file__).resolve().parents[1]
JOB = MANAGER + "/job/17"
ATTESTATION = "The HAG worker did not supply one valid attestation for the delegated unit."
CHANGED = "The reviewed HAG worker, configuration or render device changed before dispatch."


def pad(data, alignment):
    return data + b"\0" * (-len(data) % alignment)


def append_array(prefix, alignment, data):
    return pad(pad(prefix, 4) + struct.pack("<I", len(data)), alignment) + data


def append_strings(prefix, values):
    encoded = b""
    for value in values:
        encoded = pad(encoded, 4) + wire_string(value, "<")
    return append_array(prefix, 4, encoded)


def append_property(prefix, name, kind, value):
    encoded = pad(prefix, 8) + wire_string(name, "<") + bytes((len(kind),)) + kind.encode() + b"\0"
    if kind == "s":
        return pad(encoded, 4) + wire_string(value, "<")
    if kind in ("b", "h"):
        return pad(encoded, 4) + struct.pack("<I", value)
    if kind == "t":
        return pad(encoded, 8) + struct.pack("<Q", value)
    if kind == "as":
        return append_strings(encoded, value)
    if kind == "ay":
        return append_array(encoded, 1, value)
    if kind == "a(sasas)":
        command = append_strings(append_strings(wire_string(value[0], "<"), value), ["no-env-expand"])
        return append_array(encoded, 8, command)
    raise AssertionError(kind)


def worker_command(host):
    config = Path(host["FIXTURE_PROFILE"]) / "hag/config.yaml"
    payload = Path(host["FIXTURE_PAYLOAD"])
    return ["/usr/bin/env", "HAG_TRACE_SUBMISSION=0", "HAG_SERVING_AUDIT=1", "RAYON_NUM_THREADS=1",
            "OMP_NUM_THREADS=1", "OPENBLAS_NUM_THREADS=1", "TOKIO_WORKER_THREADS=1", "/bin/sh",
            str(payload / "bin/hag-private-launch"), UNIT, str(payload / "bin/beholdd"), str(config), host["FIXTURE_PORT"],
            "6442450944", "5905580032", "64", "25"]


def expected_request(host):
    command = worker_command(host)
    expected = [
        ("Description", "s", f"Antimatter HAG {UNIT}"), ("Type", "s", "exec"), ("Slice", "s", "app.slice"),
        ("CollectMode", "s", "inactive-or-failed"), ("OOMPolicy", "s", "stop"), ("Restart", "s", "no"),
        ("KillMode", "s", "control-group"), ("StandardInput", "s", "null"),
        ("MemoryMax", "t", 6442450944), ("MemoryHigh", "t", 5905580032), ("MemorySwapMax", "t", 0),
        ("TasksMax", "t", 64), ("CPUQuotaPerSecUSec", "t", 250000), ("RuntimeMaxUSec", "t", 30000000),
        ("TimeoutStopUSec", "t", 65000000), ("CPUAffinity", "ay", b"\x03"), ("NoNewPrivileges", "b", 1),
        ("UnsetEnvironment", "as", ["BEHOLDD_HAG_PRIVATE_CGROUP"]),
        ("StandardOutputFileDescriptor", "h", 0), ("StandardErrorFileDescriptor", "h", 0), ("ExecStartEx", "a(sasas)", command),
    ]
    properties = b""
    for name, kind, value in expected:
        properties = append_property(properties, name, kind, value)
    arguments = pad(wire_string(UNIT, "<"), 4) + wire_string("fail", "<")
    body = append_array(append_array(arguments, 8, properties), 8, b"")
    return message(1, [(1, "o", MANAGER), (2, "s", "org.freedesktop.systemd1.Manager"),
                      (3, "s", "StartTransientUnit"), (8, "g", "ssa(sv)a(sa(sv))"), (9, "u", 1)], body)


def receive_request(connection, expected):
    descriptors = array.array("i")
    data, ancillary, flags, _ = connection.recvmsg(16, socket.CMSG_SPACE(4 * descriptors.itemsize))
    for level, kind, payload in ancillary:
        if level == socket.SOL_SOCKET and kind == socket.SCM_RIGHTS:
            descriptors.frombytes(payload)
    try:
        assert len(descriptors) == 1 and not flags & socket.MSG_CTRUNC
        request = data + recv_exact(connection, len(expected) - len(data))
        assert request == expected, (request.hex(), expected.hex())
        return descriptors.pop()
    finally:
        for descriptor in descriptors:
            os.close(descriptor)


def answer(listener, host, mode, manager):
    for _ in range(2):
        with accept(listener) as probe:
            assert probe.recv(1) == b""
    with accept(listener) as connection:
        credentials = str(os.geteuid()).encode().hex().encode()
        greeting = b"\0AUTH EXTERNAL " + credentials + b"\r\n"
        assert recv_exact(connection, len(greeting)) == greeting
        connection.sendall(b"OK " + GUID + b"\r\n")
        assert recv_exact(connection, 19) == b"NEGOTIATE_UNIX_FD\r\n"
        if mode == "fd-refused":
            connection.sendall(b"ERROR\r\n")
            assert connection.recv(1) == b""
            return "The verified HAG manager did not agree to the worker output pipe."
        if mode == "binary-changed":
            (Path(host["FIXTURE_PAYLOAD"]) / "bin/beholdd").write_bytes(b"changed")
        if mode == "config-changed":
            (Path(host["FIXTURE_PROFILE"]) / "hag/config.yaml").write_text("changed\n")
        connection.sendall(b"AGREE_UNIX_FD\r\n")
        assert recv_exact(connection, 7) == b"BEGIN\r\n"
        if mode in {"binary-changed", "config-changed", "render-changed"}:
            assert connection.recv(1) == b""
            return CHANGED
        if mode == "cancel-before-send":
            assert connection.recv(1) == b""
            return "The HAG transient request was cancelled."
        writer = receive_request(connection, expected_request(host))
        try:
            group = "/" + str((manager / "app.slice" / UNIT).relative_to(host["FIXTURE_CGROUP"]))
            pid = 34567
            if mode == "wrong-group":
                group = "/other.slice/" + UNIT
            if mode == "bad-pid":
                pid = 1
            line = f"ANTIMATTER_HAG_ATTESTATION_V1 {UNIT} {pid} 1024 {group}\n".encode()
            if mode == "wrong-job":
                response = message(2, [(5, "u", 1), (8, "g", "o")], wire_string("/unrelated/job/17", "<"), serial=2)
                connection.sendall(response)
                assert connection.recv(1) == b""
                return "The verified HAG user manager rejected creation of the transient unit."
            response = message(2, [(5, "u", 1), (8, "g", "o")], wire_string(JOB, "<"), serial=2)
            connection.sendall(response)
            if mode == "duplicate":
                os.write(writer, line + line)
            elif mode != "missing":
                os.write(writer, line[:23])
                os.write(writer, line[23:])
        finally:
            os.close(writer)
        assert connection.recv(1) == b""
        return f"queued {JOB} 34567 1024" if mode == "healthy" else ATTESTATION


def verify(args, room, binary, *, engine=b"#!/bin/sh\nexit 197\n", answer=answer, modes=None):
    host = synthetic_service_host(room / "host")
    profile, payload, sysfs = (room / name for name in ("profile", "payload", "sys"))
    host |= {"FIXTURE_PROFILE": str(profile), "FIXTURE_PAYLOAD": str(payload), "FIXTURE_SYSFS": str(sysfs),
             "FIXTURE_RUNTIME": str(room / "run"), "FIXTURE_PORT": str(unused_port()), "FIXTURE_UNIT": UNIT,
             "FIXTURE_MODEL_BYTES": str(len(BASE_BYTES)), "FIXTURE_MODEL_SHA": sha256(BASE_BYTES).hexdigest()}
    synthetic_hwmon(sysfs)
    (Path(host["FIXTURE_PROC"]) / "meminfo").write_text("MemAvailable: 12582912 kB\n")
    host |= {"FIXTURE_ENGINE_BYTES": str(len(engine)), "FIXTURE_ENGINE_SHA": sha256(engine).hexdigest()}
    artifact = room / "fixture.nil"
    flags = ["--emit-binary-nil"] if binary else []
    subprocess.run([args.compiler, "--quiet", "--no-bundle", *flags, "-I", args.stdlib, "-I", args.web / "src", "-I", ROOT / "backend",
                    "-o", artifact, ROOT / "tests/hag_unit_start.matrix"], check=True, timeout=35)
    with synthetic_user_manager(host) as (listener, _, _, manager):
        listener.settimeout(5)
        for mode in modes or ("healthy", "missing", "duplicate", "wrong-group", "bad-pid", "wrong-job",
                              "fd-refused", "binary-changed", "config-changed", "render-changed", "cancel-before-send"):
            profile.mkdir(mode=0o700)
            (profile / "hag").mkdir(mode=0o700)
            (profile / "hag/models").mkdir(mode=0o700)
            checked_bytes(profile / RELATIVE)
            (payload / "bin").mkdir(parents=True)
            binary_path = payload / "bin/beholdd"
            binary_path.write_bytes(engine)
            binary_path.chmod(0o700)
            (payload / "bin/hag-private-launch").write_bytes((ROOT / "scripts/hag-private-launch.sh").read_bytes())
            environment = private_env(room / "env") | host | {"FIXTURE_MODE": mode}
            with subprocess.Popen([args.interpreter, "--no-ai", "--memory-mode=safe", artifact], env=environment,
                                  text=True, stdout=subprocess.PIPE, stderr=subprocess.PIPE) as run:
                try:
                    expected = answer(listener, host, mode, manager)
                    output, error = run.communicate(timeout=5)
                    assert (run.returncode, output, error) == (0, expected + "\n", ""), (mode, output, error)
                    assert not (room / "host/unexpected-launch").exists()
                    config = profile / "hag/config.yaml"
                    if mode == "config-changed":
                        assert config.read_text() == "changed\n"
                    elif mode in {"fd-refused", "binary-changed", "render-changed", "cancel-before-send"} or "retired released" in output:
                        assert not config.exists()
                    else:
                        assert config.is_file()
                finally:
                    if run.poll() is None:
                        run.kill()
            shutil.rmtree(profile)
            shutil.rmtree(payload)


if __name__ == "__main__":
    parser = ArgumentParser(description=__doc__)
    for name in ("compiler", "interpreter", "stdlib", "web"):
        parser.add_argument(f"--{name}", required=True, type=lambda path: Path(path).resolve(strict=True))
    args = parser.parse_args()
    with TemporaryDirectory(prefix="am-hag-unit-start-") as directory:
        for binary in (False, True):
            room = Path(directory) / ("binary" if binary else "text")
            room.mkdir()
            verify(args, room, binary)
    print("HAG typed StartTransientUnit and exclusive output pipe verified against a private fake manager.")
