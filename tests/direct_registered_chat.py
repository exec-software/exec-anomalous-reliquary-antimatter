#!/usr/bin/env python3
"""Verify lazy Desktop Chat against one private registered llama.cpp service."""

from argparse import ArgumentParser
from contextlib import contextmanager
import os
from pathlib import Path
import select
import socket
import struct
import subprocess
from tempfile import TemporaryDirectory
from threading import Event, Thread
from uuid import uuid4

from chat_partial_recovery import prepare
from direct_inference_admission import MANAGER as SYSTEMCTL
from elf_package import HOST, bridge, packaged_server, private_env, unused_port
from hag_manager_supervisor import string_args, variant
from hag_service_resources import synthetic_service_host
from hag_session import synthetic_user_manager
from hag_unit_query import GUID, MANAGER, message, recv_exact, wire_string
from hag_unit_start import append_array, append_strings, pad
from local_chat import wait_for_update
from local_inference_units import SERVER, add_source, cluster_rows, find_unit
from movie_media import private_dir, put_private
from runtime_profile_capture import MODEL, OWNER, ROOT, SOURCE, UNIT, fixture_bundle
from workspace_bridge import create_threads

INTERFACE = "org.freedesktop.systemd1."
UNIT_PATH = MANAGER + "/unit/" + UNIT.replace("-", "_2d").replace(".", "_2e")
PROMPT = "Registered fixture prompt"
PAGE = "private-direct-page"
PROPERTIES = ["Id", "LoadState", "FragmentPath", "DropInPaths", "NeedDaemonReload", "Transient", "Conflicts",
              "ExecStartEx", "ActiveState", "MainPID"]


def method(path, interface, member, signature, body, serial):
    return message(1, [(1, "o", path), (2, "s", interface), (3, "s", member), (8, "g", signature)], body, serial=serial)


def registered_variant(kind, value):
    if kind == "as":
        return append_strings(b"\x02as\0", value)
    if kind == "a(sasasttttuii)":
        command = append_strings(append_strings(wire_string(value[0], "<"), value), [])
        prefix = bytes((len(kind),)) + kind.encode() + b"\0"
        return append_array(prefix, 8, pad(command, 8) + struct.pack("<QQQQIii", 0, 0, 0, 0, 0, 0, 0))
    return variant(kind, value)


def request_frame(peer):
    first = peer.recv(16)
    if not first:
        return b"", 0
    first += recv_exact(peer, 16 - len(first))
    order, kind, _, version, body, serial, head = struct.unpack("<4BIII", first)
    assert (order, kind, version) == (ord("l"), 1, 1)
    size = (head + 7) & ~7
    assert size + body <= 65536
    return first + recv_exact(peer, size + body), serial


def send_reply(peer, serial, signature, body):
    peer.sendall(message(2, [(5, "u", serial), (8, "g", signature)], body, serial=1000 + serial))


