#!/usr/bin/env python3
"""Approve exact Recovery file changes through a physical native review in private X11."""

from argparse import ArgumentParser
from pathlib import Path
import json
import os
import subprocess
from tempfile import TemporaryDirectory

from desktop_about_window import windows_named, xprop
from desktop_client_chrome import geometry, mouse
from desktop_recovery_diagnostics import enter_command, expect_transcript, TITLE
from desktop_tray import (
    app_env, call as bus_call, desktop, GLib, MENU, menu_click, private_bus, tray_host, tray_menu, visible, watcher,
)
from desktop_window_actions import until
from elf_package import bridge
from local_chat import MODEL
from memory_tools import call, provider, tool_results
from movie_media import private_dir, put_private
from recovery_inference import RECOVERY_READ_TOOLS


def review_button(window, reverse_tabs):
    # The prompt follows Clear, Stop, Return, Deny and Allow in reverse tab order.
    x, y, _, height = geometry(window)
    mouse("windowactivate", "--sync", window, "mousemove", "--sync", x + 160, y + height - 28, "click", 1,
          "sleep", .2, "key", "--delay", 160, *(["shift+Tab"] * reverse_tabs), "space", "sleep", .25)


def activate_recovery(host, tray):
    service, _, _, menu = tray
    _, (_, _, rows) = bus_call(host, service, menu, MENU, "GetLayout",
                              GLib.Variant("(iias)", (0, -1, [])), "(u(ia{sv}av))")
    item, = [identifier for identifier, attributes, _ in rows
             if attributes.get("label") in {"Recovery diagnostics", "Recovery shell"}]
    menu_click(host, tray, item)


