# Copyright (C) MMVIII - MMXXVI Execute Software.  All rights reserved.
# SPDX-License-Identifier: MIT
"""Compare server state and loopback startup under Linux and its disposable probe."""

from concurrent.futures import ThreadPoolExecutor
from contextlib import ExitStack
import ctypes
import fcntl
from hashlib import sha256
import json
import os
from pathlib import Path
import re
import select
import shutil
import socket
import stat
import struct
import subprocess
import sys
import tempfile
import time

from elf_package import launch, private_env


LOCK = "file.acquire_file_lock"
OPEN_ERROR = "file.acquire_file_lock: cannot open lock file"
BUSY_ERROR = "file.acquire_file_lock: lock is busy"
EXISTS_ERROR = "file.create_private_directory: entry already exists"
CATALOG = ("catalog", "catalog-seeded")
RELAY = ("relay", "relay-reopen")
ENGINE = ("engine", "engine-reopen")
MOVIE = ("movie", "movie-reopen")
HEALTH = ("health", "health-reopen")
HEALTH_SCHEMA = "a2e.linux.probe.v10"
PARTICLE_SCHEMA = "a2e.linux.probe.v11"
WITH_MOVIE = (*MOVIE, *HEALTH)
WITH_ENGINE = (*ENGINE, *WITH_MOVIE)
WITH_RELAY = (*RELAY, *WITH_ENGINE)
REOPEN = ("settings-reopen", "relay-reopen", "engine-reopen", "movie-reopen", "health-reopen")
SETTINGS = ("settings", "settings-reopen", *WITH_RELAY)
LISTING = (*CATALOG, *SETTINGS)
LOOPBACK = ("listener", "startup", *LISTING)
SDK_PATHS = ("/home/Desktop/exec-nil-framework/sdk/nilcompiler", "/home/exec-nil-framework/sdk/nilcompiler")
RELAY_MISSING = (*SDK_PATHS, "/state/model-download-location", "/state/goetic-preferences.json")
SEARCH_PATH = "/usr/bin:/bin"
BEHOLDD = ("/state/vendor/beholdd/bin/beholdd", "/usr/bin/beholdd", "/bin/beholdd")
MANIFEST = "/state/vendor/beholdd/manifest.json"
ENGINE_FILES = (*BEHOLDD, "/home/.beholdd/config.v2.yaml", MANIFEST,
                "/state/vendor/beholdd/share/config.example.yaml", "/state/vulkan-workload-selection.json")
MEDIA_FILES = ("/state/image-generation.json", "/state/audio-generation.json")
MOVIE_FILES = ("/state/movie-generator-binding.json", "/state/movie-comfy-binding.json",
               "/state/movie-video-endpoint-binding.json")
TOOL_PATHS = tuple(f"{folder}/{name}" for name in ("git", "gh") for folder in SEARCH_PATH.split(":"))
CATALOG_TIME = 1_700_000_000_123
CATALOG_ROWS = [
    {"name": "archive", "kind": "directory", "size": 0, "modified_ms": CATALOG_TIME},
    {"name": "marker.txt", "kind": "file", "size": 4, "modified_ms": CATALOG_TIME},
]
SETTINGS_STOP = {"function": "nil__std__io__write_bytes_durable", "line": 609,
                 "interop": "file.write_bytes_durable"}
# The split SDK adds two lines above the same declaration in io/file.ny.
SPLIT_SETTINGS_STOP = SETTINGS_STOP | {"line": 611}
INITIAL_BODY = b"ADKS1\x00"
MIGRATION_FIELDS = (b"co.antimatter.next", b"co.antimatter.next.settings", b"migration",
                    b"legacy-profile", b"preference", b"1", b"text", b"default")
MIGRATION_BODY = b"ADKS1\x01" + b"".join(struct.pack("<H", len(f)) + f for f in MIGRATION_FIELDS)
INITIAL_STORE = INITIAL_BODY + sha256(INITIAL_BODY).hexdigest().encode()
MIGRATION_STORE = MIGRATION_BODY + sha256(MIGRATION_BODY).hexdigest().encode()
IN_ACCESS, IN_CLOSE_NOWRITE, IN_MOVED_FROM, IN_MOVED_TO, IN_CREATE = 1, 0x10, 0x40, 0x80, 0x100
IN_ISDIR = 0x40000000
CHANGES = 0x02 | 0x04 | IN_MOVED_FROM | IN_MOVED_TO | IN_CREATE | 0x200 | 0x400 | 0x800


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


def listening(pid, port, expected_fd=None):
    # net/tcp lists the whole network namespace. Require an actual nonblocking
    # descriptor from this interpreter before trusting the kernel's LISTEN row.
    proc = Path("/proc") / str(pid)
    sockets = set()
    for descriptor in (proc / "fd").iterdir():
        if expected_fd is not None and descriptor.name != str(expected_fd):
            continue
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


def watch_catalog(resources, state, scenario):
    # Watch the parent before starting the interpreter. The fresh case must
    # observe Linux creating and enumerating its own model-downloads child.
    if scenario not in REOPEN:
        state.mkdir(mode=0o700)
    if scenario == "catalog-seeded":
        folder = state / "model-downloads"
        folder.mkdir(mode=0o700)
        (folder / "archive").mkdir(mode=0o700)
        (folder / "marker.txt").write_bytes(b"A2E\n")
        (folder / "marker.txt").chmod(0o600)
        for name in ("archive", "marker.txt"):
            os.utime(folder / name, ns=(CATALOG_TIME * 1_000_000,) * 2)
    libc = ctypes.CDLL(None, use_errno=True)
    fd = libc.inotify_init1(os.O_CLOEXEC | os.O_NONBLOCK)
    if fd < 0:
        raise OSError(ctypes.get_errno(), "could not open catalog observer")
    resources.callback(os.close, fd)
    mask = IN_ACCESS | IN_MOVED_TO if scenario in SETTINGS and scenario not in REOPEN else IN_ACCESS
    if libc.inotify_add_watch(fd, os.fsencode(state), mask) < 0:
        raise OSError(ctypes.get_errno(), "could not watch catalog parent")
    return fd


def notifications(fd):
    try:
        events = os.read(fd, 65536)
    except BlockingIOError:
        return
    offset = 0
    while offset < len(events):
        wd, mask, cookie, length = struct.unpack_from("=iIII", events, offset)
        offset += 16
        name = events[offset:offset + length].rstrip(b"\0")
        offset += length
        assert not mask & 0x4000, "catalog observation overflow"  # IN_Q_OVERFLOW
        yield wd, mask, cookie, name


def catalog_enumerated(mask, name):
    # getdents emits IN_ACCESS on the directory itself. Merely opening,
    # statting or syncing the directory is insufficient.
    return mask == IN_ISDIR | IN_ACCESS and name == b"model-downloads"


def watch_reopen(resources, fd, state):
    directory = state / "dimension-settings"
    # The previous interpreter is reaped. Check its lock was released,
    # then close this descriptor before starting the second interpreter.
    with (directory / "settings.lock").open("r+b") as lock:
        fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
    before = inventory(directory)
    folder = directory.lstat()
    assert set(before) == {Path("settings.bin"), Path("settings.lock")}
    assert (directory / "settings.bin").read_bytes() == MIGRATION_STORE
    libc = ctypes.CDLL(None, use_errno=True)
    wd = libc.inotify_add_watch(fd, os.fsencode(directory), IN_ACCESS | IN_CLOSE_NOWRITE | CHANGES)
    if wd < 0:
        raise OSError(ctypes.get_errno(), "could not watch reopened settings")

    def verify_unchanged():
        # Run after the second process exits, while inotify is still live.
        for target, mask, _, name in notifications(fd):
            assert target != wd or not mask & CHANGES, ("changed settings", mask, name)
        assert os.path.samestat(folder, directory.lstat()) and inventory(directory) == before
        assert (directory / "settings.bin").read_bytes() == MIGRATION_STORE

    resources.callback(verify_unchanged)
    return wd


