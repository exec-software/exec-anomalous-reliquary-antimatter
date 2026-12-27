"""Compare server state and loopback startup under Linux and its disposable probe."""

from contextlib import ExitStack
import fcntl
from hashlib import sha256
import json
import os
from pathlib import Path
import re
import socket
import stat
import subprocess
import tempfile
import time

from elf_package import launch, private_env


LOCK = "file.acquire_file_lock"
OPEN_ERROR = "file.acquire_file_lock: cannot open lock file"
BUSY_ERROR = "file.acquire_file_lock: lock is busy"
EXISTS_ERROR = "file.create_private_directory: entry already exists"
CATALOG = ("catalog", "catalog-seeded")
LOOPBACK = ("listener", "startup", *CATALOG)
CATALOG_TIME = 1_700_000_000_123
CATALOG_ROWS = [
    {"name": "archive", "kind": "directory", "size": 0, "modified_ms": CATALOG_TIME},
    {"name": "marker.txt", "kind": "file", "size": 4, "modified_ms": CATALOG_TIME},
]
SETTINGS_STOP = {"function": "nil__std__io__write_bytes_durable", "line": 609,
                 "interop": "file.write_bytes_durable"}
EMPTY_SETTINGS = b"ADKS1\0"


def inventory(root):
    # Only TMPDIR may create and remove a temporary projection. Include ctime
    # elsewhere to catch transient profile entries and replaced lock files.
    entries = {}
    for path in root.rglob("*"):
        info = path.lstat()
        entries[path.relative_to(root)] = (info.st_ino, info.st_mode,
                                           None if path == root / "tmp" else info.st_ctime_ns)
    return entries


def server_command(linux, root, port=None):
    env = private_env(root)
    env.update(ANTIMATTER_STATE_DIR=str(root / "state"),
               ANTIMATTER_RENDERER_DIR=str(linux / "share/antimatter/renderer"))
    if port is not None:
        if type(port) is not int or not 1 <= port <= 65535:
            raise AssertionError(f"Invalid reserved port: {port!r}")
        env["ANTIMATTER_PORT"] = str(port)
    return [linux / "bin/nilinterpreter", "--no-ai", "--memory-mode=safe",
            linux / "share/antimatter/server.nil", "--"], env


def listening(pid, port):
    # net/tcp lists the whole network namespace. Require an actual nonblocking
    # descriptor from this interpreter before trusting the kernel's LISTEN row.
    proc = Path("/proc") / str(pid)
    sockets = set()
    for descriptor in (proc / "fd").iterdir():
        try:
            target = os.readlink(descriptor)
            if not target.startswith("socket:["):
                continue
            info = (proc / "fdinfo" / descriptor.name).read_text()
        except FileNotFoundError:  # A descriptor closed between observations.
            continue
        flags = next(line.split()[1] for line in info.splitlines() if line.startswith("flags:"))
        if int(flags, 8) & os.O_NONBLOCK:
            sockets.add(target[8:-1])
    if sockets:
        endpoint = f"0100007F:{port:04X}"  # 127.0.0.1 in Linux /proc/net/tcp
        for line in (proc / "net/tcp").read_text().splitlines()[1:]:
            fields = line.split()
            if fields[1] == endpoint and fields[3] == "0A" and fields[9] in sockets:
                return True
    return False


def seed_catalog(downloads):
    downloads.parent.mkdir(mode=0o700)
    downloads.mkdir(mode=0o700)
    archive = downloads / "archive"
    archive.mkdir(mode=0o700)
    marker = downloads / "marker.txt"
    marker.write_bytes(b"A2E\n")
    marker.chmod(0o600)
    for path in (archive, marker):
        os.utime(path, ns=(CATALOG_TIME * 1_000_000,) * 2)


