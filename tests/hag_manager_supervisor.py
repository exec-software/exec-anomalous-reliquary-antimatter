#!/usr/bin/env python3
"""Exercise HAG ownership and retirement against one private D-Bus manager."""

from argparse import ArgumentParser
from contextlib import ExitStack
import os
from pathlib import Path
import select
import shutil
import struct
import subprocess
from tempfile import TemporaryDirectory

from hag_unit_query import GUID, MANAGER, UNIT, UNIT_PATH, accept, message, recv_exact, wire_string
from hag_unit_start import JOB, ROOT, append_array, append_strings, expected_request, pad, receive_request, verify, worker_command


INTERFACE = "org.freedesktop.systemd1."
STOP_JOB = MANAGER + "/job/18"
INVOCATION = bytes.fromhex("aa" * 16)
CHANGED = "The HAG launch artifacts or service identity changed."
UNCERTAIN = "Retirement of the HAG service could not be verified."
PROPERTIES = (
    ("Unit", "Id", "s"), ("Unit", "Description", "s"), ("Unit", "LoadState", "s"), ("Unit", "Transient", "b"),
    ("Unit", "ActiveState", "s"), ("Unit", "Job", "(uo)"), ("Unit", "InvocationID", "ay"), ("Service", "MainPID", "u"),
    ("Service", "ControlPID", "u"), ("Service", "ControlGroup", "s"), ("Service", "ExecStartEx", "a(sasasttttuii)"),
    ("Unit", "InvocationID", "ay"),
)


def string_args(*values):
    encoded = b""
    for value in values:
        encoded = pad(encoded, 4) + wire_string(value, "<")
    return encoded


def variant(kind, value):
    prefix = bytes((len(kind),)) + kind.encode() + b"\0"
    if kind == "s":
        return pad(prefix, 4) + wire_string(value, "<")
    if kind in {"u", "b"}:
        return pad(prefix, 4) + struct.pack("<I", value)
    if kind == "(uo)":
        number, path = value
        return pad(prefix, 8) + struct.pack("<I", number) + wire_string(path, "<")
    if kind == "ay":
        return append_array(prefix, 1, value)
    assert kind == "a(sasasttttuii)"
    command = append_strings(append_strings(wire_string(value[0], "<"), value), ["no-env-expand"])
    contents = pad(command, 8) + struct.pack("<QQQQIii", 123, 456, 0, 0, 0, 0, 0)
    return append_array(prefix, 8, contents)


class FakeManager:
    def __init__(self, connection):
        self.connection = connection
        self.serial = 1

    def expect(self, member, signature, body, *, path=MANAGER, interface=INTERFACE + "Manager"):
        self.serial += 1
        request = message(1, [(1, "o", path), (2, "s", interface), (3, "s", member), (8, "g", signature)], body,
                          serial=self.serial)
        assert recv_exact(self.connection, len(request)) == request, (member, self.serial)

    def reply(self, signature="", body=b"", *, error=""):
        fields = [(5, "u", self.serial)]
        if signature:
            fields.append((8, "g", signature))
        if error:
            fields.append((4, "s", INTERFACE + error))
        self.connection.sendall(message(3 if error else 2, fields, body, serial=100 + self.serial))

    def get_unit(self, values):
        self.expect("GetUnit", "s", string_args(UNIT))
        if values is None:
            self.reply(error="NoSuchUnit")
            return
        self.reply("o", wire_string(UNIT_PATH, "<"))
        for interface, name, kind in PROPERTIES:
            self.expect("Get", "ss", string_args(INTERFACE + interface, name), path=UNIT_PATH,
                        interface="org.freedesktop.DBus.Properties")
            self.reply("v", variant(kind, values[name]))


def synthetic_worker(stack, host, group_path, absolute_group, *, foreign=False):
    command = worker_command(host)
    executable, config, port = command[10:13]
    if foreign:
        config += ".different"
    worker = stack.enter_context(subprocess.Popen([executable, "serve", "--config", config, "--host", "127.0.0.1", "--port", port],
                                                  cwd=group_path.parent.parent, stdout=subprocess.PIPE, text=True))
    stack.callback(lambda: worker.kill() if worker.poll() is None else None)
    assert select.select([worker.stdout], [], [], 3)[0] and worker.stdout.readline().strip() == "ready"
    worker.stdout.close()
    proc = Path(host["FIXTURE_PROC"]) / str(worker.pid)
    proc.mkdir()
    (proc / "stat").write_bytes(Path(f"/proc/{worker.pid}/stat").read_bytes())
    (proc / "status").write_text("Cpus_allowed_list:\t0-1\nNoNewPrivs:\t1\n")
    stack.callback(shutil.rmtree, proc, ignore_errors=True)
    group_path.mkdir()
    stack.callback(shutil.rmtree, group_path)
    settings = {
        "cgroup.procs": str(worker.pid), "cgroup.events": "populated 1\nfrozen 0", "memory.max": "6442450944",
        "memory.high": "5905580032", "memory.swap.max": "0", "memory.current": "52428800", "memory.swap.current": "0",
        "pids.max": "64", "cpu.max": "25000 100000", "memory.events": "high 0\noom 0", "pids.events": "max 0",
    }
    for name, data in settings.items():
        (group_path / name).write_text(data + "\n")
    return worker, {"ActiveState": "active", "MainPID": worker.pid, "ControlGroup": absolute_group, "InvocationID": INVOCATION}


