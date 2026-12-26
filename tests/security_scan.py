#!/usr/bin/env python3
"""Exercise packaged Security scans, history, and exports with synthetic data."""

import argparse
import json
import os
from pathlib import Path
import secrets
import stat
import subprocess
import tempfile
import time
from urllib.parse import unquote, urlsplit

from desktop_about_window import windows_named, xprop
from desktop_client_chrome import geometry
from desktop_file_picker import select_path, selection
from desktop_snitch_records import activate, click, copy_contains
from desktop_window_actions import authority, reject, until
from elf_package import DEFAULT_PACKAGE, bridge, launch, packaged_server, private_env, require_port_closed, request, unused_port

PRIVATE_REVIEW_MARKER = "PRIVATE-SECURITY-REVIEW"
PRIVATE_REVIEW = f"  {PRIVATE_REVIEW_MARKER} 🧪\nKeep local <b>text</b>  "
AUTHORED_LOCATION = "quoted paths/report %#[é] <b>&| editor@news.example `.txt"


def write_private(path, source):
    descriptor = os.open(path, os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600)
    with os.fdopen(descriptor, "w", encoding="utf-8") as stream:
        stream.write(source)


def bind(port, exchange, thread, workspace):
    ticket = bridge(port, "workspace:begin-pick", thread)
    assert ticket["mode"] == "native"
    receipt = ticket["id"]
    write_private(exchange / "folder-reply", json.dumps({"id": receipt, "path": str(workspace), "error": ""}))
    assert bridge(port, "workspace:poll-pick", receipt) == {"done": True, "path": str(workspace)}


def start(port, thread, token):
    ticket = bridge(port, "security:scan", thread, {"modes": ["secrets"]}, token)
    assert isinstance(ticket, str) and len(ticket) == 48
    return ticket


def result(port, thread, receipt, token):
    return until(lambda: bridge(port, "security:poll", thread, receipt, token),
                 "Security scan finished", timeout=16)


def status_update(report, status):
    finding = report["findings"][0]
    return {"reportId": report["id"], "findingId": finding["id"], "status": status,
            "expectedStatus": finding["status"], "revision": report.get("revision", 1)}


def note_update(report, note, *, status=None):
    finding = report["findings"][0]
    return status_update(report, status or finding["status"]) | {"expectedNote": finding["note"], "note": note}


def verify_notes(port, report, token):
    maximum = "a" * 998 + "🧪"
    update = note_update(report, maximum)
    reject(port, "security:triage", 403, "primary", update, "a" * 48)
    reject(port, "security:triage", 422, "slow", update, token)
    for invalid in (
        update | {"note": "🧪" * 501},
        update | {"expectedNote": "x" * 1001},
        update | {"note": None},
        update | {"expectedNote": []},
        update | {"expectedNote": "stale note"},
        update | {"extra": "unexpected field"},
    ):
        reject(port, "security:triage", 422, "primary", invalid, token)
    assert bridge(port, "security:list", "primary", token)["reports"] == [report]

    added = bridge(port, "security:triage", "primary", update, token)
    assert added == report | {"revision": report["revision"] + 1,
                             "findings": [report["findings"][0] | {"note": maximum}, *report["findings"][1:]]}
    assert bridge(port, "security:triage", "primary", note_update(added, maximum), token) == added
    reject(port, "security:triage", 422, "primary", update, token)
    cleared = bridge(port, "security:triage", "mirror", note_update(added, ""), token)
    assert cleared["revision"] == added["revision"] + 1 and cleared["findings"][0]["note"] == ""
    replaced = bridge(port, "security:triage", "primary", note_update(cleared, PRIVATE_REVIEW, status="resolved"), token)
    assert replaced["revision"] == cleared["revision"] + 1
    assert replaced["findings"][0]["note"] == PRIVATE_REVIEW and replaced["findings"][0]["status"] == "resolved"
    stale = note_update(replaced, "should not replace an exact match") | {"expectedNote": PRIVATE_REVIEW.strip()}
    reject(port, "security:triage", 422, "primary", stale, token)

    legacy = bridge(port, "security:triage", "primary", status_update(replaced, "dismissed"), token)
    assert legacy["revision"] == replaced["revision"] + 1
    assert legacy["findings"][0]["note"] == PRIVATE_REVIEW and legacy["findings"][0]["status"] == "dismissed"
    assert bridge(port, "security:triage", "primary", status_update(legacy, "dismissed"), token) == legacy

    rescanned = result(port, "primary", start(port, "primary", token), token)
    assert rescanned["id"] != legacy["id"] and all(entry["note"] == "" and entry["status"] == "open" for entry in rescanned["findings"])
    assert bridge(port, "security:list", "primary", token)["reports"] == [rescanned, legacy]
    assert bridge(port, "security:remove", "primary", rescanned["id"], rescanned["revision"], token) is None
    return legacy


