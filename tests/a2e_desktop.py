"""Compare headless desktop startup and exercise the guest's disposable WebView under Xvfb."""

from hashlib import sha256
import json
import os
from pathlib import Path
import shutil
import subprocess
import tempfile
import time

from a2e_state import inventory
from elf_package import SYSTEM_PATH, launch, private_env


PROVIDER = "lib/libnilwebview.so"
ADDRESS = "http://127.0.0.1:47156/"
DESKTOP_GRANTS = ["edition_read", "clock_read"]


def linux_exit(linux, root):
    # Match the controller's desktop arguments with the real packaged library.
    # private_env passes neither a display nor any existing desktop session.
    command = [linux / "bin/nilinterpreter", "--no-ai", linux / "share/antimatter/desktop.nil",
               "--", linux / PROVIDER, ADDRESS, "--smoke"]
    env = private_env(root)
    result = subprocess.run(command, cwd=root, env=env, capture_output=True, timeout=60)
    assert result.returncode == 1 and not result.stderr, result
    return result.returncode, result.stdout.decode("utf-8")


def window_probe(command, cwd, env):
    tools = os.environ.get("X11_TEST_BIN")
    search = f"{tools}:{SYSTEM_PATH}" if tools else os.environ.get("PATH", SYSTEM_PATH)
    xvfb = shutil.which("xvfb-run", path=search)
    dbus = shutil.which("dbus-run-session", path=SYSTEM_PATH)
    if not xvfb or not dbus:
        raise AssertionError("Desktop probe requires dbus-run-session and xvfb-run")
    xvfb = Path(xvfb).absolute()
    env = env | {"PATH": f"{xvfb.parent}:{SYSTEM_PATH}"}
    # D-Bus services and Xvfb can write their own diagnostics. Capture only
    # the probe's two streams, including its expected nonzero blocked exit.
    wrapped = [dbus, "--", xvfb, "-a", "/bin/sh", "-c",
               'exec "$@" >receipt.json 2>probe.stderr', "probe", *command]
    with launch(wrapped, cwd, env) as (process, _):
        code = process.wait(timeout=60)
        stderr = (cwd / "probe.stderr").read_bytes()
        assert code == 1 and not stderr, (code, stderr)
        return json.loads((cwd / "receipt.json").read_bytes())


def check_window(receipt, start_ms, end_ms):
    assert receipt["status"] == "blocked" and "value" not in receipt, receipt
    # Ready is already waiting at the first poll, so the loop reads the clock once.
    clock = receipt["anpg"]
    assert clock["grants"] == DESKTOP_GRANTS and len(clock["monotonic_ms"]) == 1, clock
    sample = clock["monotonic_ms"][0]
    assert type(sample) is int and start_ms <= sample <= end_ms, (clock, start_ms, end_ms)
    receipt["observed_monotonic_ms"] = {"before": start_ms, "after": end_ms}

    configure, window, poll, *fields, release, minimum = receipt["services"]
    for row, op in ((configure, "configure"), (window, "window"), (poll, "poll"),
                    (release, "release_event"), (minimum, "set_minimum_window_size")):
        assert row["operation"] == "webview.v1." + op and row["error"] == "", row
        assert type(row["value"]) is int, row
    # The provider may report zero capabilities. The two SDK handles are distinct.
    assert 0 <= configure["value"] <= 7, configure
    assert window["value"] > 0 and poll["value"] > 0 and window["value"] != poll["value"], (window, poll)
    assert release["value"] == minimum["value"] == 1, (release, minimum)

    # The signed NIL copies each field of Ready (kind 1) before releasing the snapshot.
    numbers = [("window", window["value"]), ("kind", 1), ("sequence", None), ("operation", 0),
               ("value_kind", 0), ("source_kind", 0), ("frame_kind", 0), ("failure_kind", 0)]
    texts = ("payload_json", "source_url", "source_origin", "detail")
    assert len(fields) == len(numbers) + len(texts), fields
    for row, (name, expected) in zip(fields, numbers):
        assert row["operation"] == "webview.v1.event_number" and row["field"] == name and row["error"] == "", row
        value = row["value"]
        assert type(value) is int and (value > 0 if expected is None else value == expected), row
    for row, name in zip(fields[len(numbers):], texts):
        assert row == {"operation": "webview.v1.event_text", "field": name, "value": "", "error": ""}, row

    stop = receipt["blocked"]
    assert stop["interop"] == "webview.v1.navigate" and stop["function"] == "nilwebview__wv_navigate", stop
    assert type(stop["line"]) is int and stop["line"] > 0, stop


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
    command = [guest / "a2e", "probe", archive, "desktop", "window"]
    for scenario in (("headless", "window") if gui else ("headless",)):
        # WebKit creates Unix-domain sockets under the private runtime directory.
        # Keep the prefix short enough for Linux's sockaddr_un path limit.
        with tempfile.TemporaryDirectory(prefix="d-", dir=root) as tmp:
            cwd = Path(tmp).resolve()
            env = private_env(cwd)
            profile = Path(env["XDG_STATE_HOME"]) / "unrelated-profile"
            profile.mkdir(mode=0o700)
            env["ANTIMATTER_STATE_DIR"] = str(profile)
            before = inventory(profile.parent)
            if scenario == "window":
                start_ms = time.monotonic_ns() // 1_000_000
                receipt = window_probe(command, cwd, env)
                end_ms = time.monotonic_ns() // 1_000_000
                check_window(receipt, start_ms, end_ms)
            else:
                reference = linux_exit(linux, cwd / "linux")
                result = subprocess.run(command, cwd=cwd, env=env, capture_output=True, timeout=60)
                assert result.returncode == 0 and not result.stderr, result
                receipt = json.loads(result.stdout)
                check_headless(receipt, reference)
            assert inventory(profile.parent) == before, "Desktop probe modified the unrelated profile"
            assert receipt["event"] == "linux.probe" and receipt["scenario"] == "window", receipt
            assert receipt["execution"] == "anpg-native-nil" and receipt["role"] == "desktop", receipt
            assert receipt["sha256"] == edition and receipt["reliquary_sha256"] == image, receipt
            assert all(type(receipt[k]) is int and receipt[k] > 0 for k in ("steps", "calls")), receipt
            report["scenarios"][scenario] = receipt