def verify(bundle, root, address, host):
    original = "original local note"
    replacement = "approved <b>text</b>"
    workspace = private_dir(root / "workspace")
    document = workspace / "notes.txt"
    put_private(document, original.encode())
    fresh = workspace / "created" / "review.txt"
    created_content = "π <b>literal markup</b>\n  exact line\n"
    append_target = workspace / "append-review.txt"
    append_before = "existing λ\nends here"
    suffix = " + π <em>literal</em>\r\n"
    append_after = append_before + suffix
    put_private(append_target, append_before.encode())
    append_target.chmod(0o640)
    replace_target = workspace / "replace-review.txt"
    replace_before = "old λ\r\nsource"
    replace_after = "new π <b>literal</b>\nfinal"
    put_private(replace_target, replace_before.encode())
    replace_target.chmod(0o640)
    guarded = workspace / "guarded.ts"
    guarded_bytes = b"let x = 0;\n" * 210
    put_private(guarded, guarded_bytes)
    removed = workspace / "removed.txt"
    put_private(removed, b"this file will disappear")
    too_large = workspace / "append-too-large.txt"
    put_private(too_large, b"a" * 2050)
    outside = private_dir(root / "outside")
    (workspace / "linked").symlink_to(outside, target_is_directory=True)
    dangling = workspace / "dangling.txt"
    dangling.symlink_to(outside / "never-created.txt")

    def request(label, before, after):
        return [[call(label, "edit_file", path="notes.txt", old_string=before, new_string=after)]]

    def create(label, path, content, **extra):
        return [[call(label, "write_file", path=path, content=content, **extra)]]

    scenarios = {
        "Approve an exact edit": request("edit-1", original, replacement),
        "Deny an exact edit": request("edit-2", replacement, "denied change"),
        "Reject a replaced file": request("edit-3", replacement, "stale change"),
        "Replace a pending review": request("edit-altered", replacement, "shown pending text"),
        "Stop a pending review": request("edit-4", replacement, "stopped change"),
        "Hide a pending review": request("edit-5", replacement, "hidden change"),
        "Create a reviewed document": create("write-1", "created/review.txt", created_content),
        "Deny a new document": create("write-2", "denied.txt", "deny this file"),
        "Reject a raced destination": create("write-3", "collision.txt", "losing file candidate"),
        "Reject a linked parent": create("write-5", "linked/unsafe.txt", "outside workspace"),
        "Reject a dangling link": create("write-6", "dangling.txt", "outside workspace"),
        "Reject append to a missing file": create("write-7", "append.txt", "no new file in append mode", append=True),
        "Append reviewed text": create("append-1", append_target.name, suffix, append=True),
        "Deny an append": create("append-2", append_target.name, "declined suffix", append=True),
        "Reject a replaced append file": create("append-3", append_target.name, "stale append suffix", append=True),
        "Stop a pending append": create("append-4", append_target.name, "stopped suffix", append=True),
        "Hide a pending append": create("append-5", append_target.name, "hidden suffix", append=True),
        "Reject an overlong append review": create("append-6", too_large.name, "review bound", append=True),
        "Reject a symlink append": create("append-7", "append-link.txt", "unavailable linked append", append=True),
        "Review a full replacement": create("replace-1", replace_target.name, replace_after),
        "Deny a replacement": create("replace-2", replace_target.name, "declined replacement", append=False),
        "Reject a replaced overwrite file": create("replace-3", replace_target.name, "stale replacement"),
        "Stop a pending replacement": create("replace-4", replace_target.name, "stopped replacement"),
        "Hide a pending replacement": create("replace-5", replace_target.name, "hidden replacement"),
        "Reject omitted source replacement": create("replace-6", guarded.name, "// rest of the code remains unchanged\n"),
        "Reject an overlong replacement review": create("replace-7", too_large.name, "b" * 2047),
        "Reject replacement after removal": create("replace-8", removed.name, "must not recreate this file"),
    }
    with provider(scenarios) as (url, seen), desktop(bundle, root / "app", address) as (_, port, _, _):
        bridge(port, "providers:add", {"id": "recovery-review-fixture", "name": "Disposable Recovery provider",
                                     "kind": "openai-compatible", "protocol": "openai-chat", "baseUrl": url, "apiKey": "",
                                     "models": [{"id": MODEL, "name": "Fixture model"}]})
        bridge(port, "model:set", "recovery-review-fixture", MODEL)
        bridge(port, "recovery:approve", "forged", True, status=501)
        tray = tray_menu(host)
        activate_recovery(host, tray)
        recovery = until(lambda: next((window for window in windows_named(TITLE) if visible(window)), None),
                         "native Recovery shown")
        enter_command(recovery, f"/workspace {workspace}")
        expect_transcript(recovery, f"Workspace: {workspace}", "explicit workspace was selected")

        enter_command(recovery, "Approve an exact edit")
        shown = expect_transcript(recovery, "approved <b>text</b>", "the exact proposed replacement is visible")
        assert "Review Recovery file edit" in shown and original in shown and str(document) in shown
        assert "Allow edit" in shown and "Deny edit" in shown
        assert document.read_text() == original and len(seen["Approve an exact edit"]) == 1
        review_button(recovery, 5)
        expect_transcript(recovery, "Replaced 1 occurrence(s) in notes.txt.", "native approval published the inspected edit")
        expect_transcript(recovery, "Fixture finished.", "provider got the approved tool result")
        assert document.read_text() == replacement
        assert "Replaced 1 occurrence" in json.dumps(tool_results(seen["Approve an exact edit"][1]))

        enter_command(recovery, "/clear")
        enter_command(recovery, "Deny an exact edit")
        expect_transcript(recovery, "denied change", "denied edit reached native review")
        review_button(recovery, 4)
        expect_transcript(recovery, "File edit denied.", "native Deny left the file alone")
        expect_transcript(recovery, "Fixture finished.", "provider got the denial")
        assert document.read_text() == replacement and "denied" in json.dumps(tool_results(seen["Deny an exact edit"][1]))

        enter_command(recovery, "/clear")
        enter_command(recovery, "Reject a replaced file")
        expect_transcript(recovery, "stale change", "replace test reached native review")
        copy = workspace / "same-content.tmp"
        put_private(copy, replacement.encode())
        copy.replace(document)
        review_button(recovery, 5)
        expect_transcript(recovery, "The file or workspace changed after the review.", "same-byte replacement invalidated the file revision")
        expect_transcript(recovery, "Fixture finished.", "provider received the stale-file result")
        assert document.read_text() == replacement

        enter_command(recovery, "/clear")
        enter_command(recovery, "Replace a pending review")
        expect_transcript(recovery, "shown pending text", "replacement test reached native review")
        slot = next((root / "app" / "tmp").glob("antimatter-elf.*/recovery-file-edit.json"))
        substituted = json.loads(slot.read_text())
        substituted["args"]["new_string"] = "different pending text"
        candidate = slot.with_suffix(".fixture")
        put_private(candidate, json.dumps(substituted).encode())
        candidate.replace(slot)
        expect_transcript(recovery, "Model response cancelled.", "a replaced review could never receive the old gesture")
        assert document.read_text() == replacement and len(seen["Replace a pending review"]) == 1

        enter_command(recovery, "/clear")
        enter_command(recovery, "Stop a pending review")
        expect_transcript(recovery, "stopped change", "Stop test reached native review")
        review_button(recovery, 2)
        expect_transcript(recovery, "Model response cancelled.", "native Stop revoked the pending review")
        assert document.read_text() == replacement and len(seen["Stop a pending review"]) == 1

        enter_command(recovery, "/clear")
        enter_command(recovery, "Hide a pending review")
        expect_transcript(recovery, "hidden change", "hide test reached native review")
        mouse("windowminimize", recovery)
        until(lambda: not visible(recovery), "Recovery window minimized")
        activate_recovery(host, tray)
        until(lambda: visible(recovery), "Recovery window shown again")
        expect_transcript(recovery, "Model response cancelled.", "the old presentation's review was revoked")
        assert document.read_text() == replacement and len(seen["Hide a pending review"]) == 1

        enter_command(recovery, "/clear")
        enter_command(recovery, "Create a reviewed document")
        shown = expect_transcript(recovery, "π <b>literal markup</b>", "the exact new file is shown as text")
        assert "Review new Recovery file" in shown and "New file contents" in shown and str(fresh) in shown
        assert "Text to replace" not in shown and "Allow creation" in shown and "Deny creation" in shown
        assert not fresh.parent.exists() and len(seen["Create a reviewed document"]) == 1
        review_button(recovery, 5)
        expect_transcript(recovery, "characters to created/review.txt.", "native approval created the exact file")
        expect_transcript(recovery, "Fixture finished.", "provider received the creation result")
        assert fresh.read_bytes() == created_content.encode() and fresh.stat().st_mode & 0o777 == 0o600
        assert "Wrote" in json.dumps(tool_results(seen["Create a reviewed document"][1]))

        enter_command(recovery, "/clear")
        enter_command(recovery, "Deny a new document")
        expect_transcript(recovery, "deny this file", "a new file can be declined")
        review_button(recovery, 4)
        expect_transcript(recovery, "File creation denied.", "native Deny withheld creation")
        expect_transcript(recovery, "Fixture finished.", "provider received the creation denial")
        assert not (workspace / "denied.txt").exists()
        assert "denied" in json.dumps(tool_results(seen["Deny a new document"][1]))

        enter_command(recovery, "/clear")
        enter_command(recovery, "Reject a raced destination")
        expect_transcript(recovery, "losing file candidate", "missing destination was reviewed")
        collision = workspace / "collision.txt"
        put_private(collision, b"unrelated new file")
        review_button(recovery, 5)
        expect_transcript(recovery, "The file or workspace changed after the review.", "a new collision invalidated creation")
        expect_transcript(recovery, "Fixture finished.", "provider received the collision result")
        assert collision.read_bytes() == b"unrelated new file"

        for label, message in (
            ("Reject a linked parent", "verified missing path"),
            ("Reject a dangling link", "verified missing path"),
            ("Reject append to a missing file", "Could not open an existing workspace text file"),
        ):
            enter_command(recovery, "/clear")
            enter_command(recovery, label)
            view = expect_transcript(recovery, "Fixture finished.", "unavailable creation failed without a review")
            assert "Review new Recovery file" not in view and message in json.dumps(tool_results(seen[label][1]))
        assert document.read_text() == replacement and not list(outside.iterdir()) and dangling.is_symlink()
        assert not (workspace / "append.txt").exists()

        enter_command(recovery, "/clear")
        enter_command(recovery, "Append reviewed text")
        shown = expect_transcript(recovery, "Review Recovery file append", "native review identified the append operation")
        assert "Current file contents" in shown and "File contents after append" in shown and str(append_target) in shown
        assert "Allow append" in shown and "Deny append" in shown
        assert json.dumps(append_before, ensure_ascii=False) in shown and json.dumps(append_after, ensure_ascii=False) in shown
        assert append_target.read_bytes() == append_before.encode() and len(seen["Append reviewed text"]) == 1
        review_button(recovery, 5)
        expect_transcript(recovery, "Fixture finished.", "provider received the appended file result")
        assert "Appended" in json.dumps(tool_results(seen["Append reviewed text"][1]))
        assert append_target.read_bytes() == append_after.encode() and append_target.stat().st_mode & 0o777 == 0o640

        enter_command(recovery, "/clear")
        enter_command(recovery, "Deny an append")
        expect_transcript(recovery, "declined suffix", "append reached native review")
        review_button(recovery, 4)
        expect_transcript(recovery, "File append denied.", "native Deny refused the suffix")
        expect_transcript(recovery, "Fixture finished.", "provider received the append denial")
        assert "denied" in json.dumps(tool_results(seen["Deny an append"][1]))

        enter_command(recovery, "/clear")
        enter_command(recovery, "Reject a replaced append file")
        expect_transcript(recovery, "stale append suffix", "append snapshot reached native review")
        copy = workspace / "same-append-bytes.tmp"
        put_private(copy, append_after.encode())
        copy.chmod(0o640)
        assert copy.stat().st_ino != append_target.stat().st_ino
        copy.replace(append_target)
        review_button(recovery, 5)
        expect_transcript(recovery, "The file or workspace changed after the review.", "same bytes under a new inode voided approval")
        expect_transcript(recovery, "Fixture finished.", "provider received the stale append result")
        assert append_target.read_bytes() == append_after.encode()

        enter_command(recovery, "/clear")
        enter_command(recovery, "Stop a pending append")
        expect_transcript(recovery, "stopped suffix", "append reached review before Stop")
        review_button(recovery, 2)
        expect_transcript(recovery, "Model response cancelled.", "Stop revoked append review")
        assert len(seen["Stop a pending append"]) == 1 and append_target.read_bytes() == append_after.encode()

        enter_command(recovery, "/clear")
        enter_command(recovery, "Hide a pending append")
        expect_transcript(recovery, "hidden suffix", "append reached review before hiding Recovery")
        mouse("windowminimize", recovery)
        until(lambda: not visible(recovery), "Recovery window minimized during append")
        activate_recovery(host, tray)
        until(lambda: visible(recovery), "Recovery window shown again")
        expect_transcript(recovery, "Model response cancelled.", "hiding revoked append review")
        assert len(seen["Hide a pending append"]) == 1 and append_target.read_bytes() == append_after.encode()

        put_private(outside / "outside.txt", b"outside original")
        (workspace / "append-link.txt").symlink_to(outside / "outside.txt")
        for label, message in (("Reject an overlong append review", "4096-byte review limit"),
                               ("Reject a symlink append", "existing workspace text file")):
            enter_command(recovery, "/clear")
            enter_command(recovery, label)
            view = expect_transcript(recovery, "Fixture finished.", "unsafe append failed without a native review")
            assert "Review Recovery file append" not in view and message in json.dumps(tool_results(seen[label][1]))
        assert too_large.read_bytes() == b"a" * 2050 and (outside / "outside.txt").read_bytes() == b"outside original"

        enter_command(recovery, "/clear")
        enter_command(recovery, "Review a full replacement")
        shown = expect_transcript(recovery, "Review Recovery file replacement", "native review identified the replacement")
        assert "Current file contents" in shown and "New file contents" in shown and str(replace_target) in shown
        assert "Allow replacement" in shown and "Deny replacement" in shown
        assert json.dumps(replace_before, ensure_ascii=False) in shown and json.dumps(replace_after, ensure_ascii=False) in shown
        assert replace_target.read_bytes() == replace_before.encode() and len(seen["Review a full replacement"]) == 1
        review_button(recovery, 5)
        expect_transcript(recovery, "Fixture finished.", "provider received the complete replacement result")
        assert "Wrote" in json.dumps(tool_results(seen["Review a full replacement"][1]))
        assert replace_target.read_bytes() == replace_after.encode() and replace_target.stat().st_mode & 0o777 == 0o640

        enter_command(recovery, "/clear")
        enter_command(recovery, "Deny a replacement")
        expect_transcript(recovery, "declined replacement", "explicit append false reached replacement review")
        review_button(recovery, 4)
        expect_transcript(recovery, "File replacement denied.", "native Deny refused the replacement")
        expect_transcript(recovery, "Fixture finished.", "provider received the replacement denial")
        assert replace_target.read_bytes() == replace_after.encode()
        assert "denied" in json.dumps(tool_results(seen["Deny a replacement"][1]))

        enter_command(recovery, "/clear")
        enter_command(recovery, "Reject a replaced overwrite file")
        expect_transcript(recovery, "stale replacement", "ordinary file revision reached native review")
        same_bytes = workspace / "same-overwrite-bytes.tmp"
        put_private(same_bytes, replace_after.encode())
        same_bytes.chmod(0o640)
        assert same_bytes.stat().st_ino != replace_target.stat().st_ino
        same_bytes.replace(replace_target)
        review_button(recovery, 5)
        expect_transcript(recovery, "The file or workspace changed after the review.", "identical replacement inode voided approval")
        expect_transcript(recovery, "Fixture finished.", "provider received the stale replacement result")
        assert replace_target.read_bytes() == replace_after.encode()

        enter_command(recovery, "/clear")
        enter_command(recovery, "Reject replacement after removal")
        expect_transcript(recovery, "must not recreate this file", "existing destination was reviewed")
        removed.unlink()
        review_button(recovery, 5)
        expect_transcript(recovery, "The file or workspace changed after the review.", "replacement could not become creation")
        expect_transcript(recovery, "Fixture finished.", "provider received the removed-target result")
        assert not removed.exists()

        enter_command(recovery, "/clear")
        enter_command(recovery, "Stop a pending replacement")
        expect_transcript(recovery, "stopped replacement", "replacement reached review before Stop")
        review_button(recovery, 2)
        expect_transcript(recovery, "Model response cancelled.", "Stop revoked replacement review")
        assert len(seen["Stop a pending replacement"]) == 1 and replace_target.read_bytes() == replace_after.encode()

        enter_command(recovery, "/clear")
        enter_command(recovery, "Hide a pending replacement")
        expect_transcript(recovery, "hidden replacement", "replacement reached review before hiding Recovery")
        mouse("windowminimize", recovery)
        until(lambda: not visible(recovery), "Recovery window minimized during replacement")
        activate_recovery(host, tray)
        until(lambda: visible(recovery), "Recovery window shown again")
        expect_transcript(recovery, "Model response cancelled.", "hiding revoked replacement review")
        assert len(seen["Hide a pending replacement"]) == 1 and replace_target.read_bytes() == replace_after.encode()

        for label, message in (("Reject omitted source replacement", "introduced an omission placeholder"),
                               ("Reject an overlong replacement review", "4096-byte review limit")):
            enter_command(recovery, "/clear")
            enter_command(recovery, label)
            view = expect_transcript(recovery, "Fixture finished.", "invalid replacement failed without a native review")
            assert "Review Recovery file replacement" not in view and message in json.dumps(tool_results(seen[label][1]))
        assert guarded.read_bytes() == guarded_bytes and too_large.read_bytes() == b"a" * 2050
        assert all({row["function"]["name"] for row in requests[0]["tools"]} == RECOVERY_READ_TOOLS | {"edit_file", "write_file"}
                   for requests in seen.values())


def main():
    parser = ArgumentParser(description=__doc__)
    parser.add_argument("--package", type=Path, required=True)
    parser.add_argument("--window-manager", type=Path, required=True)
    options = parser.parse_args()
    if not os.environ.get("DISPLAY") or "window id" in xprop("-root", "_NET_SUPPORTING_WM_CHECK"):
        parser.error("Use an isolated Xvfb display without a window manager.")
    with TemporaryDirectory(prefix="antimatter-recovery-edit-") as temporary:
        root = Path(temporary)
        with private_bus(root) as address:
            manager = subprocess.Popen([options.window_manager], env=app_env(root / "manager", address),
                                       stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
            try:
                until(lambda: "window id" in xprop("-root", "_NET_SUPPORTING_WM_CHECK"), "private X11 window manager")
                with watcher(address), tray_host(address) as host:
                    verify(options.package.resolve(strict=True), root, address, host)
            finally:
                manager.terminate()
                manager.wait(timeout=5)
    print("Native Recovery confined edit, creation, append, and replacement approval, denial, CAS, Stop and hidden-window revocation passed.")


if __name__ == "__main__":
    main()
