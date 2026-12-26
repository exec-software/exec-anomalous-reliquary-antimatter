#!/usr/bin/env python3
"""Test the read-only HAG manager receipt with a private socket and fake kernel files."""

from argparse import ArgumentParser
from contextlib import contextmanager
import os
from pathlib import Path
import select
import socket
import subprocess
from tempfile import TemporaryDirectory

from elf_package import private_env
from hag_service_resources import synthetic_service_host


ROOT = Path(__file__).resolve().parents[1]
UNVERIFIED = "HAG could not verify the current account's systemd user manager."
NOT_DELEGATED = "The systemd user manager's app.slice lacks verified cpu, memory and pids delegation for HAG."


@contextmanager
def socket_fixture(path):
    with socket.socket(socket.AF_UNIX) as listener:
        listener.bind(str(path))
        listener.listen(64)
        yield listener


@contextmanager
def synthetic_user_manager(paths):
    runtime = Path(paths["FIXTURE_RUNTIME"])
    uid, pid = os.geteuid(), os.getpid()
    self_dir = Path(paths["FIXTURE_PROC"]) / "self"
    (self_dir / "status").write_text(f"Uid:\t{uid}\t{uid}\t{uid}\t{uid}\n")
    account = runtime / str(uid)
    account.mkdir(parents=True, mode=0o700)
    endpoint = account / "systemd/private"
    endpoint.parent.mkdir(mode=0o755)
    proc = self_dir.parent / str(pid)
    proc.mkdir()
    (proc / "exe").symlink_to(paths["FIXTURE_CTL"])
    # Fields 3 through 21 precede the birth clock in field 22.
    (proc / "stat").write_text(f"{pid} (synthetic manager )) S " + "0 " * 18 + "1000 0\n")
    relative = f"user.slice/user-{uid}.slice/user@{uid}.service"
    (proc / "cgroup").write_text(f"0::/{relative}/init.scope\n")
    manager = Path(paths["FIXTURE_CGROUP"]) / relative
    initial, apps = (manager / "init.scope", manager / "app.slice")
    initial.mkdir(parents=True)
    apps.mkdir()
    (initial / "cgroup.procs").write_text(f"{pid}\n")
    for group in (manager, apps):
        (group / "cgroup.controllers").write_text("cpu memory pids\n")
        (group / "cgroup.subtree_control").write_text("\n")
    with socket_fixture(endpoint) as listener:
        yield listener, endpoint, proc, manager
        assert_no_protocol(listener)
    for group in (manager, apps):
        assert (group / "cgroup.subtree_control").read_text() == "\n"


def assert_no_protocol(listener):
    while select.select([listener], [], [], 0)[0]:
        connection, _ = listener.accept()
        with connection:
            connection.settimeout(2)
            assert connection.recv(16) == b""


def verify(args, room):
    paths = synthetic_service_host(room / "host")
    paths["FIXTURE_RUNTIME"] = str(room / "runtime")
    with synthetic_user_manager(paths) as (listener, endpoint, proc, manager):
        for binary in (False, True):
            program = room / f"manager-{binary}.nil"
            flags = ["--emit-binary-nil"] if binary else []
            subprocess.run([args.compiler, "--quiet", "--no-bundle", *flags, "-I", args.stdlib, "-I", ROOT / "backend",
                            "-o", program, ROOT / "tests/hag_session.matrix"], timeout=90, check=True)
            env = private_env(room / "environment") | paths
            command = [args.package / "bin/nilinterpreter", "--no-ai", "--memory-mode=safe", program]

            def expect(expected):
                result = subprocess.run(command, env=env | {"FIXTURE_MODE": "single"}, text=True,
                                        capture_output=True, timeout=8, check=True)
                assert (result.stdout, result.stderr) == (expected + "\n", ""), result
                assert_no_protocol(listener)

            expect("manager and delegation verified")
            status = proc.parent / "self/status"
            original = status.read_text()
            status.write_text(original + original)
            expect(UNVERIFIED)
            status.write_text(original)
            exe = proc / "exe"
            exe.unlink()
            exe.symlink_to(paths["FIXTURE_RUN"])
            expect(UNVERIFIED)
            exe.unlink()
            exe.symlink_to(paths["FIXTURE_CTL"])
            membership = proc / "cgroup"
            original = membership.read_text()
            membership.write_text("0::/elsewhere/init.scope\n")
            expect(NOT_DELEGATED)
            membership.write_text(original)
            controllers = manager / "app.slice/cgroup.controllers"
            controllers.write_text("memory pids\n")
            expect(NOT_DELEGATED)
            controllers.write_text("cpu memory pids\n")
            available = manager / "app.slice/cgroup.subtree_control"
            available.chmod(0o400)
            if os.geteuid() != 0:
                expect(NOT_DELEGATED)
            available.chmod(0o600)
            members = manager / "init.scope/cgroup.procs"
            original = members.read_text()
            members.write_text(original + "5\n")
            expect(NOT_DELEGATED)
            members.write_text(original)

            with subprocess.Popen(command, env=env | {"FIXTURE_MODE": "recheck"}, text=True,
                                  stdin=subprocess.PIPE, stdout=subprocess.PIPE, stderr=subprocess.PIPE) as run:
                try:
                    assert select.select([run.stdout], [], [], 5)[0] and run.stdout.readline() == "ready\n"
                    retired = endpoint.with_name("retired")
                    endpoint.rename(retired)
                    with socket_fixture(endpoint) as replacement:
                        output, error = run.communicate("\n", timeout=5)
                        assert (run.returncode, output, error) == (0, "changed\n", ""), (output, error)
                        assert_no_protocol(replacement)
                    endpoint.unlink()
                    retired.rename(endpoint)
                    assert_no_protocol(listener)
                finally:
                    if run.poll() is None:
                        run.kill()
            assert not (room / "host/unexpected-launch").exists()


if __name__ == "__main__":
    parser = ArgumentParser(description=__doc__)
    for name in ("compiler", "package", "stdlib"):
        parser.add_argument(f"--{name}", required=True, type=lambda path: Path(path).resolve(strict=True))
    with TemporaryDirectory(prefix="am-hag-session-") as directory:
        verify(parser.parse_args(), Path(directory))
    print("HAG user-manager identity and delegation verified on both interpreter routes without protocol traffic.")
