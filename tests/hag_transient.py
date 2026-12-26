#!/usr/bin/env python3
"""Exercise exclusive HAG transient creation and retirement with a private fake manager."""

from argparse import ArgumentParser
from contextlib import contextmanager
from hashlib import sha256
from pathlib import Path
from tempfile import TemporaryDirectory
import json
import os
import re
import select
import signal
import socket
import subprocess
import time

from elf_package import private_env, require_port_closed, unused_port
from hag_checkpoint import BASE_BYTES, exact_config, checked_bytes
from hag_host_pressure import synthetic_hwmon

ROOT = Path(__file__).resolve().parents[1]
UNIT = re.compile(r"antimatter-hag-[0-9a-f]{32}\.service")
CHANGED = "The HAG launch artifacts or service identity changed."
UNCERTAIN = "Retirement of the HAG service could not be verified."
BAD_ATTESTATION = "The HAG pre-exec cgroup attestation could not be verified."
BAD_LIMITS = "The owned HAG worker did not meet its cgroup containment limits."

MANAGER = r"""#!/usr/bin/python3
from hashlib import sha256
from pathlib import Path
import json
import os
import re
import select
import shutil
import signal
import socket
import subprocess
import sys
import time

root = Path(os.environ["HAG_FIXTURE_ROOT"])
scenario = os.environ["HAG_FIXTURE_MODE"]
mode = "retirement-still-populated" if scenario == "handoff-uncertain" else scenario
manager_data = root / "owned-unit.json"
args = sys.argv[1:]
program = Path(sys.argv[0]).name


def log(event, *facts):
    with (root / "manager-operations").open("a") as output:
        output.write(json.dumps([event, *facts]) + "\n")


def require(condition):
    if not condition:
        (root / "bad-manager-arguments").write_text(repr((program, args)))
        sys.exit(2)


def terminate_guest(pid):
    descriptor = os.pidfd_open(pid)
    try:
        require(os.readlink(f"/proc/{pid}/exe") == str(root / "payload/bin/beholdd"))
        signal.pidfd_send_signal(descriptor, signal.SIGTERM)
    finally:
        os.close(descriptor)


def write_facts(facts):
    staged = manager_data.with_suffix(f".{os.getpid()}.tmp")
    staged.write_text(json.dumps(facts))
    staged.replace(manager_data)


if program == "systemd-run":
    require(args[:7] == ["--user", "--quiet", "--collect", "--wait", "--pipe", "--service-type=exec", "--expand-environment=no"])
    unit = args[7].removeprefix("--unit=")
    require(re.fullmatch(r"antimatter-hag-[0-9a-f]{32}\.service", unit) is not None)
    description = f"Antimatter HAG {unit}"
    require(args[8] == f"--description={description}")
    properties = ["MemoryMax=6G", "MemoryHigh=5632M", "MemorySwapMax=0", "TasksMax=64", "CPUQuota=25%", "CPUAffinity=0 1",
                  "NoNewPrivileges=yes", "OOMPolicy=stop", "Restart=no", "RuntimeMaxSec=30", "TimeoutStopSec=65",
                  "KillMode=control-group", "UnsetEnvironment=BEHOLDD_HAG_PRIVATE_CGROUP"]
    separator = args.index("--")
    require(args[9:separator:2] == ["-p"] * len(properties) and args[10:separator:2] == properties)
    command = args[separator + 1:]
    require(command[:7] == ["/usr/bin/env", "HAG_TRACE_SUBMISSION=0", "HAG_SERVING_AUDIT=1", "RAYON_NUM_THREADS=1",
                             "OMP_NUM_THREADS=1", "OPENBLAS_NUM_THREADS=1", "TOKIO_WORKER_THREADS=1"])
    binary, config, port = str(root / "payload/bin/beholdd"), str(root / "profile/hag/config.yaml"), os.environ["HAG_FIXTURE_PORT"]
    require(command[7:] == ["/bin/sh", str(root / "payload/bin/hag-private-launch"), unit, binary, config, port,
                            "6442450944", "5905580032", "64", "25"])
    engine = [binary, "serve", "--config", config, "--host", "127.0.0.1", "--port", port]
    if scenario.startswith("handoff-"):
        require(sha256(Path(config).read_bytes()).hexdigest() == os.environ["HAG_FIXTURE_CONFIG_SHA"])
        require(Path(config).stat().st_mode & 0o777 == 0o600)
    log("create", unit)
    if mode == "collision":
        sys.exit(1)
    if mode == "lost-create-reply":
        os.kill(os.getpid(), signal.SIGTERM)
    require(not manager_data.exists())
    facts = {"Id": unit, "Description": description, "LoadState": "loaded", "Transient": "yes",
             "ActiveState": "inactive", "InvocationID": "", "Job": "", "MainPID": 0, "ControlPID": 0, "ControlGroup": "",
             "ExecStart": f"{{ path=/usr/bin/env ; argv[]={' '.join(command)} ; ignore_errors=no ; start_time=[n/a] ; stop_time=[n/a] ; pid=0 ; code=(null) ; status=0/0 }}"}
    child = None
    if mode == "cancel-before-ack":
        time.sleep(.2)
        facts.update({"Job": "47", "ActiveState": "activating"})
    else:
        child = subprocess.Popen(engine, cwd=root, stdout=subprocess.PIPE, stderr=subprocess.DEVNULL, text=True, start_new_session=True)
        (root / "test-child.pid").write_text(str(child.pid))
        require(select.select([child.stdout], [], [], 4)[0] and child.stdout.readline().strip() == "ready")
        child.stdout.close()
        group = f"/user.slice/user-fixture.slice/app.slice/{unit}"
        location = root / "cgroups" / group.lstrip("/")
        location.mkdir(parents=True)
        values = {"cgroup.procs": f"{child.pid}\n", "cgroup.events": "populated 1\nfrozen 0\n",
                  "memory.max": "6442450944\n", "memory.high": "5905580032\n", "memory.swap.max": "0\n",
                  "memory.current": "52428800\n", "memory.swap.current": "0\n", "pids.max": "64\n",
                  "cpu.max": "25000 100000\n", "memory.events": "high 0\noom 0\n", "pids.events": "max 0\n"}
        overrides = {"bad-quota": {"cpu.max": "26000 100000\n"}, "bad-memory-limit": {"memory.high": "5905580031\n"},
                     "bad-pids-limit": {"pids.max": "65\n"}, "task-event": {"pids.events": "max 1\n"}}
        values.update(overrides.get(mode, {}))
        for name, contents in values.items():
            (location / name).write_text(contents)
        if mode == "nested-group":
            (location / "extra-children").mkdir()
        proc = root / "proc" / str(child.pid)
        proc.mkdir()
        cpus = "0-2" if mode == "wrong-affinity" else "0-1"
        (proc / "status").write_text(f"Cpus_allowed_list:\t{cpus}\nNoNewPrivs:\t1\n")
        facts.update({"ActiveState": "active", "InvocationID": "a" * 32, "MainPID": child.pid, "ControlGroup": group})
        if mode == "replace-config":
            config = Path(engine[3])
            replacement = config.with_suffix(".replacement")
            replacement.write_bytes(config.read_bytes())
            replacement.chmod(0o600)
            replacement.replace(config)
    write_facts(facts)
    log("created", unit)
    if child is not None:
        baseline = 67108865 if mode == "bad-baseline" else 1234567
        attested_pid = child.pid + 1 if mode == "bad-attested-pid" else child.pid
        attested_group = group.replace("/app.slice/", "/outside/") if mode == "bad-attested-group" else group
        line = f"ANTIMATTER_HAG_ATTESTATION_V1 {unit} {attested_pid} {baseline} {attested_group}\n"
        if mode == "duplicate-attestation":
            line += line
        print(line[:22], end="", flush=True)
        time.sleep(.022)
        print(line[22:], end="", flush=True)
    until = time.monotonic() + 14
    while time.monotonic() < until:
        current = json.loads(manager_data.read_text())
        if current["ActiveState"] in {"inactive", "failed"}:
            break
        time.sleep(.015)
    if child is not None and mode != "retirement-still-populated" and child.poll() is not None:
        child.wait()
    sys.exit(0)

require(program == "systemctl" and args[0] == "--user")
if not manager_data.exists():
    require(args[1] == "show" and len(args) == 5)
    unit = args[4]
    require(re.fullmatch(r"antimatter-hag-[0-9a-f]{32}\.service", unit) is not None)
    print(f"Id={unit}\nLoadState=not-found\nActiveState=inactive\nMainPID=0\nControlPID=0\nJob=\nInvocationID=\nControlGroup=")
    sys.exit(1)
facts = json.loads(manager_data.read_text())
unit = facts["Id"]
if args[1] == "show":
    require(len(args) == 5 and args[2] == "--all" and args[3].startswith("--property=") and args[4] == unit)
    trace = (root / "manager-operations").read_text().splitlines()
    repeated = any(json.loads(line)[0] == "show" for line in trace)
    if mode == "stale-invocation" and repeated:
        facts["InvocationID"] = "b" * 32
    if mode == "foreign-mainpid" and facts["MainPID"] > 0:
        if repeated:
            terminate_guest(facts["MainPID"])
            group = root / "cgroups" / facts["ControlGroup"].lstrip("/")
            (group / "cgroup.events").write_text("populated 0\nfrozen 0\n")
            facts.update({"ActiveState": "failed", "MainPID": 0})
            write_facts(facts)
        else:
            facts["MainPID"] = int(os.environ["HAG_FIXTURE_FOREIGN_PID"])
    if mode == "wrong-description":
        facts["Description"] = "A different user unit"
    if mode == "limit-drift" and (root / "profile/worker-observed").exists() and facts["ActiveState"] == "active":
        location = root / "cgroups" / facts["ControlGroup"].lstrip("/")
        (location / "cpu.max").write_text("26000 100000\n")
    log("show", unit)
    sys.stdout.write("".join(f"{key}={value}\n" for key, value in facts.items()))
    if mode == "duplicate-unit-property":
        sys.stdout.write(f"ControlGroup={facts['ControlGroup']}\n")
    sys.exit(1 if facts["LoadState"] == "not-found" else 0)


def settled():
    facts.update({"ActiveState": "inactive", "Job": "", "MainPID": 0, "ControlPID": 0})
    write_facts(facts)


if args[1] == "cancel":
    require(args == ["--user", "cancel", "47"] and facts["Job"] == "47" and facts["MainPID"] == 0)
    log("cancel", 47)
    settled()
    sys.exit(0)
require(args == ["--user", "stop", unit] and facts["MainPID"] > 0)
log("stop", unit)
group = root / "cgroups" / facts["ControlGroup"].lstrip("/")
if mode == "retirement-still-populated":
    settled()
    sys.exit(0)
terminate_guest(facts["MainPID"])
deadline = time.monotonic() + 3
while time.monotonic() < deadline:
    with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as connection:
        if connection.connect_ex(("127.0.0.1", int(os.environ["HAG_FIXTURE_PORT"]))) != 0:
            break
    time.sleep(.01)
else:
    require(False)
if mode == "collect":
    shutil.rmtree(group)
    facts.update({"LoadState": "not-found", "ControlGroup": ""})
else:
    if mode == "retirement-replaced-cgroup":
        group.rename(group.with_suffix(".original"))
        group.mkdir()
    events = "populated 0\nfrozen 0\n"
    if mode == "retirement-conflicting-events":
        events += "populated 1\n"
    (group / "cgroup.events").write_text(events)
    (group / "cgroup.procs").write_text("")
settled()
"""