class PrivateManager:
    def __init__(self, cwd, argv, fragment, weights):
        self.cwd = cwd
        self.argv = argv
        self.fragment = fragment
        self.weights = weights
        self.mode = "normal"
        self.process = None
        self.foreign = None
        self.events = []
        self.started = Event()
        self.verified = Event()

    def launch(self):
        assert self.process is None
        self.process = subprocess.Popen(self.argv, cwd=self.cwd, stdout=subprocess.PIPE, text=True)
        assert select.select([self.process.stdout], [], [], 4)[0] and self.process.stdout.readline() == "ready\n"

    def retire_fixture(self):
        if self.process:
            self.process.terminate()
            self.process.communicate(timeout=4)
            self.process = None
        if self.foreign:
            self.foreign.close()
            self.foreign = None
        self.started.clear()

    def properties(self):
        running = self.process is not None or self.foreign is not None
        return {
            "Id": ("s", UNIT), "LoadState": ("s", "loaded"), "FragmentPath": ("s", str(self.fragment)),
            "DropInPaths": ("as", []), "NeedDaemonReload": ("b", 0), "Transient": ("b", 0),
            "Conflicts": ("as", ["other-engine.service"] if self.mode == "conflict" else ["shutdown.target"]),
            "ExecStartEx": ("a(sasasttttuii)", list(self.argv if self.mode != "argv-changed" else [*self.argv, "--changed"])),
            "ActiveState": ("s", "active" if running else "inactive"),
            "MainPID": ("u", self.process.pid if self.process else os.getpid() if running else 0),
        }

    def drive(self, peer):
        auth = b"\0AUTH EXTERNAL " + str(os.geteuid()).encode().hex().encode() + b"\r\n"
        lead = peer.recv(1)
        if not lead:
            return
        assert lead + recv_exact(peer, len(auth) - 1) == auth
        peer.sendall(b"OK " + GUID + b"\r\n")
        assert recv_exact(peer, 7) == b"BEGIN\r\n"
        raw, serial = request_frame(peer)
        assert (raw, serial) == (method(MANAGER, INTERFACE + "Manager", "LoadUnit", "s", string_args(UNIT), 1), 1)
        values = self.properties()
        send_reply(peer, serial, "o", wire_string(UNIT_PATH, "<"))
        ordinal = 0
        started = False
        queued_elsewhere = False
        while True:
            raw, serial = request_frame(peer)
            if not raw:
                return
            if serial == len(PROPERTIES) + 2 and ordinal == len(PROPERTIES) and not started:
                assert raw == method(MANAGER, INTERFACE + "Manager", "StartUnit", "ss", string_args(UNIT, "fail"), serial)
                self.events.append("start")
                if self.mode == "coalesced":
                    assert queued_elsewhere
                if self.mode == "foreign":
                    self.foreign = socket.socket()
                    self.foreign.bind((HOST, int(self.argv[4])))
                    self.foreign.listen()
                else:
                    self.launch()
                self.started.set()
                if self.mode == "cancel":
                    assert peer.recv(1) == b""
                    return
                send_reply(peer, serial, "o", wire_string(MANAGER + "/job/117", "<"))
                values = self.properties()
                started = True
                ordinal = 0
                continue
            key = PROPERTIES[ordinal]
            interface = INTERFACE + ("Service" if key in {"ExecStartEx", "MainPID"} else "Unit")
            assert raw == method(UNIT_PATH, "org.freedesktop.DBus.Properties", "Get", "ss", string_args(interface, key), serial)
            if self.mode == "source-changed" and key == "MainPID":
                self.verified.set()
                assert peer.recv(1) == b""
                return
            if self.mode == "files-changed" and key == "MainPID":
                self.weights.write_bytes(b"GGUF replaced before dispatch")
            if self.mode == "coalesced" and key == "MainPID" and not started:
                # Another client queues compatible work before our StartUnit.
                # Both callers get the same job path and process observations.
                assert values[key] == ("u", 0) and not queued_elsewhere
                queued_elsewhere = True
                self.events.append("external job")
            kind, value = values[key]
            send_reply(peer, serial, "v", registered_variant(kind, value))
            ordinal += 1


@contextmanager
def manager_fixture(listener, manager):
    stopped = Event()
    failed = []

    def serve():
        try:
            while not stopped.is_set():
                if not select.select([listener], [], [], .05)[0]:
                    continue
                peer, _ = listener.accept()
                with peer:
                    peer.settimeout(12)
                    manager.drive(peer)
        except Exception as error:
            failed.append(error)

    worker = Thread(target=serve)
    worker.start()
    try:
        yield
    finally:
        stopped.set()
        worker.join(timeout=13)
        manager.retire_fixture()
        assert not worker.is_alive()
        if failed:
            raise failed[0]