def linux_catalog(downloads):
    rows = []
    for path in sorted(downloads.iterdir()):
        info = path.lstat()
        assert info.st_uid == os.geteuid()
        if stat.S_ISREG(info.st_mode):
            assert info.st_nlink == 1 and path.read_bytes() == b"A2E\n"
            kind, size = "file", info.st_size
        else:
            assert stat.S_ISDIR(info.st_mode) and not any(path.iterdir())
            kind, size = "directory", 0
        rows.append(dict(name=path.name, kind=kind, size=size, modified_ms=info.st_mtime_ns // 1_000_000))
    return rows


def linux_listener(linux, root, port, *, startup=False, catalog=None):
    """Observe the real server's socket without connecting a client."""
    command, env = server_command(linux, root, port)
    downloads = root / "state/model-downloads"
    if catalog == "catalog-seeded":
        seed_catalog(downloads)
    # The guest chose the port in its private namespace. Use another fresh
    # namespace for Linux so the same port cannot collide with a host service.
    command = ["unshare", "--map-current-user", "--net", "--keep-caps", "sh", "-c",
               'ip link set lo up && exec "$@"', "sh", *command]
    with launch(command, root, env) as (process, _):
        deadline = time.monotonic() + 90
        while time.monotonic() < deadline:
            if process.poll() is not None:
                raise AssertionError(f"Linux server exited during startup with {process.returncode}")
            if listening(process.pid, port):
                assert not Path(f"/proc/{process.pid}/ns/net").samefile("/proc/self/ns/net")
                if startup:
                    # This fresh directory is created after the worker entropy
                    # request and workspace checks, before optional services.
                    try:
                        info = downloads.lstat()
                        if catalog:
                            # A preseeded directory alone says nothing about
                            # startup. The settings lock follows catalog recovery.
                            lock = (root / "state/dimension-settings/settings.lock").lstat()
                    except FileNotFoundError:
                        time.sleep(0.01)
                        continue
                    assert info.st_uid == os.geteuid() and info.st_mode == stat.S_IFDIR | 0o700, info
                    if catalog:
                        assert lock.st_uid == os.geteuid() and lock.st_mode == stat.S_IFREG | 0o600 and lock.st_nlink == 1
                        return linux_catalog(downloads)
                break
            time.sleep(0.01)
        else:
            raise AssertionError("Linux server did not reach the expected loopback startup stage")


def linux_exit(linux, scenario, root, port=None):
    """Run the packaged server only with a state failure or a held loopback port."""
    command, env = server_command(linux, root, port)
    state = root / "state"
    with ExitStack() as resources:
        if scenario == "occupied":
            # Reacquire the exact port from the completed probe. If another
            # process got there first, abort before launching the interpreter.
            held = resources.enter_context(socket.socket(socket.AF_INET, socket.SOCK_STREAM))
            held.bind(("127.0.0.1", port))  # No reuse options and no listen.
        elif scenario in ("shared", "busy"):
            state.mkdir()
            state.chmod(0o755 if scenario == "shared" else 0o700)
        else:
            raise AssertionError(f"Unsafe Linux state fixture: {scenario}")
        if scenario == "busy":
            lock = resources.enter_context((state / ".server.lock").open("xb"))
            (state / ".server.lock").chmod(0o600)
            fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
        before = inventory(root)
        result = subprocess.run(command, cwd=root, env=env, capture_output=True, timeout=90)
        after = inventory(root)
        if scenario == "occupied":
            assert result.returncode == 4 and not result.stderr, result
            assert result.stdout == f"Cannot listen on http://127.0.0.1:{port}\n".encode(), result
            # A fresh Linux state directory may only acquire its private lock.
            assert after.pop(Path("state"))[1] == stat.S_IFDIR | 0o700
            assert after.pop(Path("state/.server.lock"))[1] == stat.S_IFREG | 0o600
            assert (state / ".server.lock").stat().st_size == 0
        else:
            assert result.returncode == 3 and result.stdout and not result.stderr, (scenario, result)
        assert after == before, f"Linux changed the {scenario} state fixture"
        return result.returncode, result.stdout.decode("utf-8")


def check_catalog_stop(receipt):
    assert receipt["blocked"] == SETTINGS_STOP and type(receipt["blocked"]["line"]) is int, (
        "Unreviewed guest catalog startup barrier")
    before = receipt["before_journal"]
    assert set(before) == {"calls", "steps"} and all(
        type(before[k]) is int and 0 < before[k] < receipt[k] for k in ("steps", "calls")
    ), "Invalid pre-journal counters"


def check_catalog_pair(empty, seeded):
    # The journal uses fresh entropy. Only compare the deterministic work
    # done before that draw, including the guest's iteration over both rows.
    for receipt in (empty, seeded):
        check_catalog_stop(receipt)
    assert all(seeded["before_journal"][k] > empty["before_journal"][k] for k in ("calls", "steps")), (
        "The guest did not process the nonempty catalog before journal startup")


def check_clock(scenario, receipt, start_ms, end_ms):
    # The listener has a separate signed clock descriptor. A wall-time service
    # on any other state path does not authorize an ANPG monotonic read.
    clock = receipt["anpg"]
    if scenario not in LOOPBACK:
        assert clock == {"grants": ["edition_read"], "monotonic_ms": []}, receipt
        return
    assert clock["grants"] == ["edition_read", "clock_read"], clock
    # Updates schedule their first check before random.hex. Startup also
    # initializes the vault's cleanup deadline after the workspace check.
    samples = clock["monotonic_ms"]
    expected = 5 if scenario in CATALOG else 2 if scenario == "startup" else 1
    assert len(samples) == expected and set(clock) == {"grants", "monotonic_ms"}, clock
    assert all(type(sample) is int and start_ms <= sample <= end_ms for sample in samples), clock
    assert samples == sorted(samples), clock
    receipt["observed_monotonic_ms"] = {"before": start_ms, "after": end_ms}


def check_startup(rows, scenario="startup", handles=()):
    # The random worker identifier stays inside the task. Only its byte
    # count belongs in the public receipt.
    assert rows and rows[0] == {"operation": "random.hex", "bytes": 24, "error": ""}, (
        "expected a metadata-only receipt for the single entropy draw")
    assert type(rows[0]["bytes"]) is int
    # The packaged interpreter uses the same default PATH and stops at the
    # first regular executable. Discovery must never run the program.
    index = 1
    for candidate in (Path("/usr/bin/git"), Path("/bin/git")):
        found = candidate.is_file() and os.access(candidate, os.X_OK, effective_ids=True)
        assert index < len(rows) and rows[index] == {"operation": "file.is_executable",
                                                   "path": str(candidate), "value": int(found), "error": ""}
        assert type(rows[index]["value"]) is int
        index += 1
        if found:
            break
    # Workspace protection and the download catalog must see the same
    # directory identity. Its device and inode are specific to this fixture.
    workspace, catalog, probe, created = rows[index:index + 4]
    identity = workspace["value"]
    assert isinstance(identity, str) and re.fullmatch(r"[0-9]+:[1-9][0-9]*", identity)
    assert workspace == catalog == {"operation": "file.inspect_rooted_directory",
                                    "path": "/state", "value": identity, "error": ""}
    downloads = "/state/model-downloads"
    assert probe == {"operation": "file.probe_verified_rooted_path", "path": downloads,
                     "value": "missing", "error": ""}
    child = created["value"]
    assert isinstance(child, str) and re.fullmatch(r"[0-9]+:[1-9][0-9]*", child)
    assert child != identity and child.partition(":")[0] == identity.partition(":")[0]
    assert created == {"operation": "file.create_verified_rooted_private_directory",
                       "path": downloads, "value": child, "error": ""}
    tail = rows[index + 4:]
    if scenario in CATALOG:
        check_catalog(scenario, tail, identity, child, handles)
    else:
        assert not tail, "Ordinary startup used catalog-only services"


def catalog_services(scenario, identity, settings_id, settings_lock):
    """The v5 prefix through the exact empty settings checksum."""
    def service(operation, path, value, error="", **params):
        return dict(operation="file." + operation, path=path, value=value, error=error, **params)

    root = service("inspect_rooted_directory", "/state", identity)
    entries = CATALOG_ROWS if scenario == "catalog-seeded" else []
    settings = "/state/dimension-settings"
    lock = settings + "/settings.lock"
    return [
        service("list_verified_rooted_directory", "/state/model-downloads", entries, limit=4096),
        root,
        service("probe_verified_rooted_path", "/state/pensieve", "missing"),
        service("inspect_verified_rooted_directory", "/state/pensieve", 0,
                "file.inspect_verified_rooted_directory: cannot open the rooted directory without following links"),
        service("inspect_rooted_directory", "/share/antimatter/vendor/pensieve", 0,
                "file.inspect_rooted_directory: cannot open root directory"),
        root,
        service("probe_verified_rooted_path", "/state/ny-tools.json", "missing"),
        root,
        service("read_owned_rooted_snapshot", "/state/idle-compaction.json", 0,
                "file.read_rooted_snapshot: cannot open singly linked regular file", limit=4096),
        root,
        service("probe_verified_rooted_path", "/state/tasks.json", "missing"),
        service("exists", "/state/impulse-schedule.json", 0),
        {"operation": "random.bytes", "bytes": 16, "error": ""},
        root, root, {"operation": "file.is_private_directory", "value": 1, "error": ""}, root,
        service("probe_verified_rooted_path", settings, "missing"),
        service("create_verified_rooted_private_directory", settings, settings_id),
        service("inspect_verified_rooted_directory", settings, settings_id),
        service("is_private_directory", settings, 1),
        service("acquire_file_lock", lock, 0, OPEN_ERROR),
        service("acquire_file_lock", lock, settings_lock),
        {"operation": "checksum.sha256_hex", "bytes": len(EMPTY_SETTINGS),
         "value": sha256(EMPTY_SETTINGS).hexdigest(), "error": ""},
    ]


def check_catalog(scenario, rows, identity, child, handles):
    """Match the ordered v5 requests, including the original root identity."""
    assert len(rows) == 24, "Missing or additional catalog service requests"
    settings_id = rows[-6].get("value")
    assert isinstance(settings_id, str) and re.fullmatch(r"[0-9]+:[1-9][0-9]*", settings_id)
    assert settings_id not in (identity, child) and settings_id.partition(":")[0] == identity.partition(":")[0]
    settings_lock = rows[-2].get("value")
    assert type(settings_lock) is int and settings_lock > 0 and settings_lock not in handles
    expected = catalog_services(scenario, identity, settings_id, settings_lock)
    # Match numeric types and reject any added fields, including entropy data.
    assert json.dumps(rows, sort_keys=True) == json.dumps(expected, sort_keys=True), "Unexpected catalog service receipt"


def check_services(scenario, receipt, started_ms, finished_ms):
    # SDK file.exists reports only regular files. Directories always yield zero.
    fresh = scenario in ("fresh", "occupied", *LOOPBACK)
    locked = fresh or scenario == "private"
    expected = [
        ("file.exists", 0, ""),
        ("file.create_private_directory", int(fresh), "" if fresh else EXISTS_ERROR),
        ("file.is_private_directory", int(scenario != "shared"), ""),
    ]
    if scenario != "shared":
        expected.append((LOCK, 0, BUSY_ERROR if scenario == "busy" else OPEN_ERROR))
        # A successful handle is opaque and positive. Busy retries exclusive creation.
        expected.append((LOCK, None, "") if locked else (LOCK, 0, OPEN_ERROR))
    if locked:
        # Recovery checks for the absent conversations.json before attempting listen.
        expected.extend([("std_time.now", None, ""), ("file.exists", 0, "")])
    if scenario == "occupied":
        expected.append(("net.listen", 0, "net: Address already in use"))
    elif scenario in LOOPBACK:
        expected.extend([("net.listen", None, ""), ("net.set_blocking", 0, ""), ("net.watch", 1, ""),
                         ("file.exists", 0, "")])  # No saved update settings.
    services = receipt["services"]
    if scenario in ("startup", *CATALOG):
        services = services[:len(expected)]
    assert receipt["locked"] is locked and len(services) == len(expected), (scenario, receipt)
    lock = listener = port = None
    for row, (operation, value, error) in zip(services, expected):
        fields = {"operation", "value", "error"}
        if operation == "net.listen":
            fields.add("port")
        elif operation in ("net.set_blocking", "net.watch"):
            fields.update(("handle", "argument"))
        assert set(row) == fields, "Unexpected server service fields"
        assert row["operation"] == operation and row["error"] == error, (scenario, row)
        actual = row["value"]
        assert type(actual) is int and (actual > 0 if value is None else actual == value), (scenario, row)
        if operation == LOCK and not error:
            lock = actual
        elif operation == "std_time.now":
            assert started_ms <= actual <= finished_ms, (scenario, started_ms, actual, finished_ms)
        elif operation == "net.listen":
            port = row["port"]
            assert type(port) is int and 1 <= port <= 65535, row
            if scenario in LOOPBACK:
                assert receipt["network"] == "private-loopback", receipt
                assert lock is not None and actual != lock, "lock token reused for the listener"
                listener = actual
        elif operation in ("net.set_blocking", "net.watch"):
            assert type(row["handle"]) is int and row["handle"] == listener, row
            assert type(row["argument"]) is int and row["argument"] == value, row
    if scenario in ("startup", *CATALOG):
        check_startup(receipt["services"][len(expected):], scenario, (lock, listener))
    return port


def check(linux, guest, root, report, *, catalog=False):
    archive = guest / "antimatter-next.re"
    image = sha256(archive.read_bytes()).hexdigest()
    edition = sha256((linux / "share/antimatter/server.nil").read_bytes()).hexdigest()
    report.update(authority="Linux probe", role="server", sha256=edition,
                  reliquary_sha256=image, scenarios={})
    scenarios = ("shared", "busy", "fresh", "private", "occupied", "listener", "startup")
    for scenario in scenarios + (CATALOG if catalog else ()):
        returned = scenario in ("shared", "busy", "occupied")
        with tempfile.TemporaryDirectory(prefix=f"state-{scenario}-", dir=root) as tmp:
            work = Path(tmp)
            cwd = work / "guest"
            env = private_env(cwd)
            # The controller must use its own fixture even if a caller profile exists.
            profile = Path(env["XDG_STATE_HOME"]) / "unrelated-profile"
            profile.mkdir(mode=0o700)
            env["ANTIMATTER_STATE_DIR"] = str(profile)
            before = inventory(cwd)
            started_ms = time.time_ns() // 1_000_000
            start_tick = time.monotonic_ns() // 1_000_000
            result = subprocess.run([guest / "a2e", "probe", archive, "server", scenario],
                                    cwd=cwd, env=env, capture_output=True, timeout=60)
            end_tick = time.monotonic_ns() // 1_000_000
            finished_ms = time.time_ns() // 1_000_000
            assert result.returncode == (0 if returned else 1) and not result.stderr, (scenario, result)
            assert inventory(cwd) == before, f"Linux probe left profile files for {scenario}"
            receipt = json.loads(result.stdout)
            if scenario in CATALOG:
                assert set(receipt) == {
                    "anpg", "blocked", "calls", "event", "execution", "locked", "network", "reliquary_sha256",
                    "role", "scenario", "services", "sha256", "status", "steps", "before_journal",
                }, "Unexpected catalog probe fields"
            assert receipt["event"] == "linux.probe" and receipt["scenario"] == scenario, receipt
            assert receipt["execution"] == "anpg-native-nil", receipt
            assert receipt["role"] == "server" and receipt["sha256"] == edition, receipt
            assert receipt["reliquary_sha256"] == image, receipt
            assert all(type(receipt[k]) is int and receipt[k] > 0 for k in ("steps", "calls")), receipt
            check_clock(scenario, receipt, start_tick, end_tick)
            port = check_services(scenario, receipt, started_ms, finished_ms)
            if returned:
                assert receipt["status"] == "returned" and type(receipt["value"]) is int, receipt
                reference = linux_exit(linux, scenario, work / "linux", port)
                assert (receipt["value"], receipt["stdout"]) == reference, (receipt, reference)
                assert all(type(receipt[k]) is int and receipt[k] > 0 for k in ("globals", "patterns")), receipt
            else:
                assert receipt["status"] == "blocked" and "value" not in receipt, receipt
                if scenario == "listener":
                    assert receipt["blocked"] == {"function": "nil__std__security__random_hex",
                                                  "line": 49, "interop": "random.hex"}, receipt
                    linux_listener(linux, work / "linux", port)
                    receipt["matches_linux_listener"] = True
                elif scenario == "startup":
                    assert receipt["blocked"] == {"function": "nil__std__io__list_verified_rooted_directory",
                                                  "line": 158, "interop": "file.list_verified_rooted_directory"}, receipt
                    linux_listener(linux, work / "linux", port, startup=True)
                    receipt["matches_linux_listener"] = True
                    receipt["linux_model_downloads_private"] = True
                elif scenario in CATALOG:
                    check_catalog_stop(receipt)
                    receipt["catalog_stage"] = "settings-checksum"
                    entries = linux_listener(linux, work / "linux", port, startup=True, catalog=scenario)
                    listing = next(row for row in receipt["services"]
                                   if row["operation"] == "file.list_verified_rooted_directory")
                    assert entries == listing["value"], "Catalog metadata differs between the guest and Linux"
                    receipt["matches_linux_listener"] = True
                    receipt["linux_model_downloads_private"] = True
                    receipt["matches_linux_catalog"] = True
                else:
                    assert receipt["blocked"] == {"function": "nil__std__net__listen", "line": 53,
                                                  "interop": "net.listen"}, receipt
            report["scenarios"][scenario] = receipt
            if returned:
                report["scenarios"][scenario]["matches_linux"] = True
    if catalog:
        check_catalog_pair(*(report["scenarios"][scenario] for scenario in CATALOG))