def begin_export(port, thread, report, token, format="json"):
    return bridge(port, "security:export", thread, report["id"], format, report["revision"], token)


def save_reply(exchange, receipt, path, parent_identity=None):
    if path is not None and parent_identity is None:
        parent = path.parent.stat()
        parent_identity = f"{parent.st_dev}:{parent.st_ino}"
    write_private(exchange / "folder-reply", json.dumps({"kind": "save", "id": receipt, "path": str(path) if path else None,
                                                         "parentIdentity": parent_identity or "", "error": ""}))


def verify_exports(port, root, exchange, project, synthetic, report, token):
    exports = root / "exports"
    exports.mkdir()
    destination = exports / "new report.json"
    arguments = ("primary", report["id"], "json", report["revision"])
    reject(port, "security:export", 403, *arguments, "a" * 48)
    reject(port, "security:export", 400, *arguments, str(destination), token)
    reject(port, "security:export", 422, "slow", report["id"], "json", report["revision"], token)
    reject(port, "security:export", 422, "primary", report["id"], "html", report["revision"], token)
    reject(port, "security:export", 422, "primary", report["id"], "json", report["revision"] - 1, token)

    ticket = begin_export(port, "primary", report, token)
    sent = json.loads((exchange / "folder-request").read_text(encoding="utf-8"))
    assert sent["kind"] == "save" and sent["id"] == ticket
    assert sent["suggestedName"] == f"security-{report['id']}.json"
    assert bridge(port, "security:poll-export", ticket, token) == {"done": False, "path": None}
    reject(port, "security:poll-export", 403, ticket, "a" * 48)
    reject(port, "security:poll-export", 422, "b" * 48, token)
    reject(port, "workspace:choose-file", 422, None, token)
    reject(port, "workspace:poll-file", 422, ticket, token)
    reject(port, "workspace:poll-pick", 422, ticket)
    save_reply(exchange, ticket, destination)
    assert bridge(port, "security:poll-export", ticket, token) == {"done": True, "path": str(destination)}
    reject(port, "security:poll-export", 422, ticket, token)
    assert stat.S_IMODE(destination.stat().st_mode) == 0o600
    exported = destination.read_text(encoding="utf-8")
    payload = json.loads(exported)
    assert payload["id"] == report["id"] and payload["revision"] == report["revision"]
    assert payload["limitations"] == report["limitations"]
    assert payload["findings"] == [
        {key: item[key] for key in ("file", "line", "mode", "rule", "severity", "description", "status")}
        for item in report["findings"]
    ]
    assert str(project) not in exported and "fingerprint" not in exported.lower()
    assert PRIVATE_REVIEW_MARKER not in exported and all(value not in exported for value in synthetic.values())

    formatted = {}
    for format, extension in (("markdown", "md"), ("sarif", "sarif")):
        path = exports / ("review." + extension)
        receipt = begin_export(port, "primary", report, token, format)
        request = json.loads((exchange / "folder-request").read_text(encoding="utf-8"))
        assert request["suggestedName"] == f"security-{report['id']}.{extension}"
        save_reply(exchange, receipt, path)
        assert selection(port, "security:poll-export", receipt, token) == str(path)
        assert stat.S_IMODE(path.stat().st_mode) == 0o600
        formatted[format] = path.read_text(encoding="utf-8")
        assert str(project) not in formatted[format]
        assert PRIVATE_REVIEW_MARKER not in formatted[format] and all(value not in formatted[format] for value in synthetic.values())

    markdown = formatted["markdown"]
    assert markdown.startswith("# Security scan: Confirmed workspace\n")
    line, = (line for line in markdown.splitlines() if "quoted paths" in line)
    escaped_location = AUTHORED_LOCATION.replace("|", "\\|")
    assert line == "| high | GitHub token | " + chr(96) * 2 + f" {escaped_location}:1 " + chr(96) * 2 + " | open |"
    assert " | dismissed |" in markdown and " | Notes |" not in markdown
    sarif = json.loads(formatted["sarif"])
    assert sarif["version"] == "2.1.0"
    run, = sarif["runs"]
    assert run["invocations"][0]["executionSuccessful"] is False
    assert len(run["tool"]["driver"]["rules"]) == len(synthetic)
    for result, finding in zip(run["results"], report["findings"], strict=True):
        location = result["locations"][0]["physicalLocation"]
        uri = urlsplit(location["artifactLocation"]["uri"])
        assert not any((uri.scheme, uri.netloc, uri.query, uri.fragment))
        assert unquote(uri.path) == finding["file"] and location["region"]["startLine"] == finding["line"]
        assert result["ruleId"] == finding["rule"] and result["properties"] == {"triage": finding["status"]}
        assert "partialFingerprints" not in result and "fingerprints" not in result
    assert run["results"][0]["suppressions"] == [{"kind": "external", "justification": "Dismissed during review."}]
    assert "%C3%A9" in formatted["sarif"] and "%25%23%5B" in formatted["sarif"]

    def rejected(candidate):
        receipt = begin_export(port, "primary", report, token)
        save_reply(exchange, receipt, candidate)
        reject(port, "security:poll-export", 422, receipt, token)

    rejected(destination)
    assert destination.read_text(encoding="utf-8") == exported
    symlink = exports / "link.json"
    symlink.symlink_to(destination)
    rejected(symlink)
    assert symlink.is_symlink() and destination.read_text(encoding="utf-8") == exported

    created = begin_export(port, "primary", report, token)
    competing = exports / "created-after-selection.json"
    save_reply(exchange, created, competing)
    competing.write_text("Existing user content", encoding="utf-8")
    reject(port, "security:poll-export", 422, created, token)
    assert competing.read_text(encoding="utf-8") == "Existing user content"
    direct = root / "real-parent"
    direct.mkdir()
    alias = root / "parent-alias"
    alias.symlink_to(direct, target_is_directory=True)
    rejected(alias / "redirected.json")
    assert list(direct.iterdir()) == []

    moved = begin_export(port, "primary", report, token)
    save_reply(exchange, moved, direct / "moved.json")
    direct.rename(root / "previous-parent")
    direct.mkdir()
    reject(port, "security:poll-export", 422, moved, token)
    assert not (direct / "moved.json").exists() and not (root / "previous-parent" / "moved.json").exists()

    cancelled = begin_export(port, "primary", report, token)
    save_reply(exchange, cancelled, None)
    assert bridge(port, "security:poll-export", cancelled, token) == {"done": True, "path": None}
    wrong_type = begin_export(port, "primary", report, token)
    write_private(exchange / "folder-reply", json.dumps({"id": wrong_type, "path": str(exports / "open-result.json"), "error": ""}))
    reject(port, "security:poll-export", 422, wrong_type, token)
    assert set(exports.iterdir()) == {destination, symlink, competing, exports / "review.md", exports / "review.sarif"}

    updated = begin_export(port, "primary", report, token)
    reviewed = bridge(port, "security:triage", "primary", status_update(report, "resolved"), token)
    stale = exports / "changed-report.json"
    save_reply(exchange, updated, stale)
    reject(port, "security:poll-export", 422, updated, token)
    assert not stale.exists()

    rebound = begin_export(port, "primary", reviewed, token)
    # Binding changes normally use the same chooser. Simulate a separately
    # saved profile transaction that re-confirmed the same path and inode.
    state_path = root / "profile" / "conversations.json"
    state = json.loads(state_path.read_text(encoding="utf-8"))
    changed = json.loads(json.dumps(state))
    changed_thread = next(thread for thread in changed["threads"] if thread["id"] == "primary")
    changed_thread["revision"] = changed_thread.get("revision", 0) + 1
    write_private(state_path, json.dumps(changed))
    save_reply(exchange, rebound, stale)
    reject(port, "security:poll-export", 422, rebound, token)
    write_private(state_path, json.dumps(state))
    assert not stale.exists()
    return reviewed