def verify(args, scratch):
    env = private_env(scratch)
    profile = private_dir(scratch / "profile")
    exchange = private_dir(scratch / "exchange")
    put_private(exchange / "window-authority", OWNER.encode())
    env |= {"ANTIMATTER_STATE_DIR": str(profile), "ANTIMATTER_FOLDER_EXCHANGE": str(exchange),
            "ANTIMATTER_BEHOLDD_PORT": str(unused_port()), "HF_HUB_CACHE": str(scratch / "synthetic-cache")}
    unit_dir = Path(env["XDG_CONFIG_HOME"]) / "systemd/user"
    unit_dir.mkdir(parents=True, mode=0o700)
    fragment = unit_dir / UNIT
    weights = scratch / "fixture.gguf"
    original = b"GGUF synthetic checkpoint"
    put_private(weights, original)
    executable = scratch / "llama-server"
    subprocess.run(["cc", "-Wall", "-Wextra", "-Werror", "-o", executable,
                    ROOT / "tests/fixtures/runtime_profile_llama.c"], check=True, timeout=8)
    executable.chmod(0o700)
    endpoint = unused_port()
    argv = [str(executable), "--host", HOST, "--port", str(endpoint), "--model", str(weights), "--alias", MODEL]
    fragment.write_text("[Service]\nExecStart=" + " ".join(argv) + "\n")
    fragment.chmod(0o644)
    host = synthetic_service_host(scratch / "host")
    host["FIXTURE_RUNTIME"] = str(scratch / "run")
    read_unit = SYSTEMCTL.replace("@ROOT@", str(scratch)).replace("@UNIT@", UNIT).replace(
        "    list-unit-files)", "    list-units)\n        cat \"$root/running-units\"\n        ;;\n    list-unit-files)"
    )
    bundle = fixture_bundle(args, scratch, fragment, read_unit,
                            interpreter=args.interpreter, root_overrides={"antimatter/direct_inference_admission.matrix": {
                                "/proc": host["FIXTURE_PROC"], "/sys/fs/cgroup": host["FIXTURE_CGROUP"],
                                "/run/user": host["FIXTURE_RUNTIME"], "/usr/lib/systemd/systemd": host["FIXTURE_CTL"],
                            }})
    (scratch / "units").write_text(f"{UNIT} disabled enabled\n")
    def publish_unit(pid=0):
        (scratch / "running-units").write_text(f"{UNIT} loaded active running Synthetic llama-server\n" if pid else "")
        (scratch / "facts").write_text("\n".join([
            f"Id={UNIT}", "LoadState=loaded", "ActiveState=active" if pid else "ActiveState=inactive",
            "SubState=running" if pid else "SubState=dead", f"MainPID={pid}", f"FragmentPath={fragment}",
            "DropInPaths=", "NeedDaemonReload=no",
            f"ExecStart={{ path={executable} ; argv[]={' '.join(argv)} ; ignore_errors=no ; "
            f"start_time=[n/a] ; stop_time=[n/a] ; pid={pid} ; code=(null) ; status=0/0 }}", "",
        ]))

    publish_unit()
    manager = PrivateManager(scratch, argv, fragment, weights)
    trace = scratch / "http-requests"
    with synthetic_user_manager(host) as (listener, _, _, _), manager_fixture(listener, manager):
        with packaged_server(bundle, scratch, env, use_fixture_exchange=True) as app:
            source = add_source(app, endpoint)
            create_threads(app, "primary")
            assert bridge(app, "model:set", SOURCE, MODEL)["modelId"] == MODEL
            assert bridge(app, "chat:renderer-ready", OWNER, PAGE)
            readiness = bridge(app, "providers:readiness", SOURCE, OWNER, timeout=12)
            assert readiness["state"] == "startable" and manager.events == [], readiness

            def start(case):
                manager.mode = case
                payload = prepare(app, source, PROMPT, case) | {"model": MODEL, "useTools": False}
                return bridge(app, "chat:stream", payload, OWNER, PAGE)

            def done(ticket, phase):
                update = wait_for_update(app, ticket, 0, lambda row: row["phase"] != "running")
                assert update["phase"] == phase, update
                return update

            for case in ("argv-changed", "files-changed", "conflict"):
                done(start(case), "failed")
                assert manager.events == [] and not trace.exists()
                weights.write_bytes(original)
            token = start("source-changed")
            assert manager.verified.wait(8)
            assert bridge(app, "providers:delete", SOURCE)
            done(token, "failed")
            source = add_source(app, endpoint)
            assert bridge(app, "model:set", SOURCE, MODEL)["modelId"] == MODEL
            assert manager.events == [] and not trace.exists()
            failed = done(start("foreign"), "failed")
            assert "not owned" in failed["error"] and manager.events == ["start"], failed
            assert not trace.exists()
            manager.retire_fixture()
            token = start("cancel")
            assert manager.started.wait(8)
            assert bridge(app, "chat:cancel", token["id"], token["receipt"])
            done(token, "cancelled")
            assert manager.process.poll() is None and manager.events == ["start", "start"] and not trace.exists()
            manager.retire_fixture()
            completed = done(start("normal"), "complete")
            assert [event["content"] for event in completed["events"] if event["kind"] == "content"] == ["Registered fixture reply"]
            assert trace.read_text().splitlines() == ["/health", "/v1/models", "/v1/chat/completions"]
            assert manager.events == ["start"] * 3
        assert manager.process.poll() is None, "closing Antimatter leaves the registered service running"
    assert all(line.startswith(("--user list-unit-files ", "--user show ")) for line in (scratch / "manager-trace").read_text().splitlines())


if __name__ == "__main__":
    parser = ArgumentParser(description=__doc__)
    for argument in ("package", "compiler", "interpreter", "stdlib", "web"):
        parser.add_argument(f"--{argument}", required=True, type=lambda path: Path(path).resolve(strict=True))
    with TemporaryDirectory(prefix="am-registered-chat-") as temporary:
        verify(parser.parse_args(), Path(temporary))
    print("Verified registered llama.cpp Chat, cancelled starts, and external lifetime for successful or coalesced jobs.")
