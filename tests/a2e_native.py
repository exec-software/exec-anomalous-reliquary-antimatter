#!/usr/bin/env python3
# Copyright (C) MMVIII - MMXXVI Execute Software.  All rights reserved.
# SPDX-License-Identifier: MIT
"""Exercise signed Antimatter functions in ANPG using a live Linux workspace and renderer."""

import argparse
from hashlib import sha256
from html import unescape
import json
from pathlib import Path
import re
import subprocess
import sys
import tempfile
import traceback

from elf_package import HOST, bridge, packaged_server, private_env, request


REVISION = "antimatter__workspace__valid_revision"
DEFAULT_PROFILE = "antimatter__preferences__default_profile"
ADDRESS = "antimatter__about_host__trusted_desktop_address"
TITLE = "antimatter__desktop__main_window_title"
EXECUTION = "anpg-native-nil"


def check_desktop(port, call):
    status, page = request(port, "GET", "/")
    assert status == 200, status
    title = re.search(r"<title>([^<]+)</title>", page.decode("utf-8"))
    assert title, "The Linux renderer did not supply a window title"
    base = unescape(title.group(1))
    url = f"http://{HOST}:{port}/"
    call("desktop", ADDRESS, True, url)
    call("desktop", ADDRESS, False, url.replace(HOST, "127.0.0.2"))
    call("desktop", ADDRESS, False, url[:-2] + "x/")
    call("desktop", TITLE, base, instance="")
    name = f"a2e-{port}"
    call("desktop", TITLE, f"{base} — {name}", instance=name)


def check_default_profile(port, call):
    fresh = bridge(port, "user:get")
    assert fresh == {"name": "", "pronouns": "", "about": "", "updatedAt": 0}
    assert type(fresh["updatedAt"]) is int
    expected = json.dumps(fresh, separators=(",", ":"))
    call("server", DEFAULT_PROFILE, expected)

    # A first partial edit must retain the other defaults. The signed
    # accessor must still return blank data after the Linux profile changes.
    saved = bridge(port, "user:set", {"name": "Fixture"})
    assert type(saved["updatedAt"]) is int and saved["updatedAt"] > 0
    assert saved == fresh | {"name": "Fixture", "updatedAt": saved["updatedAt"]}
    assert bridge(port, "user:get") == saved
    call("server", DEFAULT_PROFILE, expected)


def check_workspace(port, workspace, call):
    workspace.mkdir()
    note = workspace / "note.txt"
    original = "Original résumé ☀\r\n"
    edited = "Saved through the Linux bridge 🧪\n"
    note.write_bytes(original.encode())
    root = str(workspace)
    thread = "a2e-native-test"
    bridge(port, "conversations:save", {
        "version": 1,
        "threads": [{"id": thread, "title": "Native validation", "createdAt": 1, "messages": []}],
        "activeThreadId": thread,
    })
    picker = bridge(port, "workspace:begin-pick", thread)
    assert picker["mode"] == "path"
    assert bridge(port, "workspace:finish-pick", picker["id"], root) == root
    opened = bridge(port, "env:open", None, thread)
    assert opened["root"] == root
    target = (note.name, root, thread, opened["identity"])
    revisions = []
    for before, after in ((original, edited), (edited, original)):
        read = bridge(port, "env:read", *target)
        token = read["revision"]
        assert read["text"] == before and token == sha256(before.encode()).hexdigest()
        if not revisions:
            # A different hex digit would still pass the syntax check. Force
            # the guest to inspect all 64 bytes before rejecting the last one.
            invalid = token[:-1] + "g"
            call("server", REVISION, False, invalid)
            bridge(port, "env:write", *target, after, {"root": root, "revision": invalid}, status=422)
            assert note.read_bytes() == before.encode(), "Rejected write modified the workspace"
        call("server", REVISION, True, token)
        written = bridge(port, "env:write", *target, after, {"root": root, "revision": token})
        assert written["revision"] == sha256(after.encode()).hexdigest()
        assert note.read_bytes() == after.encode(), "Saved bytes differ from the requested edit"
        revisions.append(token)
    assert written["revision"] == revisions[0]
    return {"revisions": revisions, "invalid_write_status": 422, "restored": True}


def check_entries(linux, guest, archive, root, env, report):
    # Match complete program exits against the actual packaged interpreter.
    # The trace ties each observed exit to a verified image and edition.
    tests = [
        ("desktop", [], {}),
        ("desktop", ["/test/provider", "http://127.0.0.1:47156/", "--invalid"], {}),
        ("server", [], {}),
        ("server", [], {"ANTIMATTER_PORT": "0"}),
        ("server", [], {"ANTIMATTER_PORT": "invalid"}),
    ]
    results = report["entry_checks"] = []
    for role, args, config in tests:
        trace = root / f"entry-{len(results)}.jsonl"
        command = [linux / "bin/nilinterpreter", "--no-ai"]
        if role == "server":
            command.append("--memory-mode=safe")
        command.extend([linux / "share/antimatter" / (role + ".nil"), "--", *args])
        native = subprocess.run(command, cwd=root, env=env | config, capture_output=True, timeout=90)
        assert native.returncode == 2 and native.stdout and not native.stderr, native
        result = subprocess.run([guest / "a2e", "exec", archive, role, *args], cwd=root,
                                env=env | config | {"A2E_TRACE": str(trace)}, capture_output=True, timeout=60)
        assert (result.returncode, result.stdout, result.stderr) == (
            native.returncode, native.stdout, native.stderr), (native, result)
        admitted, entry = map(json.loads, trace.read_text().splitlines())
        assert admitted["event"] == "reliquary.admitted" and admitted["sha256"] == report["reliquary_sha256"]
        assert entry["event"] == "nil.executed" and entry["execution"] == EXECUTION
        assert entry["role"] == role and entry["function"] == "main"
        assert entry["sha256"] == report["linux_editions"][role]
        assert all(type(entry[key]) is int and entry[key] > 0
                   for key in ("steps", "calls", "reads", "patterns", "globals"))
        assert not {"args", "value", "stdout"} & entry.keys()
        results.append({**entry, "args": args, "environment": config, "exit_code": result.returncode,
                        "stdout": result.stdout.decode("utf-8"), "matches_linux": True})


