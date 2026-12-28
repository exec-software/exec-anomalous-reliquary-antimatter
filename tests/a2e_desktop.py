# Copyright (C) MMVIII - MMXXVI Execute Software.  All rights reserved.
# SPDX-License-Identifier: MIT
"""Compare desktop startup, WebView events and a fresh renderer setup against Linux."""

from hashlib import sha256
import json
import os
from pathlib import Path
import re
import shutil
import signal
import subprocess
import tempfile
import time

from a2e_state import inventory
from elf_package import SYSTEM_PATH, bridge, launch, packaged_server, private_env


PROVIDER = "lib/libnilwebview.so"
ADDRESS = "http://127.0.0.1:47156/"
DESKTOP_GRANTS = ["edition_read", "clock_read"]
PAGE_CHECK = "41798892166e2153a710b47882e95d6aafe75a220a681a2ec3b96a370772c192"
LOADED = "Antimatter WebView loaded the renderer and read application setup.\n"
BRIDGE_CHANNELS = ("setup:get", "surface:get", "surface:open-layout", "user:get")
PAIRED_TIMEOUT = 150


def paired_available(guest):
    return all(path.is_file() and os.access(path, os.X_OK)
               for path in (guest / "bin/nilinterpreter", guest / "bin/a2e"))


def desktop_command(linux, address):
    return [linux / "bin/nilinterpreter", "--no-ai", linux / "share/antimatter/desktop.nil",
            "--", linux / PROVIDER, address, "--smoke"]


def linux_exit(linux, root):
    # Match the controller's desktop arguments with the real packaged library.
    # private_env passes neither a display nor any existing desktop session.
    command = desktop_command(linux, ADDRESS)
    env = private_env(root)
    result = subprocess.run(command, cwd=root, env=env, capture_output=True, timeout=60)
    assert result.returncode == 1 and not result.stderr, result
    return result.returncode, result.stdout.decode("utf-8")


def run_window(command, cwd, env, expected, *, linux=False, timeout=60):
    tools = os.environ.get("X11_TEST_BIN")
    search = f"{tools}:{SYSTEM_PATH}" if tools else os.environ.get("PATH", SYSTEM_PATH)
    xvfb = shutil.which("xvfb-run", path=search)
    dbus = shutil.which("dbus-run-session", path=SYSTEM_PATH)
    if not xvfb or not dbus:
        raise AssertionError("Desktop probe requires dbus-run-session and xvfb-run")
    xvfb = Path(xvfb).absolute()
    # D-Bus services and Xvfb can write their own diagnostics. Capture only
    # the application's two streams, including the blocked window probe exit.
    # Let the test own the Xauthority directory. xvfb-run's exit trap
    # can otherwise fail during removal and mask the child's exit with 5.
    # Some wrappers split the -auth path at spaces. D-Bus and WebKit
    # also need a short runtime path before the provider starts.
    with tempfile.TemporaryDirectory(prefix="a2ex-", dir="/tmp") as runtime:
        env = env | {"PATH": f"{xvfb.parent}:{SYSTEM_PATH}", "XDG_RUNTIME_DIR": runtime}
        cookie = Path(runtime) / "Xauthority"
        cookie.touch(mode=0o600)
        wrapped = [dbus, "--", xvfb, "-a", "-f", str(cookie), "/bin/sh", "-c",
                   'exec "$@" >receipt.json 2>probe.stderr', "probe", *command]
        with launch(wrapped, cwd, env) as (process, _):
            code = process.wait(timeout=timeout)
            stderr = (cwd / "probe.stderr").read_bytes()
            assert code == expected, (code, stderr)
            stdout = (cwd / "receipt.json").read_bytes()
            if linux:
                # Direct WebKit can report software rendering warnings on Xvfb.
                return {"value": code, "stdout": stdout.decode("utf-8")}
            assert not stderr, stderr
            return json.loads(stdout)


def reference_bridge(port):
    # bridge() requires a successful HTTP response and a true application status.
    return {name: {"status": 200, "value": bridge(port, name, timeout=25)} for name in BRIDGE_CHANNELS}