def build(args, scratch):
    executable = scratch / "fixture-beholdd"
    subprocess.run(["cc", "-Wall", "-Wextra", "-Werror", "-o", executable,
                    ROOT / "tests/fixtures/runtime_profile_llama.c"], check=True, timeout=10)
    pages = []
    for binary in (False, True):
        page = scratch / f"hag-transient-{binary}.nil"
        flags = ["--emit-binary-nil"] if binary else []
        subprocess.run([args.compiler, "--quiet", "--no-bundle", *flags, "-I", args.stdlib, "-I", args.web / "src", "-I",
                        ROOT / "backend", "-o", page, ROOT / "tests/hag_transient.matrix"], check=True, timeout=90)
        pages.append(page)
    return executable, pages


@contextmanager
def other_engine(executable, scratch):
    port = unused_port()
    with subprocess.Popen([executable, "serve", "--port", str(port)], cwd=scratch, stdout=subprocess.PIPE, text=True) as peer:
        try:
            assert select.select([peer.stdout], [], [], 4)[0] and peer.stdout.readline().strip() == "ready"
            yield peer, port
        finally:
            if peer.poll() is None:
                peer.terminate()


def exercise(args, executable, page, root, mode, *, use_occupied_port=False):
    root.mkdir(mode=0o700)
    profile, payload, cgroups, proc, sysfs = (root / name for name in ("profile", "payload", "cgroups", "proc", "sys"))
    for directory in (profile / "hag", payload / "bin", cgroups, proc):
        if directory.parent != root:
            directory.parent.mkdir(mode=0o700)
        directory.mkdir(mode=0o700)
    available = 12582911 if mode == "handoff-low-start" else 12582912
    (proc / "meminfo").write_text(f"MemAvailable: {available} kB\n")
    hwmon = synthetic_hwmon(sysfs)
    binary = payload / "bin/beholdd"
    binary.write_bytes(executable.read_bytes())
    binary.chmod(0o700)
    preexec = payload / "bin/hag-private-launch"
    preexec.write_bytes((ROOT / "scripts/hag-private-launch.sh").read_bytes())
    if mode == "bad-preexec":
        preexec.write_bytes(preexec.read_bytes() + b"\n")
    config = profile / "hag/config.yaml"
    model = profile / "hag/models/Qwen3-0.6B-Q8_0.gguf"
    expected_config = b"fixture: true\n"
    if mode.startswith("handoff-"):
        model.parent.mkdir(mode=0o700)
        checked_bytes(model)
        expected_config = exact_config(str(model), "/fixture/renderD128").encode()
    if not mode.startswith("handoff-") or mode in {"handoff-preexisting", "handoff-divergent"}:
        checked_bytes(config, expected_config if mode != "handoff-divergent" else b"Existing configuration\n")
    initial_config_inode = config.stat().st_ino if config.exists() else None
    launcher, controller = (root / name for name in ("systemd-run", "systemctl"))
    for tool in (launcher, controller):
        tool.write_text(MANAGER)
        tool.chmod(0o700)
    child_pid = root / "test-child.pid"

    with other_engine(executable, root) as (peer, other_port):
        port = other_port if use_occupied_port else unused_port()
        env = private_env(root) | {
            "HAG_FIXTURE_ROOT": str(root), "HAG_FIXTURE_PROFILE": str(profile), "HAG_FIXTURE_PAYLOAD": str(payload),
            "HAG_FIXTURE_CGROUPS": str(cgroups), "HAG_FIXTURE_PROC": str(proc), "HAG_FIXTURE_HWMON": str(hwmon),
            "HAG_FIXTURE_SYSFS": str(sysfs), "HAG_FIXTURE_MANAGER": str(launcher), "HAG_FIXTURE_CONTROLLER": str(controller),
            "HAG_FIXTURE_BINARY_BYTES": str(binary.stat().st_size), "HAG_FIXTURE_BINARY_SHA": sha256(binary.read_bytes()).hexdigest(),
            "HAG_FIXTURE_CONFIG_SHA": sha256(expected_config).hexdigest() if mode != "bad-config" else "0" * 64,
            "HAG_FIXTURE_MODEL_BYTES": str(len(BASE_BYTES)), "HAG_FIXTURE_MODEL_SHA": sha256(BASE_BYTES).hexdigest(),
            "HAG_FIXTURE_PORT": str(port), "HAG_FIXTURE_MODE": mode, "HAG_FIXTURE_FOREIGN_PID": str(peer.pid),
        }
        try:
            actual = subprocess.run([args.package / "bin/nilinterpreter", "--no-ai", "--memory-mode=safe", page], cwd=root,
                                    env=env, capture_output=True, text=True, timeout=18)
            assert actual.returncode == 0 and not (root / "bad-manager-arguments").exists(), (mode, actual)
            trace = root / "manager-operations"
            operations = [json.loads(line) for line in trace.read_text().splitlines()] if trace.exists() else []
            lines = actual.stdout.splitlines()
            assert peer.poll() is None
            with socket.create_connection(("127.0.0.1", other_port), timeout=2):
                pass
            assert not (root / "http-requests").exists()
            if mode.startswith("handoff-"):
                if mode in {"handoff-clean-retire", "handoff-preexisting", "handoff-runtime-device", "handoff-uncertain",
                            "handoff-active-edge", "handoff-low-active", "handoff-hot-active", "handoff-lost-active-sensor"}:
                    assert lines[0].startswith("owned ") and [op[0] for op in operations].count("stop") == 1, (lines, operations)
                    if mode == "handoff-uncertain":
                        assert lines[1].startswith("uncertain ") and config.read_bytes() == expected_config, lines
                    else:
                        assert lines[1].startswith("retired "), lines
                        assert config.exists() is (mode == "handoff-preexisting")
                        if mode == "handoff-preexisting":
                            assert config.stat().st_ino == initial_config_inode and config.read_bytes() == expected_config
                        errors = {
                            "handoff-runtime-device": "The verified HAG checkpoint, render device or startup configuration changed.",
                            "handoff-low-active": "HAG requires 4 GiB of available host memory.",
                            "handoff-hot-active": "HAG reached its CPU temperature limit.",
                            "handoff-lost-active-sensor": "HAG could not read host memory and CPU temperature safeguards.",
                        }
                        if mode in errors:
                            assert lines[-1] == errors[mode], (mode, lines)
                        else:
                            assert len(lines) == 2, (mode, lines)
                        require_port_closed(port)
                else:
                    assert not operations, operations
                    assert lines[0].startswith("refused ") or lines == ["cancelled before launch"], lines
                    if mode == "handoff-divergent":
                        assert config.stat().st_ino == initial_config_inode and config.read_bytes() == b"Existing configuration\n"
                    elif mode == "handoff-changed-config":
                        assert config.read_bytes() == expected_config and "changed before cleanup" in lines[0], lines
                    else:
                        assert not config.exists(), (mode, lines)
                    if mode == "handoff-low-start":
                        assert lines == ["refused HAG requires 12 GiB of available host memory."], lines
                    if mode == "handoff-no-start-sensor":
                        assert lines == ["refused HAG could not read host memory and CPU temperature safeguards."], lines
                assert model.read_bytes() == BASE_BYTES
            elif mode in {"normal", "collect"}:
                assert lines[0].startswith("owned ") and lines[1].startswith("retired ") and len(lines) == 2, lines
                unit, pid = lines[0].split()[1:]
                assert UNIT.fullmatch(unit) and pid == child_pid.read_text()
                assert [step for step in operations if step[0] != "show"] == [["create", unit], ["created", unit], ["stop", unit]]
                require_port_closed(port)
            elif mode == "cancel-before-ack":
                assert len(lines) == 1 and lines[0].startswith("retired "), lines
                unit = lines[0].split()[1]
                assert [step for step in operations if step[0] != "show"] == [["create", unit], ["created", unit], ["cancel", 47]]
                assert not child_pid.exists()
            elif mode in {"stale-invocation", "wrong-description", "duplicate-unit-property"}:
                assert lines[-2].startswith("uncertain ") and lines[-1] == CHANGED, lines
                assert all(operation[0] in {"create", "created", "show"} for operation in operations)
                with socket.create_connection(("127.0.0.1", port), timeout=2):
                    pass
            elif mode in {"bad-baseline", "bad-attested-pid", "bad-attested-group", "duplicate-attestation"}:
                assert lines[-2].startswith("uncertain ") and lines[-1] == BAD_ATTESTATION and not lines[0].startswith("owned "), lines
                assert not any(operation[0] == "stop" for operation in operations)
            elif mode in {"bad-quota", "bad-memory-limit", "bad-pids-limit", "task-event", "nested-group", "wrong-affinity"}:
                assert lines[0].startswith("retired ") and lines[-1] == BAD_LIMITS, lines
                assert [operation[0] for operation in operations].count("stop") == 1
                require_port_closed(port)
            elif mode == "limit-drift":
                assert lines[0].startswith("owned ") and lines[1].startswith("retired ") and lines[-1] == BAD_LIMITS, lines
                assert [operation[0] for operation in operations].count("stop") == 1
                require_port_closed(port)
            elif mode == "retirement-still-populated":
                assert lines[0].startswith("owned ") and lines[1].startswith("uncertain ") and lines[-1] == UNCERTAIN, lines
                assert [operation[0] for operation in operations].count("stop") == 1
                with socket.create_connection(("127.0.0.1", port), timeout=2):
                    pass
            elif mode in {"retirement-conflicting-events", "retirement-replaced-cgroup"}:
                assert lines[0].startswith("owned ") and lines[1].startswith("uncertain ") and lines[-1] == UNCERTAIN, lines
                assert [operation[0] for operation in operations].count("stop") == 1
                require_port_closed(port)
            elif mode == "foreign-mainpid":
                assert lines[0].startswith("retired ") and len(lines) == 2 and "owned listener" in lines[1], lines
                assert [operation[0] for operation in operations if operation[0] != "show"] == ["create", "created"]
                assert [operation[0] for operation in operations].count("show") >= 2
                require_port_closed(port)
            elif mode == "replace-config":
                assert lines[0].startswith("retired ") and lines[-1] == CHANGED, lines
                assert [operation[0] for operation in operations].count("stop") == 1
                require_port_closed(port)
            elif mode in {"collision", "lost-create-reply"}:
                assert lines[0].startswith("failed " if mode == "collision" else "uncertain "), lines
                assert [operation[0] for operation in operations] == ["create"]
            else:
                assert not operations, operations
                expected = CHANGED if mode in {"bad-config", "bad-preexec"} else "The HAG loopback port is already bound."
                assert lines == ["refused " + expected], lines
        finally:
            if child_pid.exists():
                pid = int(child_pid.read_text())
                try:
                    descriptor = os.pidfd_open(pid)
                    try:
                        if os.readlink(f"/proc/{pid}/exe") == str(binary):
                            signal.pidfd_send_signal(descriptor, signal.SIGTERM)
                    finally:
                        os.close(descriptor)
                except (ProcessLookupError, FileNotFoundError):
                    pass