def answer(listener, host, mode, manager):
    for _ in range(2):
        with accept(listener) as probe:
            assert probe.recv(1) == b""
    with accept(listener) as connection, ExitStack() as cleanup:
        credentials = str(os.geteuid()).encode().hex().encode()
        greeting = b"\0AUTH EXTERNAL " + credentials + b"\r\n"
        assert recv_exact(connection, len(greeting)) == greeting
        connection.sendall(b"OK " + GUID + b"\r\n")
        assert recv_exact(connection, 19) == b"NEGOTIATE_UNIX_FD\r\n"
        connection.sendall(b"AGREE_UNIX_FD\r\n")
        assert recv_exact(connection, 7) == b"BEGIN\r\n"
        descriptor = receive_request(connection, expected_request(host))
        output = cleanup.enter_context(os.fdopen(descriptor, "wb", buffering=0))
        fake = FakeManager(connection)
        facts = {"Id": UNIT, "Description": "Antimatter HAG " + UNIT, "LoadState": "loaded", "Transient": 1,
                 "Job": (0, "/"), "ControlPID": 0, "ExecStartEx": worker_command(host)}
        if mode == "lifecycle-queued":
            fake.reply("o", wire_string(JOB, "<"))
            facts.update({"Job": (17, JOB), "ActiveState": "activating", "MainPID": 0, "InvocationID": bytes(16), "ControlGroup": ""})
            fake.get_unit(facts)
            fake.expect("CancelJob", "u", struct.pack("<I", 17))
            output.close()
            fake.reply()
            fake.get_unit(None)
            fake.expect("GetJob", "u", struct.pack("<I", 17))
            fake.reply(error="NoSuchJob")
            fake.get_unit(None)
            assert connection.recv(1) == b""
            return "retired released\nThe HAG transient request was cancelled."

        group_path = manager / "app.slice" / UNIT
        group = "/" + str(group_path.relative_to(host["FIXTURE_CGROUP"]))
        worker, active = synthetic_worker(cleanup, host, group_path, group, foreign=mode == "lifecycle-foreign-command")
        facts.update(active)
        output.write(f"ANTIMATTER_HAG_ATTESTATION_V1 {UNIT} {worker.pid} 1024 {group}\n".encode())
        fake.reply("o", wire_string(JOB, "<"))
        owned = f"owned {worker.pid} {INVOCATION.hex()} 1024"
        if mode == "lifecycle-conflicting-pid":
            fake.get_unit(facts | {"MainPID": os.getpid()})
            assert connection.recv(1) == b""
            return "uncertain held\nThe HAG pre-exec cgroup attestation could not be verified."
        if mode == "lifecycle-duplicate":
            fake.expect("GetUnit", "s", string_args(UNIT))
            output.write(f"ANTIMATTER_HAG_ATTESTATION_V1 {UNIT} {worker.pid} 1024 {group}\n".encode())
            assert connection.recv(1) == b""
            return "uncertain held\nThe HAG worker did not supply one valid attestation for the delegated unit."

        fake.get_unit(facts)
        if mode == "lifecycle-foreign-command":
            assert connection.recv(1) == b""
            assert worker.poll() is None
            return "unverified held"
        if mode == "lifecycle-stale":
            fake.get_unit(facts | {"InvocationID": bytes.fromhex("bb" * 16)})
            assert connection.recv(1) == b""
            assert worker.poll() is None
            return owned + "\nuncertain held\n" + CHANGED
        fake.get_unit(facts)
        fake.expect("StopUnit", "ss", string_args(UNIT, "fail"))
        worker.terminate()
        worker.wait(3)
        if mode != "lifecycle-lingering-process":
            shutil.rmtree(Path(host["FIXTURE_PROC"]) / str(worker.pid))
        output.close()
        fake.reply("o", wire_string(STOP_JOB, "<"))
        if mode != "lifecycle-populated":
            (group_path / "cgroup.events").write_text("populated 0\nfrozen 0\n")
        (group_path / "cgroup.procs").write_text("")
        if mode == "lifecycle-collected":
            fake.get_unit(None)
            fake.expect("GetJob", "u", struct.pack("<I", 18))
            fake.reply(error="NoSuchJob")
            fake.get_unit(None)
        else:
            fake.get_unit(facts | {"ActiveState": "inactive", "MainPID": 0})
        assert connection.recv(1) == b""
        if mode in {"lifecycle-populated", "lifecycle-lingering-process"}:
            return owned + "\nuncertain held\n" + UNCERTAIN
        return owned + "\nretired released"


if __name__ == "__main__":
    parser = ArgumentParser(description=__doc__)
    for name in ("compiler", "interpreter", "stdlib", "web"):
        parser.add_argument(f"--{name}", required=True, type=lambda path: Path(path).resolve(strict=True))
    args = parser.parse_args()
    with TemporaryDirectory(prefix="hag-managed-") as directory:
        scratch = Path(directory)
        binary = scratch / "loopback-fixture"
        subprocess.run(["cc", "-Wall", "-Wextra", "-Werror", "-o", binary, ROOT / "tests/fixtures/runtime_profile_llama.c"],
                       check=True, timeout=10)
        modes = ("lifecycle-stop", "lifecycle-collected", "lifecycle-queued", "lifecycle-stale", "lifecycle-conflicting-pid",
                 "lifecycle-populated", "lifecycle-lingering-process", "lifecycle-foreign-command", "lifecycle-duplicate")
        for route in (False, True):
            room = scratch / ("binary" if route else "text")
            room.mkdir()
            verify(args, room, route, engine=binary.read_bytes(), answer=answer, modes=modes)
    print("Verified HAG ownership and retirement through one private authenticated manager in both NIL formats.")