def observe_publications(resources, process, fd, state, deadline, reopen=None):
    """Listen before checking the socket, since both publications can finish in milliseconds."""
    directory = state / "dimension-settings"
    target = directory / "settings.bin"
    libc = ctypes.CDLL(None, use_errno=True)
    watch = reopen
    initial = moved = None
    enumerated = accessed = False
    reads = 0
    while time.monotonic() < deadline:
        assert process.poll() is None, "Linux server exited before migration"
        if not select.select([fd], [], [], 0.1)[0]:
            continue
        for wd, mask, cookie, name in notifications(fd):
            if wd != watch:
                if catalog_enumerated(mask, name):
                    enumerated = True
                if mask == IN_ISDIR | IN_MOVED_TO and name == b"dimension-settings":
                    assert enumerated and watch is None
                    changes = IN_CREATE | IN_MOVED_FROM | IN_MOVED_TO | IN_ACCESS | IN_CLOSE_NOWRITE
                    watch = libc.inotify_add_watch(fd, os.fsencode(directory), changes)
                    if watch < 0:
                        raise OSError(ctypes.get_errno(), "could not watch settings publications")
                continue
            if reopen is not None:
                assert not mask & CHANGES, ("changed settings", mask, name)
                if name == b"settings.bin":
                    if mask == IN_ACCESS:
                        accessed = True
                    elif mask == IN_CLOSE_NOWRITE and accessed:
                        assert enumerated
                        return {"events": ["read"], "store_unchanged": True, "lock_reused": True}
            elif mask == IN_MOVED_FROM:
                assert initial is not None and moved is None and cookie and name != b"settings.bin"
                moved = cookie
            elif name == b"settings.bin" and mask == IN_CREATE:
                # The SDK links the initial inode without replacing a destination.
                assert initial is None
                initial = os.open(target, os.O_RDONLY | os.O_NONBLOCK | os.O_NOFOLLOW)
                resources.callback(os.close, initial)
            elif name == b"settings.bin" and mask == IN_ACCESS:
                assert initial is not None
                accessed = True
            elif name == b"settings.bin" and mask == IN_CLOSE_NOWRITE and accessed:
                # The observer retains its descriptor unread until replacement.
                # Linux reads the file on open and again before overwriting it.
                reads += 1
                accessed = False
            elif name == b"settings.bin" and mask == IN_MOVED_TO:
                # The SDK publishes its migration with a same-directory rename.
                assert initial is not None and moved == cookie and reads == 2
                info = os.fstat(initial)
                assert info.st_mode == stat.S_IFREG | 0o600 and info.st_uid == os.geteuid()
                result = {"events": ["create", "replace"], "reads_before_replace": reads,
                          "initial_verified": False}
                if os.path.samestat(info, target.lstat()):
                    # Scheduling can delay the observer until after the rename.
                    # The events still prove both publications, but the first
                    # file's bytes are no longer available for comparison.
                    assert info.st_nlink == 1 and os.read(initial, len(MIGRATION_STORE) + 1) == MIGRATION_STORE
                else:
                    assert info.st_nlink == 0 and os.read(initial, len(INITIAL_STORE) + 1) == INITIAL_STORE
                    result.update(initial_verified=True, initial_bytes=info.st_size,
                                  initial_sha256=sha256(INITIAL_STORE).hexdigest())
                return result
    raise AssertionError("Linux settings publication events missing")