def exercise_preexec(scratch):
    """Run the pinned shell checks over private proc and cgroup snapshots."""
    scratch.mkdir(mode=0o700)
    proc, cgroups = (scratch / name for name in ("proc", "cgroups"))
    proc.mkdir(mode=0o700)
    unit = "antimatter-hag-" + "a" * 32 + ".service"
    group = cgroups / "app.slice" / unit
    group.mkdir(parents=True)
    (proc / "cgroup").write_text(f"0::/app.slice/{unit}\n")
    (proc / "mountinfo").write_text(f"17 16 0:29 / {cgroups} rw - cgroup2 cgroup rw\n")
    (proc / "status").write_text("Cpus_allowed_list:\t0-1\nNoNewPrivs:\t1\n")
    original = (ROOT / "scripts/hag-private-launch.sh").read_text()
    test_script = scratch / "preexec"
    test_script.write_text(original.replace("/proc/self", str(proc)).replace("/sys/fs/cgroup", str(cgroups)))
    values = {"memory.max": "6442450944", "memory.high": "5905580032", "memory.swap.max": "0",
              "memory.current": "1234567", "memory.swap.current": "0", "pids.max": "64", "cpu.max": "25000 100000",
              "memory.events": "oom 0", "pids.events": "max 0"}
    for name, value in values.items():
        (group / name).write_text(value + "\n")
    binary = scratch / "fake-worker"
    binary.write_text("#!/bin/sh\nprintf '%s\\n' \"$@\" > \"$HAG_FIXTURE_EXEC\"\n")
    binary.chmod(0o700)
    trace = scratch / "worker-arguments"
    env = private_env(scratch / "environment") | {
        "HAG_FIXTURE_EXEC": str(trace), "HAG_FIXTURE_MEMBERS": str(group / "cgroup.procs"),
    }
    # The wrapper uses only a builtin and exec, so the private membership
    # fixture names the same process the pre-exec script checks.
    wrapper = r'printf "%s\n" "$$" > "$HAG_FIXTURE_MEMBERS"; exec /bin/sh "$@"'
    command = ["/bin/sh", "-c", wrapper, "fixture", test_script, unit, binary, scratch / "config.yaml", "6769",
               values["memory.max"], values["memory.high"], values["pids.max"], "25"]
    passed = subprocess.run(command, env=env, text=True, capture_output=True, timeout=10, check=True)
    members = (group / "cgroup.procs").read_text().strip()
    assert passed.stdout == f"ANTIMATTER_HAG_ATTESTATION_V1 {unit} {members} 1234567 /app.slice/{unit}\n", passed
    assert trace.read_text().splitlines() == [
        "serve", "--config", str(scratch / "config.yaml"), "--host", "127.0.0.1", "--port", "6769",
    ]
    trace.unlink()
    for name, malformed in (("memory.high", "5905580031"), ("cpu.max", "26000 100000"), ("memory.current", "67108865")):
        (group / name).write_text(malformed + "\n")
        denied = subprocess.run(command, env=env, text=True, capture_output=True, timeout=10, check=False)
        assert denied.returncode == 1 and not denied.stdout and "attestation failed" in denied.stderr and not trace.exists(), denied
        (group / name).write_text(values[name] + "\n")