def linux_smoke(linux, root, paired):
    # One new profile and one real server for both the bridge and the desktop.
    env = private_env(root) | {"MESA_SHADER_CACHE_DISABLE": "true", "GTK_A11Y": "none"}
    with packaged_server(linux, root, env, startup_timeout=90) as port:
        replies = reference_bridge(port) if paired else None
        setup = replies["setup:get"]["value"] if paired else bridge(port, "setup:get")
        assert setup["showOnStartup"] is True, setup
        command = desktop_command(linux, f"http://127.0.0.1:{port}/")
        reference = run_window(command, root, env, 0, linux=True)
        assert reference["stdout"] == LOADED, reference
        if paired:
            reference["bridge"] = replies
        return reference | {"setup": setup}


def check_clock(receipt, start_ms, end_ms, events):
    clock = receipt["anpg"]
    samples = clock["monotonic_ms"]
    assert clock["grants"] == DESKTOP_GRANTS and len(samples) == events, clock
    assert samples == sorted(samples) and all(type(t) is int and start_ms <= t <= end_ms for t in samples), clock
    # Ready and navigation precede script polling. Each retry sleeps 25 ms.
    assert all(b - a >= 25 for a, b in zip(samples[2:], samples[3:])), clock
    receipt["observed_monotonic_ms"] = {"before": start_ms, "after": end_ms}


class WebViewHistory:
    """Consume the guest's actual ordered service history, including every snapshot field."""

    def __init__(self, receipt):
        self.rows = iter(receipt["services"])
        self.sequence = 0
        self.operations = set()
        assert 0 <= self.call("configure") <= 7
        self.window = self.call("window")
        assert self.window > 0
        self.handles = {self.window}
        assert self.event(1, 0) == ""
        self.call("set_minimum_window_size", 1)

    def call(self, op, expected=None, **fields):
        row = next(self.rows, None)
        assert row and row["operation"] == "webview.v1." + op, (op, row)
        value = row["value"]
        assert row == {"operation": "webview.v1." + op, "error": "", "value": value, **fields}, row
        assert type(value) is (str if op == "event_text" else int), row
        assert expected is None or value == expected, (expected, row)
        return value

    def event(self, kind, operation):
        handle = self.call("poll")
        assert handle > 0 and handle not in self.handles, handle
        self.handles.add(handle)
        self.call("event_number", self.window, field="window")
        self.call("event_number", kind, field="kind")
        seq = self.call("event_number", field="sequence")
        assert seq > self.sequence, (seq, self.sequence)
        self.sequence = seq
        self.call("event_number", operation, field="operation")
        self.call("event_number", int(kind != 1), field="value_kind")
        for field in ("source_kind", "frame_kind", "failure_kind"):
            self.call("event_number", 0, field=field)
        payload = self.call("event_text", field="payload_json")
        for field in ("source_url", "source_origin", "detail"):
            self.call("event_text", "", field=field)
        self.call("release_event", 1)
        return payload

    def completion(self, op, kind, **fields):
        operation = self.call(op, **fields)
        assert operation > 0 and operation not in self.operations, operation
        self.operations.add(operation)
        return json.loads(self.event(kind, operation))

    def finish(self):
        assert not list(self.rows), "Unexpected trailing desktop services"


def check_window(receipt, start_ms, end_ms):
    assert receipt["status"] == "blocked" and "value" not in receipt, receipt
    check_clock(receipt, start_ms, end_ms, 1)
    WebViewHistory(receipt).finish()
    stop = receipt["blocked"]
    assert stop["interop"] == "webview.v1.navigate" and stop["function"] == "nilwebview__wv_navigate", stop
    assert type(stop["line"]) is int and stop["line"] > 0, stop


def check_address(address):
    match = re.fullmatch(r"http://127\.0\.0\.1:([1-9][0-9]{0,4})/", address)
    assert match and int(match[1]) <= 65535, address
    return address