def probe_entry(guest, archive, role, root, env):
    # With the required arguments supplied, insist on the first unavailable
    # service. Earlier failures must not count as reaching this boundary.
    if role == "desktop":
        expected = "webview.v1.configure"
        args = ["/test/provider", "http://127.0.0.1:47156/", "--smoke"]
    else:
        expected = "file.exists"
        args = []
        env = env | {"ANTIMATTER_RENDERER_DIR": "/test/renderer", "ANTIMATTER_STATE_DIR": "/test/state"}
    proc = subprocess.run([guest / "a2e", "exec", archive, role, *args], cwd=root,
                          env=env, capture_output=True, encoding="utf-8", timeout=60)
    diagnostic = proc.stderr.strip()
    barrier = re.fullmatch(
        r"a2e: unavailable interop \(guest status 15\) at (\S+) line (\d+), "
        r"INTEROP_CALL (\S+), (\d+) steps, (\d+) calls", diagnostic)
    assert proc.returncode == 1 and not proc.stdout and barrier, (role, diagnostic)
    symbol, line, target, steps, calls = barrier.groups()
    assert target == expected and min(int(line), int(steps), int(calls)) > 0, diagnostic
    return {"status": "blocked", "function": symbol, "line": int(line), "interop": target,
            "steps": int(steps), "calls": int(calls)}


def check(linux, guest, report, *, default_profile=False):
    archive = guest / "antimatter-next.re"
    originals = {role: sha256((linux / "share/antimatter" / f"{role}.nil").read_bytes()).hexdigest()
                 for role in ("server", "desktop")}
    report.update(linux_editions=originals, reliquary_sha256=sha256(archive.read_bytes()).hexdigest(), checks=[])
    with tempfile.TemporaryDirectory(prefix="antimatter-native-") as tmp:
        root = Path(tmp).resolve()
        env = private_env(root / "guest")

        check_entries(linux, guest, archive, root, env, report)
        report["entry_probes"] = {role: probe_entry(guest, archive, role, root, env) for role in originals}

        def call(role, function, expected, *args, instance=None):
            settings = env if instance is None else env | {"ANTIMATTER_INSTANCE": instance}
            command = [guest / "a2e", "call", archive, role, function, *args]
            result = subprocess.run(command, cwd=root, env=settings, capture_output=True,
                                    encoding="utf-8", timeout=60)
            if result.returncode:
                raise AssertionError(f"{function} exited {result.returncode}: {result.stderr.strip()}")
            receipt = json.loads(result.stdout)
            for key, value in (("execution", EXECUTION), ("role", role), ("function", function),
                               ("reliquary_sha256", report["reliquary_sha256"]),
                               ("sha256", originals[role]), ("value", expected)):
                actual = receipt.get(key)
                assert type(actual) is type(value) and actual == value, (function, key, actual, value)
            assert type(receipt["steps"]) is int and receipt["steps"] > 0, receipt
            assert type(receipt["calls"]) is int and receipt["calls"] > 0, receipt
            entry = {key: receipt[key] for key in ("role", "function", "value", "steps", "calls")}
            if instance is not None:
                entry["ANTIMATTER_INSTANCE"] = instance
            else:
                entry["args"] = list(args)
            report["checks"].append(entry)

        with packaged_server(linux, root, private_env(root / "server"), startup_timeout=90) as port:
            check_desktop(port, call)
            if default_profile:
                check_default_profile(port, call)
            report["workspace"] = check_workspace(port, root / "test workspace", call)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("pair", type=Path, metavar="PAIR", help="directory containing linux/ and anomalous/")
    parser.add_argument("--default-profile", action="store_true",
                        help="compare the signed empty profile with user:get before and after a first edit")
    parser.add_argument("--report", type=Path, help="write the guest results and Linux edition hashes as JSON")
    args = parser.parse_args()
    if not __debug__:
        parser.error("Python assertions must be enabled")
    report = {"status": "failed", "execution": EXECUTION}
    try:
        pair = args.pair.resolve(strict=True)
        check(pair / "linux", pair / "anomalous", report, default_profile=args.default_profile)
        report["status"] = "passed"
    except Exception as error:
        frame = traceback.extract_tb(error.__traceback__)[-1]
        report["error"] = f"{Path(frame.filename).name}:{frame.lineno} {type(error).__name__}: {str(error) or frame.line}"
    if args.report:
        args.report.parent.mkdir(parents=True, exist_ok=True)
        args.report.write_text(json.dumps(report, indent=2, ensure_ascii=False) + "\n", encoding="utf-8")
    if report["status"] == "failed":
        print(f"Native guest check failed at {report['error']}", file=sys.stderr)
        return 1
    print(f"{len(report['checks'])} ANPG function calls passed against the Linux renderer and workspace.")
    print(f"{len(report['entry_checks'])} guest main exits matched the Linux programs byte for byte.")
    print("Linux rejected the malformed revision, saved the edit and restored the original bytes.")
    return 0


if __name__ == "__main__":
    sys.exit(main())