def legacy_fixture(profile, report):
    path, = [path for path in profile.glob("security-*.json") if report["id"] in path.read_text(encoding="utf-8")]
    saved = json.loads(path.read_text(encoding="utf-8"))
    assert saved == [report] and report["revision"] == 1
    del saved[0]["revision"]
    write_private(path, json.dumps(saved))
    return saved[0]


def fixtures(root):
    project = root / "confirmed"
    project.mkdir()
    synthetic = {
        "aws-access-key": "AKIA" + "Z" * 16,
        "github-token": "ghp_" + "S" * 24,
        "slack-token": "xoxb-" + "D" * 14,
        "openai-key": "sk-" + "F" * 24,
        "private-key": "-----BEGIN EC PRIVATE KEY-----",
        "jwt": "eyJ" + "Q" * 12 + "." + "R" * 13 + "." + "T" * 14,
        "generic-secret": "synthetic-fixture-password",
        "connection-string": "postgres://fixture:fake-fixture-credential@localhost/db",
    }
    lines = [value if rule != "generic-secret" else f"PASSWORD = '{value}'" for rule, value in synthetic.items()]
    (project / "fixture.txt").write_text("\n".join(lines) + "\n", encoding="utf-8")
    authored = project / AUTHORED_LOCATION
    authored.parent.mkdir()
    authored.write_text(synthetic["github-token"], encoding="utf-8")
    (project / "only-code.txt").write_text("Plain project documentation.", encoding="utf-8")
    (project / "binary.bin").write_bytes(b"\xff\x00" + synthetic["aws-access-key"].encode())
    (project / "oversized.txt").write_bytes(b"x" * (512 * 1024 + 1))
    (project / "long.txt").write_text("x" * 2010 + " " + synthetic["github-token"], encoding="utf-8")
    (project / ("name-" + synthetic["slack-token"])).write_text(synthetic["aws-access-key"], encoding="utf-8")
    (project / "node_modules").mkdir()
    (project / "node_modules" / "generated.txt").write_text(synthetic["openai-key"], encoding="utf-8")
    crowded = project / "crowded"
    crowded.mkdir()
    for index in range(520):
        (crowded / f"unscanned-{index}.txt").write_text("", encoding="utf-8")
    (crowded / "ignored.txt").write_text(synthetic["jwt"], encoding="utf-8")
    outside = root / "outside"
    outside.mkdir()
    (outside / "external.txt").write_text(synthetic["aws-access-key"], encoding="utf-8")
    (project / "linked.txt").symlink_to(outside / "external.txt")
    (project / "linked-folder").symlink_to(outside, target_is_directory=True)
    return project, synthetic