def check_renderer(renderer, original, setup):
    address = check_address(renderer["address"])
    files = renderer["files"]
    # The renderer loads just its active modules. Match every delivered byte
    # to the original tree, which the pair comparison also checks after unpack.
    paths = {p.relative_to(original).as_posix(): p for p in original.rglob("*") if p.is_file()}
    assert "index.html" in files and files.keys() <= paths.keys(), files
    index = paths["index.html"].read_text(encoding="utf-8")
    scripts = re.findall(r'<script\b[^>]*\bsrc="/([^"]+)"', index)
    assert scripts and set(scripts) <= files.keys(), scripts
    for name, digest in files.items():
        assert sha256(paths[name].read_bytes()).hexdigest() == digest, name
    assert all(type(renderer[k]) is int for k in ("setup_requests", "requests", "rejected", "bytes")), renderer
    replies = renderer["setup_requests"]
    assert replies > 0 and renderer["rejected"] >= 0, renderer
    minimum = len(files) + replies + renderer["rejected"]
    assert minimum <= renderer["requests"] <= 512, renderer
    setup_bytes = json.dumps({"ok": True, "result": setup}, separators=(",", ":")).encode()
    delivered = sum(paths[name].stat().st_size for name in files) + replies * len(setup_bytes)
    # Repeated assets count once in the map and once per transfer on the wire.
    assert delivered <= renderer["bytes"] <= 64 << 20, renderer
    if minimum == renderer["requests"]:
        assert delivered == renderer["bytes"], renderer
    return address


def check_smoke_server(receipt, linux, reference):
    assert "paired_server" not in receipt, receipt
    data = linux / "share/antimatter"
    setup = receipt["setup"]
    assert setup["event"] == "nil.executed" and setup["execution"] == "anpg-native-nil", setup
    assert setup["role"] == "server" and setup["function"] == "antimatter__setup__default_setup", setup
    assert setup["sha256"] == sha256((data / "server.nil").read_bytes()).hexdigest(), setup
    assert all(type(setup[k]) is int and setup[k] > 0 for k in ("reads", "steps", "calls")), setup
    value = json.loads(setup["value"])
    assert value["showOnStartup"] is True and value == reference["setup"], (value, reference)
    return check_renderer(receipt["renderer"], data / "renderer", value)


def check_paired_server(receipt, linux, replies):
    assert "setup" not in receipt and "renderer" not in receipt, receipt
    server = receipt["paired_server"]
    assert server["execution"] == "linux-hosted-nil", server
    data = linux / "share/antimatter"
    for field, path in (("sha256", data / "server.nil"), ("interpreter_sha256", linux / "bin/nilinterpreter"),
                        ("index_sha256", data / "renderer/index.html")):
        assert server[field] == sha256(path.read_bytes()).hexdigest(), (field, server)
    assert server["health"]["status"] == 200 and server["health"]["token_verified"] is True, server
    assert server["reaped"] is True and server["state_removed"] is True, server
    assert type(server["returncode"]) is int and server["returncode"] == -signal.SIGTERM, server
    assert set(replies) == set(BRIDGE_CHANNELS) and replies["setup:get"]["value"]["showOnStartup"] is True
    # Canonical JSON distinguishes booleans and numbers that compare equal in Python.
    assert json.dumps(server["bridge"], sort_keys=True) == json.dumps(replies, sort_keys=True), (server, replies)
    return check_address(server["address"])


def check_guest_window(receipt, address, start_ms, end_ms):
    assert receipt["status"] == "returned" and receipt["network"] == "private-loopback", receipt
    assert type(receipt["value"]) is int and receipt["value"] == 0 and receipt["stdout"] == LOADED, receipt
    assert all(type(receipt[k]) is int and receipt[k] > 0 for k in ("globals", "patterns")), receipt
    # The last script result can fit the clock budget and still leave no
    # service request for close. Count the entire trace, including sleeps.
    assert len(receipt["services"]) <= 256, "Desktop exceeded the A2E service limit"

    history = WebViewHistory(receipt)
    assert history.completion("navigate", 3, address=address) == address
    history.call("show", 1)
    trials = []
    for _ in range(14):  # Two of the 16 clock samples cover readiness and navigation.
        result = history.completion("evaluate_function", 5, script_sha256=PAGE_CHECK)
        trials.append(result)
        if result == "ready":
            break
        assert result in ("Renderer not mounted", "Setup request pending"), result
        assert next(history.rows, None) == {"operation": "TIME_SLEEP", "ms": 25, "value": 0, "error": ""}
    else:
        raise AssertionError("The renderer never read application setup")
    history.call("close", 1)
    history.finish()
    check_clock(receipt, start_ms, end_ms, 2 + len(trials))
    receipt["page_checks"] = trials