if __name__ == "__main__":
    parser = ArgumentParser(description=__doc__)
    for name in ("package", "compiler", "stdlib", "web"):
        parser.add_argument(f"--{name}", required=True, type=lambda path: Path(path).resolve(strict=True))
    options = parser.parse_args()
    with TemporaryDirectory(prefix="am-hag-transient-") as directory:
        scratch = Path(directory)
        exercise_preexec(scratch / "preexec")
        binary, artifacts = build(options, scratch)
        exercise(options, binary, artifacts[0], scratch / "text-route", "normal")
        exercise(options, binary, artifacts[1], scratch / "binary-route", "collect")
        for mode in ("handoff-clean-retire", "handoff-preexisting", "handoff-cancel-prepared", "handoff-changed-checkpoint",
                     "handoff-changed-config", "handoff-changed-device", "handoff-runtime-device", "handoff-divergent",
                     "handoff-uncertain", "handoff-low-start", "handoff-no-start-sensor", "handoff-active-edge", "handoff-low-active",
                     "handoff-hot-active", "handoff-lost-active-sensor", "cancel-before-ack", "stale-invocation", "wrong-description", "foreign-mainpid",
                     "retirement-still-populated", "retirement-conflicting-events", "retirement-replaced-cgroup", "replace-config", "collision",
                     "lost-create-reply", "bad-config", "bad-preexec", "occupied", "bad-baseline", "bad-attested-pid",
                     "bad-attested-group", "duplicate-attestation", "bad-quota", "bad-memory-limit", "bad-pids-limit",
                     "task-event", "nested-group", "wrong-affinity", "duplicate-unit-property", "limit-drift"):
            exercise(options, binary, artifacts[1], scratch / mode, mode, use_occupied_port=mode == "occupied")
    print("Verified transient creation, exact synthetic ownership, queued cancellation, stopped/collected retirement and fail-closed stale evidence.")