def verify(bundle, root):
    project, synthetic = fixtures(root)
    slow = root / "slow"
    slow.mkdir()
    (slow / "long-list.txt").write_text("harmless text\n" * 30000, encoding="utf-8")
    limited = root / "limited"
    limited.mkdir()
    (limited / "candidate.txt").write_text((synthetic["github-token"] + "\n") * 210, encoding="utf-8")
    profile = root / "profile"
    exchange = root / "exchange"
    exchange.mkdir(mode=0o700)
    token = secrets.token_hex(24)
    write_private(exchange / "window-authority", token)
    env = private_env(root / "local") | {"ANTIMATTER_STATE_DIR": str(profile), "ANTIMATTER_FOLDER_EXCHANGE": str(exchange)}

    with packaged_server(bundle, root, env, use_fixture_exchange=True) as port:
        threads = ["primary", "mirror", "slow", "limited", "unbound"]
        bridge(port, "conversations:save", {
            "version": 1,
            "threads": [{"id": name, "title": name, "createdAt": 1, "messages": []} for name in threads],
            "activeThreadId": "primary",
        })
        for thread, path in [("primary", project), ("mirror", project), ("slow", slow), ("limited", limited)]:
            bind(port, exchange, thread, path)

        reject(port, "security:list", 403, "primary", "a" * 48)
        reject(port, "security:scan", 403, "primary", {"modes": ["secrets"]}, "b" * 48)
        reject(port, "security:list", 422, "unbound", token)
        reject(port, "security:scan", 422, "primary", {"modes": ["code"]}, token)
        reject(port, "security:scan", 422, "primary", {"modes": ["secrets"], "root": str(root)}, token)
        assert bridge(port, "security:list", "primary", token) == {"reports": [], "running": None}

        receipt = start(port, "primary", token)
        reject(port, "security:poll", 422, "mirror", receipt, token)
        report = result(port, "primary", receipt, token)
        assert report["id"] == receipt and report["modes"] == ["secrets"]
        assert not report["cancelled"] and report["truncated"] and report["scannedFiles"] >= 2
        assert report["skippedFiles"] >= 3 and report["skippedLines"] == 1 and report["excludedDirectories"] >= 2
        assert [(item["file"], item["line"], item["rule"]) for item in report["findings"]] == [
            ("fixture.txt", index, rule) for index, rule in enumerate(synthetic, 1)
        ] + [(AUTHORED_LOCATION, 1, "github-token")]
        for entry in report["findings"]:
            assert set(entry) == {"id", "mode", "rule", "severity", "description", "file", "line", "status", "note"}
            assert entry["note"] == "" and entry["status"] == "open"
        for value in synthetic.values():
            assert value not in json.dumps(report)
        assert bridge(port, "security:list", "mirror", token) == {"reports": [report], "running": None}
        assert bridge(port, "security:list", "slow", token)["reports"] == []

        report = legacy_fixture(profile, report)
        assert bridge(port, "security:list", "primary", token)["reports"] == [report]
        review = status_update(report, "resolved")
        reject(port, "security:triage", 403, "primary", review, "a" * 48)
        reject(port, "security:remove", 403, "primary", report["id"], 1, "a" * 48)
        reject(port, "security:triage", 422, "slow", review, token)
        reject(port, "security:remove", 422, "slow", report["id"], 1, token)
        reject(port, "security:remove", 422, "primary", "../outside", 1, token)
        for update in ({"findingId": receipt + "-0"}, {"findingId": receipt + "-159"},
                       {"reportId": "f" * 48}, {"status": "closed"}, {"expectedStatus": "dismissed"},
                       {"revision": 2}, {"note": "Synthetic text should never be stored."}):
            reject(port, "security:triage", 422, "primary", review | update, token)
        reviewed = bridge(port, "security:triage", "primary", review, token)
        assert reviewed == report | {"revision": 2,
                                     "findings": [report["findings"][0] | {"status": "resolved"}, *report["findings"][1:]]}
        assert bridge(port, "security:poll", "primary", receipt, token) == reviewed
        assert bridge(port, "security:list", "mirror", token)["reports"] == [reviewed]
        reject(port, "security:triage", 422, "primary", review, token)
        reject(port, "security:remove", 422, "primary", report["id"], 1, token)
        report = bridge(port, "security:triage", "mirror", status_update(reviewed, "dismissed"), token)
        assert report["revision"] == 3 and report["findings"][0]["status"] == "dismissed"
        assert bridge(port, "security:triage", "primary", status_update(report, "dismissed"), token) == report
        report = verify_notes(port, report, token)
        report = verify_exports(port, root, exchange, project, synthetic, report, token)
        assert report["findings"][0]["note"] == PRIVATE_REVIEW

        working = start(port, "slow", token)
        assert bridge(port, "security:list", "slow", token)["running"]["modes"] == ["secrets"]
        assert bridge(port, "security:cancel", "mirror", token) is False
        reject(port, "security:scan", 422, "limited", {"modes": ["secrets"]}, token)
        assert bridge(port, "security:cancel", "slow", token) is True
        cancelled = result(port, "slow", working, token)
        assert cancelled["cancelled"] and cancelled["findings"] == []
        assert bridge(port, "security:list", "slow", token)["reports"] == [cancelled]

        capped = result(port, "limited", start(port, "limited", token), token)
        assert len(capped["findings"]) == 160 and capped["truncated"] and not capped["cancelled"]
        assert synthetic["github-token"] not in json.dumps(capped)
        discard = result(port, "limited", start(port, "limited", token), token)
        discard = bridge(port, "security:triage", "limited", status_update(discard, "resolved"), token)
        removed_export = begin_export(port, "limited", discard, token)
        reject(port, "security:remove", 422, "limited", discard["id"], 1, token)
        assert bridge(port, "security:remove", "limited", discard["id"], discard["revision"], token) is None
        removed_destination = root / "removed-report.json"
        save_reply(exchange, removed_export, removed_destination)
        reject(port, "security:poll-export", 422, removed_export, token)
        assert not removed_destination.exists()
        reject(port, "security:poll", 422, "limited", discard["id"], token)
        assert bridge(port, "security:list", "limited", token)["reports"] == [capped]

        stale = start(port, "slow", token)
        reject(port, "security:remove", 409, "slow", cancelled["id"], 1, token)
        reject(port, "security:triage", 409, "slow", status_update(report, "open"), token)
        slow.rename(root / "previous-slow")
        slow.mkdir()
        (slow / "replacement.txt").write_text(synthetic["github-token"], encoding="utf-8")
        reject(port, "security:poll", 422, "slow", stale, token)
        bind(port, exchange, "slow", slow)
        assert bridge(port, "security:list", "slow", token)["reports"] == []
        reject(port, "security:poll", 422, "slow", stale, token)
        def replacement_start():
            payload = {"channel": "security:scan", "args": ["slow", {"modes": ["secrets"]}, token]}
            status, response = request(port, "POST", "/api/bridge",
                                       headers={"Origin": f"http://127.0.0.1:{port}", "Content-Type": "application/json"},
                                       body=json.dumps(payload))
            decoded = json.loads(response)
            if status == 422:
                assert decoded["error"] == "A Security scan is already running."
                return None
            assert status == 200 and decoded["ok"]
            return decoded["result"]
        replacement = result(port, "slow", until(replacement_start, "stale scan released the scanner"), token)
        assert [entry["file"] for entry in replacement["findings"]] == ["replacement.txt"]
        retained = [replacement]
        for _ in range(10):
            retained.insert(0, result(port, "slow", start(port, "slow", token), token))
        assert bridge(port, "security:list", "slow", token)["reports"] == retained[:10]

    records = list(profile.glob("security-*.json"))
    assert len(records) == 4
    for record in records:
        assert stat.S_IMODE(record.stat().st_mode) == 0o600
        persisted = record.read_text(encoding="utf-8")
        assert stale not in persisted and discard["id"] not in persisted
        assert "Synthetic text should never be stored." not in persisted
        for value in synthetic.values():
            assert value not in persisted

    with packaged_server(bundle, root, env, use_fixture_exchange=True) as port:
        reopened = bridge(port, "security:list", "primary", token)
        assert reopened == {"reports": [report], "running": None}
        assert reopened["reports"][0]["findings"][0]["note"] == PRIVATE_REVIEW
        assert bridge(port, "security:list", "slow", token)["reports"] == retained[:10]
        assert bridge(port, "security:list", "limited", token)["reports"] == [capped]