def check_smoke(receipt, linux, reference, start_ms, end_ms):
    if receipt["scenario"] == "paired":
        address = check_paired_server(receipt, linux, reference["bridge"])
    else:
        address = check_smoke_server(receipt, linux, reference)
    check_guest_window(receipt, address, start_ms, end_ms)
    assert (receipt["value"], receipt["stdout"]) == (reference["value"], reference["stdout"]), reference
    receipt.update(matches_linux=True, linux=reference)


def check_headless(receipt, reference):
    assert receipt["status"] == "returned" and type(receipt["value"]) is int, receipt
    assert receipt["anpg"] == {"grants": DESKTOP_GRANTS, "monotonic_ms": []}, receipt
    assert (receipt["value"], receipt["stdout"]) == reference, (receipt, reference)
    assert all(type(receipt[k]) is int and receipt[k] > 0 for k in ("globals", "patterns")), receipt
    configure, = receipt["services"]
    assert configure["operation"] == "webview.v1.configure", configure
    assert type(configure["value"]) is int and configure["value"] == 0, configure
    assert configure["error"] == "webview: GTK4 display initialization failed", configure
    assert receipt["stdout"] == f"Cannot configure the Antimatter WebView: {configure['error']}\n", receipt
    receipt["matches_linux"] = True


def check(linux, guest, root, report, gui):
    archive = guest / "antimatter-next.re"
    image = sha256(archive.read_bytes()).hexdigest()
    edition = sha256((linux / "share/antimatter/desktop.nil").read_bytes()).hexdigest()
    provider = sha256((linux / PROVIDER).read_bytes()).hexdigest()
    assert sha256((guest / PROVIDER).read_bytes()).hexdigest() == provider, "WebView providers differ"
    report.update(authority="Linux probe", role="desktop", sha256=edition, provider_sha256=provider,
                  reliquary_sha256=image, scenarios={})
    scenarios = ["headless", "window", "smoke"] if gui else ["headless"]
    paired = gui and paired_available(guest)
    if paired:
        scenarios.append("paired")
    reference = None
    for scenario in scenarios:
        probe = "window" if scenario == "headless" else scenario
        command = [guest / "a2e", "probe", archive, "desktop", probe]
        # WebKit creates Unix-domain sockets under the private runtime directory.
        # Keep the prefix short enough for Linux's sockaddr_un path limit.
        with tempfile.TemporaryDirectory(prefix="d-", dir=root) as tmp:
            cwd = Path(tmp).resolve()
            env = private_env(cwd)
            profile = Path(env["XDG_STATE_HOME"]) / "unrelated-profile"
            profile.mkdir(mode=0o700)
            env["ANTIMATTER_STATE_DIR"] = str(profile)
            before = inventory(profile.parent)
            if scenario != "headless":
                if scenario == "smoke":
                    # Reuse this fresh Linux observation for both guest runs.
                    reference = linux_smoke(linux, cwd / "linux", paired)
                start_ms = time.monotonic_ns() // 1_000_000
                receipt = run_window(command, cwd, env, int(scenario == "window"),
                                     timeout=PAIRED_TIMEOUT if scenario == "paired" else 60)
                end_ms = time.monotonic_ns() // 1_000_000
                if scenario in ("smoke", "paired"):
                    check_smoke(receipt, linux, reference, start_ms, end_ms)
                else:
                    check_window(receipt, start_ms, end_ms)
            else:
                headless = linux_exit(linux, cwd / "linux")
                result = subprocess.run(command, cwd=cwd, env=env, capture_output=True, timeout=60)
                assert result.returncode == 0 and not result.stderr, result
                receipt = json.loads(result.stdout)
                check_headless(receipt, headless)
            assert inventory(profile.parent) == before, "Desktop probe modified the unrelated profile"
            assert not list(Path(env["TMPDIR"]).glob("a2e-*")), "Desktop probe left a guest projection"
            assert receipt["event"] == "linux.probe" and receipt["scenario"] == probe, receipt
            assert receipt["execution"] == "anpg-native-nil" and receipt["role"] == "desktop", receipt
            assert receipt["sha256"] == edition and receipt["reliquary_sha256"] == image, receipt
            assert all(type(receipt[k]) is int and receipt[k] > 0 for k in ("steps", "calls")), receipt
            report["scenarios"][scenario] = receipt