def catalog_entries(directory, scenario):
    # Enumerate only after the independent read was observed, so this test
    # cannot satisfy its own watch. Compare the SDK's file/directory metadata.
    expected = ["archive", "marker.txt"] if scenario == "catalog-seeded" else []
    assert sorted(p.name for p in directory.iterdir()) == expected
    entries = []
    for name in expected:
        path = directory / name
        info = path.lstat()
        folder = name == "archive"
        assert info.st_uid == os.geteuid()
        assert info.st_mtime_ns // 1_000_000 == CATALOG_TIME
        if folder:
            assert stat.S_ISDIR(info.st_mode) and not any(path.iterdir()), info
        else:
            assert stat.S_ISREG(info.st_mode) and info.st_nlink == 1, info
            assert path.read_bytes() == b"A2E\n"
        entries.append({"name": name, "kind": "directory" if folder else "file",
                        "size": 0 if folder else info.st_size, "modified_ms": info.st_mtime_ns // 1_000_000})
    return entries


def linux_settings(pid, state):
    """Observe the actual migration snapshot and the interpreter's exclusive lock."""
    directory = state / "dimension-settings"
    try:
        folder = directory.lstat()
        assert folder.st_mode == stat.S_IFDIR | 0o700 and folder.st_uid == os.geteuid(), folder
        lock = (directory / "settings.lock").lstat()
        snapshot = directory / "settings.bin"
        info = snapshot.lstat()
    except FileNotFoundError:
        return None
    for node in (lock, info):
        assert node.st_mode == stat.S_IFREG | 0o600 and node.st_uid == os.geteuid(), node
    assert lock.st_size == 0 and lock.st_nlink == 1
    data = snapshot.read_bytes()
    # The initial zero-row snapshot may already have been replaced. Wait
    # for Linux's first persistent row and independently check its encoding.
    if data == INITIAL_STORE:
        return None
    assert info.st_nlink == 1 and data == MIGRATION_STORE, "Unexpected Linux migration snapshot"

    proc = Path("/proc") / str(pid)
    for descriptor in (proc / "fd").iterdir():
        try:
            if not os.path.samestat(descriptor.stat(), lock):
                continue
            details = (proc / "fdinfo" / descriptor.name).read_text()
        except FileNotFoundError:
            continue
        for line in details.splitlines():
            fields = line.split()
            if fields[:1] == ["lock:"] and fields[2:6] == ["FLOCK", "ADVISORY", "WRITE", str(pid)]:
                return {"private": True, "lock_held": True, "published_bytes": len(data),
                        "published_sha256": sha256(data).hexdigest(), "checksum_verified": True}
    return None


def tool_candidates():
    # Antimatter stops at the first executable for each name. Match Linux
    # even when Git or the optional GitHub client is absent.
    for name in ("git", "gh"):
        for folder in SEARCH_PATH.split(":"):
            path = Path(folder) / name
            executable = path.is_file() and os.access(path, os.X_OK, effective_ids=True)
            yield str(path), int(executable)
            if executable:
                break


def engine_witness(rows):
    """Check the actual post-relay Linux stat, open and effective-user access calls."""
    tools = []
    index = 0

    def take(syscall, path):
        nonlocal index
        assert index < len(rows) and rows[index][:2] == (syscall, path), f"Expected {syscall} for {path}"
        index += 1
        return rows[index - 1][2]

    for path in ENGINE_FILES:
        if path == MANIFEST:
            row = take("openat", path)
            flags = row.partition(")")[0].split("|")
            assert set(flags) == {"O_RDONLY", "O_NONBLOCK", "O_NOFOLLOW", "O_CLOEXEC"}
        else:
            row = take("newfstatat", path)
        assert "= -1 ENOENT " in row, f"Linux expected missing engine input {path}"
    for path, expected in tool_candidates():
        row = take("newfstatat", path)
        if "st_mode=S_IFREG|" in row:
            assert row.endswith("= 0")
            access = take("faccessat2", path)
            assert access.startswith("X_OK, AT_EACCESS)") and (access.endswith("= 0") or "= -1 EACCES " in access)
            found = int(access.endswith("= 0"))
        else:
            assert "= -1 ENOENT " in row or ("st_mode=" in row and row.endswith("= 0"))
            found = 0
        assert found == expected, f"Linux executable status changed for {path}"
        tools.append({"path": path, "value": found})
    for path in MEDIA_FILES:
        assert "= -1 ENOENT " in take("newfstatat", path), f"Linux expected missing media profile {path}"
    assert index == len(rows), "Unexpected extra Linux engine checks"
    return {"missing": [*ENGINE_FILES, *MEDIA_FILES], "manifest_no_follow": True, "tools": tools}


def profile_witness(rows, root, poll_ms):
    """Bind relative no-follow stats to the state directory opened by Linux."""
    opened, copies = set(), {}
    events = []
    for row in rows:
        close = re.fullmatch(r"close\((\d+)\)\s+= 0", row)
        if close:
            opened.discard(close[1])
            copies.pop(close[1], None)
            continue
        dup = re.fullmatch(r"fcntl\((\d+), F_DUPFD_CLOEXEC, 0\)\s+= (\d+)", row)
        if dup and dup[1] in opened:
            assert dup[2] not in opened and dup[2] not in copies
            copies[dup[2]] = dup[1]
            continue
        match = re.match(r'(newfstatat|openat)\((AT_FDCWD|\d+), "((?:\\x[\da-f]{2})+)", (.+)', row)
        if not match:
            continue
        call, base, quoted, details = match.groups()
        name = os.fsdecode(bytes.fromhex(quoted.replace("\\x", "")))
        if base in copies or name in ("universes", "node-agent"):
            assert name in ("universes", "node-agent"), "Unexpected Linux rooted lookup"
            assert call == "newfstatat" and copies.get(base) in opened, "Unbound Linux rooted lookup"
            assert re.search(r", AT_SYMLINK_NOFOLLOW\)\s+= -1 ENOENT ", details)
            events.append(("rooted", "/state/" + name))
        elif name == str(root / "state"):
            assert base == "AT_FDCWD"
            if call == "openat":
                flags, sep, fd = details.partition(")")
                assert sep and set(flags.split("|")) == {"O_RDONLY", "O_NOFOLLOW", "O_CLOEXEC", "O_DIRECTORY"}
                assert not opened and not copies and re.fullmatch(r"\s+= \d+", fd)
                opened.add(fd.split()[-1])
            else:
                assert "st_mode=S_IFDIR|0700," in details and re.search(r"AT_SYMLINK_NOFOLLOW\)\s+= 0$", details)
                events.append(("inspect" if opened else "private", "/state"))
        elif name.startswith(str(root / "state") + "/"):
            path = name[len(str(root)):]
            assert call == "newfstatat" and base == "AT_FDCWD" and re.search(r", 0\)\s+= -1 ENOENT ", details)
            events.append(("missing", path))
    assert not opened and not copies, "Linux profile lookup left an open directory"
    assert events == [("inspect", "/state"), ("rooted", "/state/universes"),
                      ("missing", "/state/desktop-avatar.json"), ("missing", "/state/features.json"),
                      ("private", "/state"), ("inspect", "/state"), ("rooted", "/state/node-agent"),
                      ("missing", "/state/local-providers.json")], "Unexpected Linux profile startup order"
    return {"missing": [p for op, p in events if op == "missing"],
            "rooted_missing": [p for op, p in events if op == "rooted"],
            "inspections": events.count(("inspect", "/state")), "private": True, "listener_poll_ms": poll_ms}


def movie_witness(rows):
    # Use the actual sequence of Linux calls. All three binding files
    # must be absent, and none of these checks should open a file.
    paths = []
    for call, path, details in rows:
        assert call == "newfstatat" and re.search(r", 0\)\s+= -1 ENOENT ", details), (
            f"Unexpected Linux movie lookup at {path}")
        paths.append(path)
    assert paths == list(MOVIE_FILES), "Unexpected Linux movie settings order"
    return {"missing": paths}


def health_request(port):
    return f"GET /healthz HTTP/1.1\r\nHost: 127.0.0.1:{port}\r\nConnection: close\r\n\r\n".encode("ascii")


# Create the client inside the new network namespace before the wrapper
# execs the server. Pass just this socket back to the test process. The
# controller can drive the client without changing a worker's namespace.
CLIENT_SETUP = """
import os, socket, sys
with socket.socket(socket.AF_UNIX) as link, socket.socket() as client:
    link.connect(sys.argv[1])
    socket.send_fds(link, [b'C'], [client.fileno()])
os.execvp(sys.argv[2], sys.argv[2:])
"""


def health_control(resources, command):
    # Keep the local socket name short even for a relocated build.
    tmp = resources.enter_context(tempfile.TemporaryDirectory(dir="/tmp"))
    handoff = resources.enter_context(socket.socket(socket.AF_UNIX))
    handoff.bind(str(Path(tmp) / "client"))
    handoff.listen(1)
    handoff.settimeout(15)
    return handoff, [sys.executable, "-I", "-B", "-c", CLIENT_SETUP, handoff.getsockname(), *command]


def start_health(resources, handoff, process, port, deadline):
    with handoff.accept()[0] as link:
        link.settimeout(5)
        pid, uid, _ = struct.unpack("3i", link.getsockopt(socket.SOL_SOCKET, socket.SO_PEERCRED, 12))
        assert pid == process.pid and uid == os.geteuid()
        assert not Path(f"/proc/{pid}/ns/net").samefile("/proc/self/ns/net")
        message, descriptors, flags, _ = socket.recv_fds(link, 1, 1, socket.MSG_CMSG_CLOEXEC)
        sockets = [resources.enter_context(socket.socket(fileno=fd)) for fd in descriptors]
        assert message == b"C" and not flags & socket.MSG_CTRUNC
        client, = sockets
    while not listening(pid, port):
        assert process.poll() is None and time.monotonic() < deadline, "Linux health listener unavailable"
        time.sleep(.01)
    client.settimeout(5)
    client.connect(("127.0.0.1", port))
    client.sendall(health_request(port))
    return client


def read_health(client, port, deadline):
    response = bytearray()
    while True:
        remaining = deadline - time.monotonic()
        assert remaining > 0, "Linux health response timeout"
        client.settimeout(remaining)
        part = client.recv(1025 - len(response))
        if not part:
            break
        response.extend(part)
        assert len(response) <= 1024, "Linux health response exceeded 1024 bytes"
    header, sep, body = response.partition(b"\r\n\r\n")
    assert sep and header.startswith(b"HTTP/1.1 200 ") and body == b"antimatter-next"
    request = health_request(port)
    return {"status": 200, "request_bytes": len(request), "request_sha256": sha256(request).hexdigest(),
            "response_bytes": len(response), "response_sha256": sha256(response).hexdigest(),
            "body_bytes": len(body), "body_sha256": sha256(body).hexdigest(), "client_eof": True}


def check_health_trace(rows, process, port, peer_port):
    """Require a live nonblocking listener and one client on the traced Linux server."""
    first = re.fullmatch(r"poll\(\[\{fd=(\d+), events=POLLIN\}\], 1, 100\)\s+= 1 "
                         r"\(\[\{fd=\1, revents=POLLIN\}\]\)", rows[0])
    assert first and listening(process.pid, port, int(first[1])), "Linux did not poll the health listener"
    listener = first[1]
    # Ignore unrelated file lookups, but require the precise socket order.
    sequence = iter(row for row in rows[1:] if row.startswith(("accept(", "getpeername(", "setsockopt(",
                                                              "poll(", "close(", "fcntl(")))

    def take(pattern):
        row = next(sequence, "")
        match = re.fullmatch(pattern, row)
        assert match, f"Unexpected Linux health operation {row!r}"
        return match

    peer = take(rf"accept\({listener}, NULL, NULL\)\s+= (\d+)")[1]
    assert peer != listener and int(peer) > 0
    take(rf"fcntl\({peer}, F_GETFD\)\s+= 0")
    take(rf"fcntl\({peer}, F_SETFD, FD_CLOEXEC\)\s+= 0")
    take(rf"fcntl\({peer}, F_GETFL\)\s+= 0x2 \(flags O_RDWR\)")
    take(rf"fcntl\({peer}, F_SETFL, O_RDWR\|O_NONBLOCK\)\s+= 0")
    take(rf"setsockopt\({peer}, SOL_TCP, TCP_NODELAY, \[1\], 4\)\s+= 0")
    address = take(rf"getpeername\({peer}, \{{sa_family=AF_INET, sin_port=htons\({peer_port}\), "
                   r'sin_addr=inet_addr\("([^"]+)"\)\}, \[128 => 16\]\)\s+= 0')[1]
    assert address in ("127.0.0.1", "".join(f"\\x{b:02x}" for b in b"127.0.0.1"))
    take(rf"accept\({listener}, NULL, NULL\)\s+= -1 EAGAIN \(Resource temporarily unavailable\)")
    take(rf"poll\(\[\{{fd={listener}, events=POLLIN\}}, \{{fd={peer}, events=POLLIN\}}\], 2, 100\)"
         rf"\s+= 1 \(\[\{{fd={peer}, revents=POLLIN\}}\]\)")
    take(rf"close\({peer}\)\s+= 0")
    take(rf"poll\(\[\{{fd={listener}, events=POLLIN\}}\], 1, 100\)\s+= 0 \(Timeout\)")
    return {"accepted_nonblocking": True, "no_delay": True, "listener_only_after_close": True}



def observe_relay(trace, process, root, port, deadline, *, engine=False, movie=False, client=None):
    """Compare syscall metadata from this Linux interpreter only. No entropy payloads."""
    # Wait for complete polls. Health covers the listener, the accepted
    # peer and the listener again after the HTTP reply and clean close.
    health = read_health(client, port, deadline) if client is not None else None
    polls = 3 if health else 2 if movie else 1
    while time.monotonic() < deadline:
        assert process.poll() is None, "Linux server exited before relay initialization"
        trace.seek(0)
        data = trace.read(1 << 20)
        assert len(data) < 1 << 20, "Linux startup trace overflow"
        if len(re.findall(rb"^poll\([^\n]+\n", data, re.MULTILINE)) >= polls:
            break
        time.sleep(0.01)
    else:
        raise AssertionError("Linux relay startup did not reach poll")

    draws = []
    checks = []
    lookups = []
    profile_rows = []
    tracked = (*ENGINE_FILES, *TOOL_PATHS, *MEDIA_FILES) + (MOVIE_FILES if movie else ())
    trace_rows = data.decode("ascii").splitlines()
    for index, row in enumerate(trace_rows):
        if row.startswith("poll("):
            if health:
                health.update(check_health_trace(trace_rows[index:], process, port, client.getsockname()[1]))
                break
            idle = re.compile(r"poll\(\[\{fd=(\d+), events=POLLIN\}\], 1, 100\)\s+= 0 \(Timeout\)")
            poll = idle.fullmatch(row)
            assert poll and listening(process.pid, port, int(poll[1])), "Linux did not poll the test listener"
            if movie:
                for later in trace_rows[index + 1:]:
                    assert not later.startswith(f"close({poll[1]})"), "Linux replaced its listener"
                    if later.startswith("poll("):
                        second = idle.fullmatch(later)
                        assert second and second[1] == poll[1], "Linux did not repeat the idle listener poll"
                        break
                else:
                    raise AssertionError("Missing second Linux poll")
            break
        if movie and lookups and lookups[-1][1] == MOVIE_FILES[-1]:
            profile_rows.append(row)
        if row.startswith("getrandom("):
            match = re.fullmatch(r"getrandom\(0x[\da-f]+, (0x[\da-f]+), (0x[\da-f]+|0)\)\s+= (0x[\da-f]+)", row)
            assert match, "Expected a raw, successful getrandom syscall"
            size, flags, result = (int(field, 0) for field in match.groups())
            assert size == result
            # NIL uses flags=0. Ignore libc's own GRND_NONBLOCK seed.
            if flags == 0:
                draws.append(size)
            continue
        if len(draws) != 3:
            continue
        # -xx always quotes path bytes, even if the parent contains quotes
        # or Unicode. Distinguish virtual paths from fixed system candidates.
        match = re.match(r'(newfstatat|openat|faccessat2)\(AT_FDCWD, "((?:\\x[\da-f]{2})+)", (.+)', row)
        if not match:
            continue
        call, quoted, details = match.groups()
        name = os.fsdecode(bytes.fromhex(quoted.replace("\\x", "")))
        if name.startswith(str(root) + "/"):
            path = name[len(str(root)):]
            if path in (*TOOL_PATHS, *BEHOLDD[1:]):
                raise AssertionError("A temporary file cannot stand in for a system executable")
        elif name in (*TOOL_PATHS, *BEHOLDD[1:]):
            path = name
        else:
            continue
        if call == "newfstatat" and path == "/runtime":
            assert "st_mode=S_IFDIR|0700," in details and details.endswith("= 0")
            checks.append(path)
        elif call == "newfstatat" and path in RELAY_MISSING:
            assert "= -1 ENOENT " in details, f"Unexpected Linux profile entry at {path}"
            checks.append(path)
        elif engine and path in tracked:
            assert checks == ["/runtime", "/runtime", *RELAY_MISSING], "Premature Linux engine check"
            lookups.append((call, path, details))
    assert draws == [24, 16, 8], draws
    assert checks == ["/runtime", "/runtime", *RELAY_MISSING], checks
    runtime = (root / "runtime").lstat()
    assert runtime.st_mode == stat.S_IFDIR | 0o700 and runtime.st_uid == os.geteuid()
    witness = {"random_bytes": draws, "runtime": "/runtime", "private": True, "listener_poll_ms": 100,
               "runtime_identity": f"{runtime.st_dev}:{runtime.st_ino}", "missing": checks[2:]}
    if movie:
        # Taking the last three checks separately preserves the v8 witness
        # and rejects movie lookups interleaved with engine discovery.
        assert engine and len(lookups) >= len(MOVIE_FILES)
        witness["movie"] = movie_witness(lookups[-len(MOVIE_FILES):])
        witness["profile"] = profile_witness(profile_rows, root, witness["listener_poll_ms"])
        witness["profile"].update(ready=int(bool(health)), second_poll=True)
        if health:
            witness["health"] = health
        lookups = lookups[:-len(MOVIE_FILES)]
    if engine:
        witness["engine"] = engine_witness(lookups)
    return witness


def linux_listener(linux, root, port, *, scenario="listener"):
    """Only the two health scenarios connect a client to the real server."""
    command, env = server_command(linux, root, port)
    # The guest chose the port in its private namespace. Use another fresh
    # namespace for Linux so the same port cannot collide with a host service.
    with ExitStack() as resources:
        if scenario in WITH_RELAY:
            runtime = (root / "runtime").lstat()
            tracer = shutil.which("strace", path=env["PATH"])
            if not tracer:
                raise AssertionError("Linux relay comparison requires strace with -D and raw getrandom")
            # Keep the interpreter PID for the independent socket and lock
            # checks. Raw getrandom prints lengths and flags, never bytes.
            trace = resources.enter_context(tempfile.NamedTemporaryFile(dir=root, mode="rb"))
            calls = "getrandom,newfstatat,poll"
            if scenario in WITH_ENGINE:
                assert env["ANTIMATTER_KEYRING"] == "off" and env["PATH"] == SEARCH_PATH
                calls += ",openat,faccessat2"
            if scenario in WITH_MOVIE:
                calls += ",fcntl,close"
            if scenario in HEALTH:
                calls += ",accept,getpeername,setsockopt"
            command = [tracer, "-qq", "-D", "-s", "4096", "-xx", "-e", "trace=" + calls,
                       "-e", "raw=getrandom", "-o", trace.name, "--", *command]
        if scenario in HEALTH:
            handoff, command = health_control(resources, command)
        command = ["unshare", "--map-current-user", "--net", "--keep-caps", "sh", "-c",
                   'ip link set lo up && exec "$@"', "sh", *command]
        state = root / "state"
        watch = watch_catalog(resources, state, scenario) if scenario in LISTING else None
        reopen = watch_reopen(resources, watch, state) if scenario in REOPEN else None
        enumerated = False
        process, _ = resources.enter_context(launch(command, root, env))
        deadline = time.monotonic() + 90
        client = start_health(resources, handoff, process, port, deadline) if scenario in HEALTH else None
        if scenario in SETTINGS:
            publications = observe_publications(resources, process, watch, state, deadline, reopen)
            enumerated = True
        if scenario in WITH_RELAY:
            relay = observe_relay(trace, process, root, port, deadline,
                                  engine=scenario in WITH_ENGINE, movie=scenario in WITH_MOVIE, client=client)
            if scenario in WITH_ENGINE:
                relay["engine"].update(keyring=env["ANTIMATTER_KEYRING"], search_path=env["PATH"])
            assert os.path.samestat(runtime, (root / "runtime").lstat()), "Linux replaced its runtime directory"
        while time.monotonic() < deadline:
            if process.poll() is not None:
                raise AssertionError(f"Linux server exited during startup with {process.returncode}")
            if listening(process.pid, port):
                assert not Path(f"/proc/{process.pid}/ns/net").samefile("/proc/self/ns/net")
                if scenario != "listener":
                    # The seeded directory exists before startup. Require a
                    # read notification before inspecting either catalog.
                    try:
                        info = (root / "state/model-downloads").lstat()
                    except FileNotFoundError:
                        time.sleep(0.01)
                        continue
                    assert info.st_uid == os.geteuid() and info.st_mode == stat.S_IFDIR | 0o700, info
                    if watch is not None:
                        enumerated = enumerated or any(catalog_enumerated(mask, name)
                                                       for _, mask, _, name in notifications(watch))
                        settings = linux_settings(process.pid, root / "state") if enumerated else None
                        if settings is not None:
                            entries = catalog_entries(root / "state/model-downloads", scenario)
                            if scenario in WITH_RELAY:
                                return entries, settings, publications, relay
                            return (entries, settings, publications) if scenario in SETTINGS else (entries, settings)
                        time.sleep(0.01)
                        continue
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


def check_catalog_stop(receipt, *, schema=HEALTH_SCHEMA):
    expected = (SETTINGS_STOP, SPLIT_SETTINGS_STOP) if schema == PARTICLE_SCHEMA else (SETTINGS_STOP,)
    assert receipt["blocked"] in expected and type(receipt["blocked"]["line"]) is int, (
        "Unreviewed guest catalog startup barrier")
    before = receipt["before_journal"]
    assert set(before) == {"calls", "steps"} and all(
        type(before[k]) is int and 0 < before[k] < receipt[k] for k in ("steps", "calls")
    ), "Invalid pre-journal counters"


def check_catalog_pair(empty, seeded, *, schema=HEALTH_SCHEMA):
    # The journal uses fresh entropy. Only compare the deterministic work
    # done before that draw, including the guest's iteration over both rows.
    for receipt in (empty, seeded):
        check_catalog_stop(receipt, schema=schema)
    assert empty["blocked"] == seeded["blocked"], "Catalog probes stopped at different declarations"
    assert all(seeded["before_journal"][k] > empty["before_journal"][k] for k in ("calls", "steps")), (
        "The guest did not process the nonempty catalog before journal startup")


def check_clock(scenario, receipt, start_ms, end_ms, *, schema=HEALTH_SCHEMA):
    # The listener has a separate signed clock descriptor. A wall-time service
    # on any other state path does not authorize an ANPG monotonic read.
    clock = receipt["anpg"]
    if scenario not in LOOPBACK:
        assert clock == {"grants": ["edition_read"], "monotonic_ms": []}, receipt
        return
    assert set(clock) == {"grants", "monotonic_ms"}, clock
    assert clock["grants"] == ["edition_read", "clock_read"], clock
    # Catalog initialization also includes idle compaction, the provider
    # session and the node controller after the update and vault deadlines.
    samples = clock["monotonic_ms"]
    # The sixth sample is taken at Goetic lookup (relay) or catalog
    # credentials initialization after disabling keyring access (engine).
    expected = {"listener": 1, "startup": 2}.get(scenario, 6 if scenario in WITH_RELAY else 5)
    if scenario in WITH_MOVIE:
        # Particle reads the monotonic clock once more per event-loop turn.
        # There are two turns in movie and three in health, including the
        # turn that reaches the next ungranted wait.
        assert schema in (HEALTH_SCHEMA, PARTICLE_SCHEMA), "Missing signed event-loop policy"
        particle = schema == PARTICLE_SCHEMA
        expected = (113 if particle else 110) if scenario in HEALTH else (77 if particle else 75)
    assert len(samples) == expected, clock
    assert all(type(sample) is int and start_ms <= sample <= end_ms for sample in samples), clock
    assert samples == sorted(samples), clock
    if scenario in MOVIE:
        after = 41 if schema == PARTICLE_SCHEMA else 40
        assert samples[after] - samples[after - 1] >= 100, "Guest listener wait returned early"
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
    workspace, catalog, probe = rows[index:index + 3]
    identity = workspace["value"]
    assert isinstance(identity, str) and re.fullmatch(r"[0-9]+:[1-9][0-9]*", identity)
    assert workspace == catalog == {"operation": "file.inspect_rooted_directory",
                                    "path": "/state", "value": identity, "error": ""}
    downloads = "/state/model-downloads"
    reopen = scenario in REOPEN
    assert probe == {"operation": "file.probe_verified_rooted_path", "path": downloads,
                     "value": "directory" if reopen else "missing", "error": ""}
    if reopen:
        private, created, parent = rows[index + 3:index + 6]
        assert private == {"operation": "file.is_private_directory", "path": downloads,
                           "value": 1, "error": ""} and type(private["value"]) is int
        assert parent == workspace
    else:
        created = rows[index + 3]
    child = created["value"]
    assert isinstance(child, str) and re.fullmatch(r"[0-9]+:[1-9][0-9]*", child)
    assert child != identity and child.partition(":")[0] == identity.partition(":")[0]
    assert created == {"operation": "file.inspect_rooted_directory" if reopen else
                                    "file.create_verified_rooted_private_directory",
                       "path": downloads, "value": child, "error": ""}
    tail = rows[index + (6 if reopen else 4):]
    if scenario == "startup":
        assert not tail, tail
        return

    check_catalog(scenario, tail, identity, child, handles)


def check_settings(rows, token, reopen):
    folder = "/state/dimension-settings"
    store = folder + "/settings.bin"

    def checksum(data):
        return {"operation": "checksum.sha256_hex", "bytes": len(data),
                "value": sha256(data).hexdigest(), "error": ""}

    def publication(data, replace):
        return {"operation": "file.write_bytes_durable", "path": store, "replace": replace,
                "bytes": len(data), "sha256": sha256(data).hexdigest(), "value": 1, "error": ""}

    private = {"operation": "file.is_private_regular_file", "path": store, "value": 1, "error": ""}
    saved = MIGRATION_STORE if reopen else INITIAL_STORE
    read = {"operation": "file.read_regular_bytes", "path": store, "limit": 262144,
            "bytes": len(saved), "sha256": sha256(saved).hexdigest(), "error": ""}
    held = {"operation": "file.file_lock_is_held", "handle": token, "value": 1, "error": ""}
    # Validate guest encoding and readback independently of the Linux files.
    # The compare-before-replace check must see the original generation.
    if reopen:
        expected = [private, read, checksum(MIGRATION_BODY), checksum(MIGRATION_STORE), *([held] * 5)]
    else:
        expected = [
            publication(INITIAL_STORE, False), private, read, checksum(INITIAL_BODY), checksum(INITIAL_STORE),
            held, held, held, held, checksum(MIGRATION_BODY), checksum(MIGRATION_STORE),
            {"operation": "file.is_private_directory", "path": folder, "value": 1, "error": ""},
            private, read, checksum(INITIAL_STORE), publication(MIGRATION_STORE, True), held, held,
        ]
    assert json.dumps(rows[:len(expected)], sort_keys=True) == json.dumps(expected, sort_keys=True), rows
    return rows[len(expected):]


def check_relay(rows, identities):
    # This task sees only the synthetic runtime and home. The server uses the
    # literal guest state root to derive its Goetic profile identifier.
    assert len(rows) >= 11, "Expected the complete relay startup sequence"
    runtime = rows[2]["value"]
    assert isinstance(runtime, str) and re.fullmatch(r"[0-9]+:[1-9][0-9]*", runtime)
    assert runtime not in identities and runtime.partition(":")[0] == identities[0].partition(":")[0]

    def search(pattern, value):
        # Recompute the SDK's offset/length pairs independently in bytes.
        match = re.fullmatch(pattern, value)
        result = [int(match is not None)]
        if match:
            for start, end in match.regs:
                result.extend((start, end - start))
        return {"operation": "regex.search", "pattern_bytes": len(pattern), "input_bytes": len(value),
                "start": 0, "full": True, "result": result, "error": ""}

    origin = b"https?://[A-Za-z0-9][A-Za-z0-9.-]*(:[0-9]{1,5})?/?"
    expected = [
        {"operation": "random.hex", "bytes": 8, "error": ""},
        {"operation": "file.is_private_directory", "path": "/runtime", "value": 1, "error": ""},
        {"operation": "file.inspect_rooted_directory", "path": "/runtime", "value": runtime, "error": ""},
        *({"operation": "file.is_executable", "path": path, "value": 0, "error": ""} for path in SDK_PATHS),
        {"operation": "file.exists", "path": "/state/model-download-location", "value": 0, "error": ""},
        {"operation": "checksum.sha256_hex", "bytes": 6, "value": sha256(b"/state").hexdigest(), "error": ""},
        {"operation": "file.exists", "path": "/state/goetic-preferences.json", "value": 0, "error": ""},
        # The empty endpoint misses, the default URL captures the port, then
        # the digits in the captured port match independently.
        search(origin, b""), search(origin, b"http://127.0.0.1:3000"), search(b"[0-9]{1,5}", b"3000"),
    ]
    assert json.dumps(rows[:len(expected)], sort_keys=True) == json.dumps(expected, sort_keys=True), "Unexpected relay replies"
    return rows[len(expected):]


def check_engine(rows):
    # These rows follow the third URL search. An optional manifest read
    # failed, so its error is reported without a payload or content digest.
    def absent(path):
        operation = "file.is_executable" if path in BEHOLDD else "file.exists"
        return {"operation": operation, "path": path, "value": 0, "error": ""}

    expected = [{"operation": "checksum.sha256_hex", "bytes": 6, "value": sha256(b"/state").hexdigest(),
                 "error": ""}]
    for path in ENGINE_FILES:
        if path == MANIFEST:
            expected.append({"operation": "file.read_regular_bytes", "path": path, "limit": 65536,
                             "error": "file.read_regular_bytes: cannot open a no-follow regular file"})
        else:
            expected.append(absent(path))
    expected.extend({"operation": "file.is_executable", "path": path, "value": value, "error": ""}
                    for path, value in tool_candidates())
    expected.extend(absent(path) for path in MEDIA_FILES)
    observed = rows[:len(expected)]
    assert json.dumps(observed, sort_keys=True) == json.dumps(expected, sort_keys=True), "Unexpected engine replies"
    return rows[len(expected):]


def check_movie(rows, workspace, health=False):
    def absent(path):
        return {"operation": "file.exists", "path": path, "value": 0, "error": ""}

    def missing(path):
        return {"operation": "file.probe_verified_rooted_path", "path": path, "value": "missing", "error": ""}

    # Time values are checked against the host interval in check_services.
    times = [{"operation": "std_time.now", "value": row["value"], "error": ""}
             for row in rows if row["operation"] == "std_time.now"]
    assert len(times) == (22 if health else 12)
    expected = [
        *(absent(path) for path in MOVIE_FILES),
        workspace, missing("/state/universes"), times[0],
        absent("/state/desktop-avatar.json"), absent("/state/features.json"),
        {"operation": "file.is_private_directory", "path": "/state", "value": 1, "error": ""},
        workspace, missing("/state/node-agent"), times[1],
        absent("/state/local-providers.json"), *times[2:6],
    ]
    if health:
        # The complete two-turn suffix is checked against the original
        # listener handle and port in check_health_services.
        assert len(rows) == len(expected) + 33
        rows = rows[:len(expected)]
    else:
        expected.extend([
            {"operation": "net.wait", "timeout_ms": 100, "value": 0, "error": ""},
            {"operation": "net.next_ready", "value": 0, "error": ""}, *times[6:],
        ])
    assert json.dumps(rows, sort_keys=True) == json.dumps(expected, sort_keys=True), "Unexpected movie replies"


def check_health_services(services):
    listen, = (row for row in services if row["operation"] == "net.listen")
    listener, port = listen["value"], listen["port"]
    assert type(listener) is int and listener > 0 and type(port) is int and 1 <= port <= 65535
    rows = services[-33:]
    peer = rows[2]["value"]
    locks = {row["value"] for row in services if row["operation"] == LOCK}
    assert type(peer) is int and peer > 0 and peer != listener and peer not in locks
    address = rows[6]["value"]
    match = re.fullmatch(r"127\.0\.0\.1:([1-9]\d{0,4})", address)
    assert match and int(match[1]) <= 65535 and int(match[1]) != port
    request = health_request(port)
    send = rows[24]
    assert type(send["value"]) is int and 0 < send["value"] <= 1024
    assert re.fullmatch("[0-9a-f]{64}", send["sha256"])

    def net(op, result, **fields):
        return {"operation": "net." + op, "value": result, "error": "", **fields}

    def socket_op(op, handle, argument, value):
        return net(op, value, handle=handle, argument=argument)

    def now(i):
        return {"operation": "std_time.now", "value": rows[i]["value"], "error": ""}

    expected = [
        net("wait", 1, timeout_ms=100), net("next_ready", listener * 8 + 1),
        socket_op("accept", listener, 0, peer), socket_op("set_blocking", peer, 0, 0),
        socket_op("set_no_delay", peer, 1, 1), now(5), socket_op("peer_address", peer, 0, address),
        socket_op("watch", peer, 1, 2), socket_op("accept", listener, 0, 0), net("next_ready", 0),
        *map(now, range(10, 16)),
        net("wait", 1, timeout_ms=100), net("next_ready", peer * 8 + 1),
        socket_op("receive", peer, 65536, len(request)), net("received", request.decode("ascii")),
        now(20), net("next_ready", 0), now(22), now(23),
        net("send_some", send["value"], status=200, sha256=send["sha256"], body_bytes=15,
            body_sha256=sha256(b"antimatter-next").hexdigest()),
        now(25), socket_op("unwatch", peer, 0, 1), socket_op("close", peer, 0, 1),
        *map(now, range(28, 33)),
    ]
    assert json.dumps(rows, sort_keys=True) == json.dumps(expected, sort_keys=True), "Unexpected guest HTTP exchange"



def catalog_services(scenario, identity, settings_id, settings_lock):
    """The ordered catalog prefix through lock acquisition or the first checksum."""
    def service(operation, path, value, error="", **params):
        return dict(operation="file." + operation, path=path, value=value, error=error, **params)

    root = service("inspect_rooted_directory", "/state", identity)
    entries = CATALOG_ROWS if scenario == "catalog-seeded" else []
    settings = "/state/dimension-settings"
    lock = settings + "/settings.lock"
    rows = [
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
    ]
    reopen = scenario in REOPEN
    if reopen:
        rows.append(service("probe_verified_rooted_path", settings, "directory"))
    else:
        rows.extend([service("probe_verified_rooted_path", settings, "missing"),
                     service("create_verified_rooted_private_directory", settings, settings_id)])
    rows.extend([service("inspect_verified_rooted_directory", settings, settings_id),
                 service("is_private_directory", settings, 1)])
    if not reopen:
        rows.append(service("acquire_file_lock", lock, 0, OPEN_ERROR))
    rows.append(service("acquire_file_lock", lock, settings_lock))
    if not reopen:
        rows.append({"operation": "checksum.sha256_hex", "bytes": len(INITIAL_BODY),
                     "value": sha256(INITIAL_BODY).hexdigest(), "error": ""})
    return rows


def check_catalog(scenario, rows, identity, child, handles):
    """Check the shared prefix, including the root identity and distinct settings lock."""
    reopen = scenario in REOPEN
    # The create service on first launch and the inspection on restart
    # occupy the same position. The remaining suffix varies by scenario.
    assert len(rows) >= (21 if reopen else 24), "Missing catalog service requests"
    settings_id = rows[18].get("value")
    assert isinstance(settings_id, str) and re.fullmatch(r"[0-9]+:[1-9][0-9]*", settings_id)
    assert settings_id not in (identity, child) and settings_id.partition(":")[0] == identity.partition(":")[0]
    token = rows[20 if reopen else 22].get("value")
    assert type(token) is int and token > 0 and token not in handles
    expected = catalog_services(scenario, identity, settings_id, token)
    # Match numeric types and reject any added fields, including entropy data.
    assert json.dumps(rows[:len(expected)], sort_keys=True) == json.dumps(expected, sort_keys=True), (
        "Unexpected catalog service receipt")
    if scenario in SETTINGS:
        remaining = check_settings(rows[len(expected):], token, reopen)
        if scenario in WITH_RELAY:
            remaining = check_relay(remaining, (identity, child, settings_id))
            if scenario in WITH_ENGINE:
                remaining = check_engine(remaining)
            if scenario in WITH_MOVIE:
                check_movie(remaining, expected[1], scenario in HEALTH)
                return
        assert not remaining, "Unexpected operation after startup checks"
    else:
        assert len(rows) == len(expected), "Additional catalog service requests"


def check_services(scenario, receipt, started_ms, finished_ms):
    # SDK file.exists reports only regular files. Directories always yield zero.
    fresh = scenario in ("fresh", "occupied", *LOOPBACK) and scenario not in REOPEN
    locked = fresh or scenario in ("private", *REOPEN)
    expected = [
        ("file.exists", 0, ""),
        ("file.create_private_directory", int(fresh), "" if fresh else EXISTS_ERROR),
        ("file.is_private_directory", int(scenario != "shared"), ""),
    ]
    if scenario in REOPEN:
        expected.append((LOCK, None, ""))
    elif scenario != "shared":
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
    if scenario in WITH_MOVIE:
        assert all(type(row["value"]) is int and started_ms <= row["value"] <= finished_ms
                   for row in services if row["operation"] == "std_time.now"), "Invalid profile wall clock"
    if scenario in ("startup", *LISTING):
        handles = [row["value"] for row in services[:len(expected)]
                   if row["operation"] in (LOCK, "net.listen") and not row["error"]]
        check_startup(services[len(expected):], scenario, handles)
        if scenario in HEALTH:
            check_health_services(services)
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
    return port


def check_relaunch(first, second):
    def identities(receipt):
        return {row["path"]: row["value"] for row in receipt["services"]
                if row["operation"] in ("file.inspect_rooted_directory",
                                        "file.inspect_verified_rooted_directory",
                                        "file.create_verified_rooted_private_directory") and not row["error"]}

    def capabilities(receipt):
        return {row["value"] for row in receipt["services"]
                if row["operation"] in (LOCK, "net.listen", "net.accept") and not row["error"] and row["value"]}

    original = identities(first)
    required = {"/state", "/state/model-downloads", "/state/dimension-settings"}
    if first["scenario"] in WITH_RELAY:
        required.add("/runtime")
    assert set(original) == required
    assert original == identities(second), "Guest did not reopen the same private directories"
    assert capabilities(first).isdisjoint(capabilities(second)), "Guest reused a handle after teardown"
    assert first["anpg"]["monotonic_ms"][-1] <= second["anpg"]["monotonic_ms"][0]
    assert first["settings"] == second["settings"]


def compare_movie(receipt, relay):
    # Compare the ordered settings and profile lookups separately from
    # engine discovery. The health control also completes an HTTP exchange.
    operations = receipt["services"]
    movie = relay.pop("movie")
    assert movie["missing"] == [row["path"] for row in operations if row.get("path") in MOVIE_FILES]
    receipt.update(linux_movie=movie, matches_linux_movie=True)
    profile = relay.pop("profile")
    last = next(i for i, row in enumerate(operations) if row.get("path") == MOVIE_FILES[-1])
    tail = operations[last + 1:]
    assert profile["missing"] == [row["path"] for row in tail if row["operation"] == "file.exists"]
    assert profile["rooted_missing"] == [row["path"] for row in tail
                                         if row["operation"] == "file.probe_verified_rooted_path"]
    assert profile["inspections"] == sum(row["operation"] == "file.inspect_rooted_directory"
                                          for row in tail)
    assert profile["private"] and any(row["operation"] == "file.is_private_directory"
                                      and row["value"] == 1 for row in tail)
    waits = [row for row in tail if row["operation"] == "net.wait"]
    assert profile["second_poll"] and all(profile["listener_poll_ms"] == row["timeout_ms"] for row in waits)
    if receipt["scenario"] in HEALTH:
        assert len(waits) == 2 and profile["ready"] == 1 and all(row["value"] == 1 for row in waits)
        control = relay.pop("health")
        request, = (row["value"].encode("ascii") for row in tail if row["operation"] == "net.received")
        sent, = (row for row in tail if row["operation"] == "net.send_some")
        expected = {"status": sent["status"], "response_bytes": sent["value"], "response_sha256": sent["sha256"],
                    "request_bytes": len(request), "request_sha256": sha256(request).hexdigest(),
                    "body_bytes": sent["body_bytes"], "body_sha256": sent["body_sha256"],
                    "accepted_nonblocking": True, "no_delay": True, "client_eof": True,
                    "listener_only_after_close": True}
        assert json.dumps(control, sort_keys=True) == json.dumps(expected, sort_keys=True), "Linux HTTP mismatch"
        receipt.update(linux_health=control, matches_linux_health=True)
    else:
        wait, = waits
        ready, = (row for row in tail if row["operation"] == "net.next_ready")
        assert profile["ready"] == wait["value"] == ready["value"] == 0

    receipt.update(linux_profile=profile, matches_linux_profile=True)


def compare_launch(linux, work, scenario, receipt, edition, image, bounds, *, schema):
    started_ms, finished_ms, start_tick, end_tick = bounds
    returned = scenario in ("shared", "busy", "occupied")
    assert ("first_launch" in receipt) == (scenario in REOPEN)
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
    assert ("call_limit" in receipt) == ("clock_limit" in receipt) == (scenario in WITH_MOVIE)
    if scenario in WITH_MOVIE:
        assert type(receipt["call_limit"]) is int and receipt["call_limit"] == 8192
        assert type(receipt["clock_limit"]) is int and receipt["clock_limit"] == (128 if scenario in HEALTH else 96)
    assert receipt["calls"] <= receipt.get("call_limit", 4096), "Exceeded guest call limit"
    assert ("settings" in receipt) == (scenario in SETTINGS), receipt
    assert ("keyring" in receipt) == ("search_path" in receipt) == (scenario in WITH_ENGINE)
    if scenario in WITH_ENGINE:
        assert receipt["keyring"] == "off" and receipt["search_path"] == SEARCH_PATH
    if scenario in LISTING:
        counts = receipt["before_journal"]
        assert set(counts) == {"steps", "calls"}
        assert all(type(n) is int and 0 < n < receipt[k] for k, n in counts.items()), counts
    check_clock(scenario, receipt, start_tick, end_tick, schema=schema)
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
        elif scenario in ("startup", *LISTING):
            if scenario == "startup":
                assert receipt["blocked"] == {"function": "nil__std__io__list_verified_rooted_directory",
                                              "line": 158, "interop": "file.list_verified_rooted_directory"}, receipt
            elif scenario in CATALOG:
                check_catalog_stop(receipt, schema=schema)
                receipt["catalog_stage"] = "settings-checksum"
            elif scenario in WITH_MOVIE:
                assert receipt["blocked"] == {"function": "nil__std__net__wait",
                                              "line": 369, "interop": "net.wait"}, receipt
            elif scenario in ENGINE:
                assert receipt["blocked"] == {"function": "nil__std__core___convert_try_to_f64",
                                              "line": 33, "interop": "convert.try_to_f64"}, receipt
            elif scenario in RELAY:
                assert receipt["blocked"] == {"function": "nil__std__security__keyring_lookup_begin",
                                              "line": 22, "interop": "keyring.lookup_begin"}, receipt
            else:
                assert receipt["blocked"] == {"function": "nil__std__security__random_hex",
                                              "line": 49, "interop": "random.hex"}, receipt
            reference = linux_listener(linux, work / "linux", port, scenario=scenario)
            if scenario in LISTING:
                entries, receipt["linux_settings"] = reference[:2]
                if scenario in SETTINGS:
                    receipt["linux_publications"] = reference[2]
                    assert (json.dumps(receipt["settings"], sort_keys=True) ==
                            json.dumps(receipt["linux_settings"], sort_keys=True)), receipt
                    receipt["matches_linux_settings"] = True
                if scenario in WITH_RELAY:
                    # Linux reaches poll. Compare the shared prefix only,
                    # extending it for the matching keyring-off environment.
                    relay = reference[3]
                    operations = receipt["services"]
                    assert relay["random_bytes"] == [row["bytes"] for row in operations
                                                     if row["operation"] in ("random.hex", "random.bytes")]
                    assert relay["missing"] == [row["path"] for row in operations
                                                if row.get("path") in RELAY_MISSING]
                    assert relay["private"] and any(row["operation"] == "file.is_private_directory"
                                                    and row.get("path") == relay["runtime"] and row["value"] == 1
                                                    for row in operations)
                    if scenario in WITH_ENGINE:
                        engine = relay.pop("engine")
                        assert (engine["keyring"], engine["search_path"]) == (receipt["keyring"], receipt["search_path"])
                        assert engine["missing"] == [row["path"] for row in operations
                                                     if row.get("path") in (*ENGINE_FILES, *MEDIA_FILES)]
                        # Ignore Git discovery before the relay. The later
                        # checks initialize the pull request tools.
                        last_search = max(i for i, row in enumerate(operations) if row["operation"] == "regex.search")
                        probes = [row for row in operations[last_search + 1:] if row.get("path") in TOOL_PATHS]
                        assert engine["tools"] == [{"path": row["path"], "value": row["value"]} for row in probes]
                        receipt.update(linux_engine=engine, matches_linux_engine=True)
                    if scenario in WITH_MOVIE:
                        compare_movie(receipt, relay)
                    receipt.update(linux_relay=relay, matches_linux_relay=True)
                listing, = (row for row in receipt["services"]
                            if row["operation"] == "file.list_verified_rooted_directory")
                assert listing["value"] == entries, (listing, entries)
                receipt["linux_catalog"] = {"enumerated": True, "entries": entries}
                receipt["matches_linux_catalog"] = True
            receipt["matches_linux_listener"] = True
            receipt["linux_model_downloads_private"] = True
        else:
            assert receipt["blocked"] == {"function": "nil__std__net__listen", "line": 53,
                                          "interop": "net.listen"}, receipt


def check(linux, guest, root, report, *, listing=LISTING, schema=HEALTH_SCHEMA):
    archive = guest / "antimatter-next.re"
    image = sha256(archive.read_bytes()).hexdigest()
    edition = sha256((linux / "share/antimatter/server.nil").read_bytes()).hexdigest()
    report.update(authority="Linux probe", role="server", sha256=edition,
                  reliquary_sha256=image, scenarios={})

    def run_scenario(scenario):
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
            bounds = (started_ms, finished_ms, start_tick, end_tick)
            if scenario in REOPEN:
                # Use two real Linux processes on the same profile. The first
                # listener is reaped before the original lock is reacquired.
                first = receipt["first_launch"]
                initial = scenario.removesuffix("-reopen")
                compare_launch(linux, work, initial, first, edition, image, bounds, schema=schema)
            compare_launch(linux, work, scenario, receipt, edition, image, bounds, schema=schema)
            if scenario in REOPEN:
                check_relaunch(first, receipt)
                if scenario in WITH_RELAY:
                    assert first["linux_relay"] == receipt["linux_relay"], "Linux relay runtime changed on restart"
                if scenario in WITH_ENGINE:
                    assert first["linux_engine"] == receipt["linux_engine"], "Linux engine lookup changed on restart"
                if scenario in WITH_MOVIE:
                    assert first["linux_movie"] == receipt["linux_movie"], "Linux movie lookup changed on restart"
                    assert first["linux_profile"] == receipt["linux_profile"], "Linux profile lookup changed on restart"
                if scenario in HEALTH:
                    # The Host header contains the dynamically allocated port.
                    for key in ("status", "response_bytes", "response_sha256", "body_bytes", "body_sha256"):
                        assert first["linux_health"][key] == receipt["linux_health"][key]
            if returned:
                receipt["matches_linux"] = True
            return receipt

    # Each worker owns its temporary tree, children, trace and watches. The
    # two launches of a reopen case always run in order in the same worker.
    scenarios = ("shared", "busy", "fresh", "private", "occupied", "listener", "startup", *listing)
    with ThreadPoolExecutor(max_workers=min(4, len(os.sched_getaffinity(0)))) as pool:
        results = dict(zip(scenarios, pool.map(run_scenario, scenarios), strict=True))
    if listing:
        check_catalog_pair(*(results[name] for name in CATALOG), schema=schema)
    if listing == LISTING:
        for scenario in REOPEN:
            initial = scenario.removesuffix("-reopen")
            assert results[scenario]["first_launch"]["before_journal"] == results[initial]["before_journal"]
        empty = results["catalog"]["before_journal"]
        seeded = results["catalog-seeded"]["before_journal"]
        assert seeded == {"steps": empty["steps"] + 83, "calls": empty["calls"] + 2}, (empty, seeded)
        assert results["settings"]["before_journal"] == empty
    report["scenarios"] = results