def verify_desktop(bundle, window_manager, root):
    root.mkdir()
    workspace = root / "desktop-workspace"
    workspace.mkdir()
    synthetic = "ghp_" + "J" * 24
    (workspace / "sample.txt").write_text(synthetic + "\n", encoding="utf-8")
    env = private_env(root / "native")
    variables = ("DISPLAY", "XAUTHORITY", "DBUS_SESSION_BUS_ADDRESS", "LD_LIBRARY_PATH", "XDG_DATA_DIRS")
    display = {key: os.environ[key] for key in variables if key in os.environ}
    env.update(display | {"ANTIMATTER_STATE_DIR": str(root / "profile"), "GDK_BACKEND": "x11", "GTK_USE_PORTAL": "0",
                          "GIO_USE_VFS": "local", "GSETTINGS_BACKEND": "memory"})
    exchange = root / "fixture-exchange"
    exchange.mkdir(mode=0o700)
    thread = "security-ui"
    with packaged_server(bundle, root, env | {"ANTIMATTER_FOLDER_EXCHANGE": str(exchange)}, use_fixture_exchange=True) as port:
        bridge(port, "setup:complete")
        bridge(port, "conversations:save", {
            "version": 1, "activeThreadId": thread,
            "threads": [{"id": thread, "title": "Security fixture", "createdAt": 1, "messages": []}],
        })
        bind(port, exchange, thread, workspace)

    manager = subprocess.Popen([window_manager], env=private_env(root / "manager") | display,
                               stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
    try:
        until(lambda: "window id" in xprop("-root", "_NET_SUPPORTING_WM_CHECK"), "X11 window manager")
        port = unused_port()
        with launch([bundle / "antimatter"], root, env | {"ANTIMATTER_PORT": str(port)}) as (app, _):
            token = until(lambda: authority(Path(env["TMPDIR"])), "native main renderer authority")
            window = until(lambda: windows_named("Antimatter"), "native main window")[0]
            until(lambda: bridge(port, "desktop:window-state", token).get("windowActions"), "native window ready")
            activate(window)
            until(lambda: copy_contains("Security fixture"), "confirmed chat rendered")
            time.sleep(.35)
            x, y, width, _ = geometry(window)
            click(x + 90, y + 420)
            until(lambda: copy_contains("Credentials and secrets"), "Security page rendered")
            assert not copy_contains("Risky code patterns")
            click(x + width - 140, y + 167)
            until(lambda: copy_contains("GitHub token"), "native Security scan displayed the classification")
            assert copy_contains("sample.txt:1")
            assert not copy_contains(synthetic)
            stored = bridge(port, "security:list", thread, token)["reports"]
            assert len(stored) == 1 and len(stored[0]["findings"]) == 1

            def focus_finding():
                subprocess.run(["xdotool", "mousemove", str(x + 705), str(y + 400), "click", "--repeat", "8", "4"],
                               check=True, timeout=5)
                time.sleep(.25)
                click(x + 415, y + 560)

            focus_finding()
            until(lambda: copy_contains("Review notes"), "native finding editor displayed the review textarea")
            native_note = "A private note typed through GTK."
            subprocess.run(["xdotool", "key", "--delay", "100", "Tab", "Tab", "Tab"], check=True, timeout=5)
            subprocess.run(["xdotool", "type", "--clearmodifiers", native_note], check=True, timeout=5)
            subprocess.run(["xdotool", "key", "--delay", "100", "Tab", "Return"], check=True, timeout=5)

            def latest_review(status, note):
                reports = bridge(port, "security:list", thread, token)["reports"]
                current = reports[0]["findings"][0] if reports else None
                return reports[0] if current and (current["status"], current["note"]) == (status, note) else None

            authored = until(lambda: latest_review("open", native_note), "native textarea saved the authored note")
            assert authored["revision"] == 2

            focus_finding()
            subprocess.run(["xdotool", "key", "--delay", "100", "Tab", "Tab", "Tab", "ctrl+a"], check=True, timeout=5)
            subprocess.run(["xdotool", "type", "--clearmodifiers", "Private unsaved GTK draft."], check=True, timeout=5)
            subprocess.run(["xdotool", "key", "--delay", "100", "Tab"], check=True, timeout=5)
            competing_note = "A competing saved note."
            competing = bridge(port, "security:triage", thread, note_update(authored, competing_note), token)
            assert competing["revision"] == 3
            until(lambda: copy_contains("The saved review changed after this draft began."), "native editor displayed the note conflict")
            assert copy_contains(f"Saved notes: {competing_note}")
            assert latest_review("open", competing_note) == competing

            focus_finding()
            subprocess.run(["xdotool", "key", "--delay", "100", "Tab", "Tab", "Tab", "Tab", "Return"],
                           check=True, timeout=5)
            until(lambda: not copy_contains("The saved review changed after this draft began."), "native editor rebased the chosen draft")
            focus_finding()
            subprocess.run(["xdotool", "key", "--delay", "100", "Tab", "Tab", "Tab", "ctrl+a", "BackSpace", "Tab", "Return"],
                           check=True, timeout=5)
            cleared = until(lambda: latest_review("open", ""), "native textarea cleared the saved note")
            assert cleared["revision"] == 4

            focus_finding()
            subprocess.run(["xdotool", "key", "--delay", "100", "Tab", "Tab", "End", "Tab", "Tab", "Return"], check=True, timeout=5)
            reviewed = until(lambda: latest_review("resolved", ""), "native finding status was saved")
            assert reviewed["revision"] == 5
            until(lambda: copy_contains("No findings match these filters."), "native open filter excluded the resolved finding")

            subprocess.run(["xdotool", "mousemove", str(x + 705), str(y + 400), "click", "--repeat", "8", "4"], check=True, timeout=5)
            time.sleep(.25)
            click(x + width - 120, y + 290)
            until(lambda: copy_contains("Remove this report?"), "native remove confirmation opened")
            subprocess.run(["xdotool", "key", "Return"], check=True, timeout=5)
            until(lambda: not copy_contains("Remove this report?"), "default confirmation action cancelled removal")
            assert bridge(port, "security:list", thread, token)["reports"] == [reviewed]
            click(x + width - 120, y + 290)
            until(lambda: copy_contains("Remove this report?"), "native remove confirmation reopened")
            subprocess.run(["xdotool", "key", "--delay", "40", "Tab", "Return"], check=True, timeout=5)
            until(lambda: copy_contains("No saved scans for this project."), "confirmed report removal refreshed the native history")
            assert bridge(port, "security:list", thread, token)["reports"] == []
            assert (workspace / "sample.txt").read_text(encoding="utf-8") == synthetic + "\n"

            click(x + width - 140, y + 167)
            until(lambda: copy_contains("GitHub token"), "new synthetic report ready to export")
            click(x + width - 211, y + 290)
            select_path("Export security report", None, window)
            until(lambda: not windows_named("Export security report"), "cancelled Save As was closed")
            assert list(root.glob("*.sarif")) == []
            time.sleep(.25)
            destination = root / "native security export.sarif"
            click(x + width - 211, y + 290)
            select_path("Export security report", destination, window)
            until(lambda: destination.exists(), "native Save As exported the report")
            assert stat.S_IMODE(destination.stat().st_mode) == 0o600
            assert synthetic not in destination.read_text(encoding="utf-8")
            assert json.loads(destination.read_text(encoding="utf-8"))["version"] == "2.1.0"
            until(lambda: copy_contains(str(destination)), "native export displayed the saved destination")
            assert bridge(port, "desktop:window-action", "close", token)["platform"] == "linux"
            assert app.wait(timeout=12) == 0
        require_port_closed(port)
    finally:
        manager.terminate()
        manager.wait(timeout=5)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--package", type=Path, default=DEFAULT_PACKAGE)
    parser.add_argument("--window-manager", type=Path, help="Also test the native UI on an isolated X11 display")
    options = parser.parse_args()
    if options.window_manager and (not os.environ.get("DISPLAY") or not os.environ.get("DBUS_SESSION_BUS_ADDRESS")):
        parser.error("Run the native UI check with a private X11 display and D-Bus session.")
    with tempfile.TemporaryDirectory(prefix="antimatter-security-") as scratch:
        root = Path(scratch)
        verify(options.package.resolve(), root)
        if options.window_manager:
            verify_desktop(options.package.resolve(), options.window_manager, root / "desktop")
            print("Native Security displayed redacted findings, saved and cleared notes, resolved a stale draft, updated status, confirmed removal, and handled Save As.")
    print("Packaged Security verified redaction, bounded scans, scoped triage, private review notes and restart history, removal, and no-clobber export.")


if __name__ == "__main__":
    main()
