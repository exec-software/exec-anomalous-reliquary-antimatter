#!/usr/bin/env python3
"""Exercise native Recovery diagnostics and controls with disposable X11 and D-Bus sessions."""

import argparse
import json
from pathlib import Path
import os
import re
import shutil
import subprocess
import tempfile

from desktop_about_window import windows_named, xprop
from desktop_client_chrome import geometry, mouse
from desktop_tray import app_env, desktop, expect_exit, expect_hidden, expect_shown, menu_click, native_close
from desktop_tray import private_bus, registered_items, tray_host, tray_menu, visible, watcher
from desktop_window_actions import authority, reject, until
from elf_package import DEFAULT_PACKAGE, bridge
from local_chat import LLAMA_OPTIONS, MODEL, PROGRESS, add_source, inference_fixture
from memory_tools import call, provider, tool_results
from movie_media import put_private
from recovery_inference import RECOVERY_READ_TOOLS
from workspace_git_log import commit, git


TITLE = "Antimatter Recovery diagnostics"
PRIVATE_MARKER = "PRIVATE-FIXTURE-PAGE-CONTENT"


def clipboard_text(window):
    x, y, _, _ = geometry(window)
    mouse("mousemove", x + 90, y + 63, "click", 1)
    subprocess.run(["xsel", "--clipboard", "--clear"], timeout=5, check=True)
    mouse("key", "ctrl+a", "ctrl+c", "sleep", .2)
    return subprocess.run(["xsel", "--clipboard", "--output"], timeout=5, check=True, text=True,
                          capture_output=True).stdout


def enter_command(window, line, *, click_run=False):
    x, y, width, height = geometry(window)
    def stage():
        mouse("windowactivate", "--sync", window, "mousemove", x + 160, y + height - 28, "click", 1, "sleep", .2)
        mouse("key", "ctrl+a", "sleep", .12, "type", "--clearmodifiers", "--delay", 12, "--", line)
        mouse("sleep", .3, "key", "ctrl+a", "ctrl+c", "sleep", .25)
        entered = subprocess.run(["xsel", "--clipboard", "--output"], timeout=5, check=True, text=True,
                                 capture_output=True).stdout
        return entered == line

    until(stage, f"native Recovery entered {line}")
    if click_run:
        mouse("mousemove", x + width - 34, y + height - 28, "click", 1, "sleep", .35)
    else:
        mouse("key", "End", "Return", "sleep", .2)


def expect_transcript(window, expected, label):
    def observed():
        text = clipboard_text(window)
        return text if expected in text else None

    try:
        return until(observed, label)
    except AssertionError as failure:
        raise AssertionError(f"{label}: {clipboard_text(window)!r}") from failure


def verify_conversation_index(port, recovery, root):
    enter_command(recovery, "/conversations")
    expect_transcript(recovery, "(no saved conversations)", "empty private conversation index")
    stamp = 1762257600000
    threads = [
        {"id": f"private-id-{i}", "title": f"History fixture {i:02d}", "createdAt": stamp + i,
         "messages": [{"id": f"body-{i}", "role": "user", "content": "PRIVATE MESSAGE BODY"}]}
        for i in range(45)
    ]
    threads.extend([
        {"id": "private-id-newest", "title": "Newest history fixture\ncontinued", "createdAt": stamp + 1000,
         "messages": [{"id": "private-body", "role": "user", "content": "PRIVATE MESSAGE BODY"}],
         "metadata": {"token": "PRIVATE METADATA"}},
        {"id": "private-id-tie-first", "title": "Tied history first", "createdAt": stamp + 500, "messages": []},
        {"id": "private-id-tie-second", "title": "Tied history second", "createdAt": stamp + 500, "messages": []},
        {"id": "private-id-untitled", "title": "", "createdAt": stamp + 400, "messages": []},
        {"id": "private-id-long-title", "title": "X" * 60 + "BEYOND TITLE LIMIT", "createdAt": stamp + 300, "messages": []},
    ])
    bridge(port, "conversations:save", {"version": 1, "activeThreadId": "private-id-newest", "threads": threads,
           "drafts": {"private-id-newest": {"text": "PRIVATE DRAFT", "attachments": []}}})
    snapshot = root / "profile" / "conversations.json"
    original = snapshot.read_bytes()
    enter_command(recovery, "/clear")
    enter_command(recovery, "/conversations")
    rendered = expect_transcript(recovery, "Newest history fixture continued", "native newest conversations")
    rows = re.findall(r"^(\d{2}) +\d{4}-\d{2}-\d{2} +(.+)$", rendered, flags=re.MULTILINE)
    assert rows == list(zip((f"{number:02d}" for number in range(1, 41)), [
        "Newest history fixture continued", "Tied history first", "Tied history second", "(untitled)", "X" * 60,
        *(f"History fixture {i:02d}" for i in range(44, 9, -1)),
    ])), rows
    assert all(marker not in rendered for marker in (
        "private-id-", "PRIVATE MESSAGE BODY", "PRIVATE METADATA", "PRIVATE DRAFT", "BEYOND TITLE LIMIT",
    ))
    assert snapshot.read_bytes() == original

    # Only this disposable profile is changed. The linked bytes are never
    # observed in Recovery, even though the target itself is owner-private.
    outside = root / "outside-conversations.json"
    outside.write_text(original.decode().replace("Newest history fixture", "OUTSIDE HISTORY"), encoding="utf-8")
    outside.chmod(0o600)
    saved = snapshot.with_name("fixture-saved-conversations.json")
    snapshot.rename(saved)
    snapshot.symlink_to(outside)
    try:
        enter_command(recovery, "/clear")
        enter_command(recovery, "/conversations")
        expect_transcript(recovery, "Could not read the private conversation list.", "linked history denied")
        assert "OUTSIDE HISTORY" not in clipboard_text(recovery)
    finally:
        snapshot.unlink()
        saved.rename(snapshot)
    assert snapshot.read_bytes() == original


def verify_saved_model_status(recovery, root):
    profile = root / "profile"
    store = profile / "local-providers.json"
    original = store.with_name("fixture-original-providers.json")
    had_original = store.exists()
    if had_original:
        store.rename(original)

    def write_selection(model, source="recovery-status-fixture"):
        staged = store.with_name("fixture-status-selection.json")
        staged.write_text(json.dumps({"version": 1, "sources": [
            {"baseUrl": "http://127.0.0.1:1/PRIVATE-ENDPOINT", "keyRef": "PRIVATE-REFERENCE"}
        ], "choice": {"providerId": source, "modelId": model, "workloadId": "PRIVATE-WORKLOAD"}}), encoding="utf-8")
        staged.chmod(0o600)
        staged.replace(store)

    def status(expected):
        enter_command(recovery, "/clear")
        enter_command(recovery, "/status")
        expect_transcript(recovery, expected, "native saved model selection")
        rendered = clipboard_text(recovery)
        assert not any(marker in rendered for marker in ("PRIVATE-ENDPOINT", "PRIVATE-REFERENCE", "PRIVATE-WORKLOAD"))
        return rendered

    try:
        write_selection("first-status-model")
        before = store.read_bytes()
        status("Model: first-status-model (recovery-status-fixture)")
        assert store.read_bytes() == before
        write_selection("second-status-model")
        assert "first-status-model" not in status("Model: second-status-model (recovery-status-fixture)")
        write_selection("invalid\nPRIVATE-ENDPOINT")
        status("Model: unavailable")
        write_selection("outside-selection")
        outside = root / "outside-model-selection.json"
        store.rename(outside)
        store.symlink_to(outside)
        assert "outside-selection" not in status("Model: unavailable")
    finally:
        if store.exists() or store.is_symlink():
            store.unlink()
        if had_original:
            original.rename(store)


def verify_model(port, recovery):
    prior = bridge(port, "conversations:load")
    extensions = LLAMA_OPTIONS | PROGRESS
    with inference_fixture(extensions=extensions) as first, inference_fixture(extensions=extensions) as (fixture_port, finish, started, cancelled):
        add_source(port, f"http://127.0.0.1:{first[0]}/v1", MODEL)
        endpoint = {"baseUrl": f"http://127.0.0.1:{fixture_port}/v1", "apiKey": "", "protocol": "openai-chat"}
        model = bridge(port, "providers:probe", endpoint)["models"][0]
        bridge(port, "providers:add", endpoint | {"id": "recovery-second", "name": "Recovery Alternate", "models": [model],
                                                 "kind": "llama-cpp", "supportsStreaming": True})
        enter_command(recovery, "/model")
        expect_transcript(recovery, "Use /model <name>", "native model choices")
        selection = clipboard_text(recovery)
        assert "This shell answers on test-model (smoke-local)." in selection and "Recovery Alternate" in selection
        enter_command(recovery, "/model invalid fixture source")
        expect_transcript(recovery, "No configured source or model matches that name.", "native model choice validation")
        assert bridge(port, "model:get")["providerId"] == "smoke-local"
        enter_command(recovery, "/model Recovery Alternate")
        expect_transcript(recovery, "Now answering on test-model (recovery-second).", "native saved model switch")
        assert bridge(port, "model:get") == {"providerId": "recovery-second", "modelId": MODEL}
        enter_command(recovery, "Check this disposable Recovery session")
        rendered = expect_transcript(recovery, "Hello ☀", "native Recovery showed a streamed response")
        assert rendered and not finish.is_set()
        finish.set()
        expect_transcript(recovery, "Hello ☀ from NIL", "native Recovery showed the complete response")
        enter_command(recovery, "Cancel")
        assert started.wait(timeout=4), "second Recovery request reached the private provider"
        x, y, _, height = geometry(recovery)
        # The prompt follows Clear and Stop in the native page's focus order.
        mouse("mousemove", x + 160, y + height - 28, "click", 1, "key", "shift+Tab", "shift+Tab", "space")
        expect_transcript(recovery, "Model response cancelled.", "native Recovery Stop cancelled its model turn")
        assert cancelled.wait(timeout=4), "private provider observed local cancellation"
    assert bridge(port, "conversations:load") == prior


def verify(bundle, root, address, host, mounted):
    with desktop(bundle, root, address) as (app, port, token, window):
        tray = tray_menu(host)
        assert not windows_named(TITLE)
        for route in ("state", "send", "approve", "cancel"):
            reject(port, f"recovery:{route}", 501)
        native_close(window)
        expect_hidden(app, port, token, window)

        menu_click(host, tray, "Recovery shell")
        opened = until(lambda: windows_named(TITLE), "tray opened a native recovery window")
        assert len(opened) == 1 and visible(opened[0])
        recovery = opened[0]
        until(lambda: recovery in xprop("-root", "_NET_ACTIVE_WINDOW"), "recovery window took focus")
        assert not visible(window)

        interface = "Mounted at check" if mounted else "Did not mount at check"
        def read_diagnostics():
            text = clipboard_text(recovery)
            return text if interface in text else None

        text = until(read_diagnostics, "actual native report described the observed main interface")
        for observation in (
            "Ready at launch", "Attached during startup", "Tray at opening", "Available", "Hidden in the tray",
            "Main WebView initialized", "Main page navigation completed", "Main window hidden to the tray",
            "Recent desktop activity", "Recovery diagnostics opened from the tray", "Return to Antimatter",
        ):
            assert observation in text, (observation, text)
        assert all(secret not in text for secret in (token, PRIVATE_MARKER, "/run", "Describe the problem", str(root))), text

        menu_click(host, tray, "Recovery shell")
        expect_hidden(app, port, token, window)
        assert windows_named(TITLE) == [recovery]

        enter_command(recovery, "/help")
        expect_transcript(recovery, "Reload the Antimatter window.", "native /help")
        enter_command(recovery, "/status")
        expect_transcript(recovery, f"Main interface: {interface}", "native /status")
        version = (bundle / "share/antimatter/release-version").read_text(encoding="utf-8").strip()
        expect_transcript(recovery, f"Version: {version}", "native installed release version")
        expect_transcript(recovery, "Model: none configured", "native unconfigured model status")
        enter_command(recovery, "/logs 1")
        until(lambda: clipboard_text(recovery).count("Recovery diagnostics opened from the tray") == 2, "native /logs 1")
        enter_command(recovery, "/not-a-control")
        expect_transcript(recovery, "No such command: /not-a-control. Try /help.", "native error")
        enter_command(recovery, "/clear")
        until(lambda: "No such command:" not in clipboard_text(recovery), "native /clear")
        if not mounted:
            verify_saved_model_status(recovery, root)
            verify_conversation_index(port, recovery, root)
            verify_model(port, recovery)
            workspace = root / "isolated project"
            workspace.mkdir()
            details = workspace.stat()
            saved_folder = {"path": str(workspace), "identity": f"{details.st_dev}:{details.st_ino}"}
            put_private(root / "profile" / "workspaces.json", json.dumps({"version": 1, "roots": [saved_folder]}).encode())
            put_private(root / "profile" / "default-workspace", json.dumps(saved_folder).encode())
            enter_command(recovery, "/workspace")
            expect_transcript(recovery, f"Saved Code folder for model file reads: {workspace}", "native Recovery inherited the Code folder")
            enter_command(recovery, "/run pwd")
            expect_transcript(recovery, "No workspace chosen.", "native command requires a workspace")
            enter_command(recovery, f"/workspace {workspace}")
            expect_transcript(recovery, f"Workspace: {workspace}", "native workspace selection")
            enter_command(recovery, "/clear")
            enter_command(recovery, "/run pwd")
            expect_transcript(recovery, "Command exited with status 0.", "native command finished")
            expect_transcript(recovery, str(workspace), "native working directory")
            enter_command(recovery, "/run sleep 20")
            expect_transcript(recovery, "$ sleep 20", "native process started")
            activity = next((root / "tmp").glob("antimatter-elf.*/recovery-command-active"))
            assert activity.read_text() == "1"
            enter_command(recovery, "/cancel")
            expect_transcript(recovery, "Command cancelled.", "native process cancelled")
            assert activity.read_text() == "0"
            moved = workspace.with_name("moved project")
            workspace.rename(moved)
            workspace.mkdir()
            enter_command(recovery, "/run touch unexpected")
            expect_transcript(recovery, "If the workspace moved, choose it again.", "replaced workspace identity")
            assert not (workspace / "unexpected").exists() and not (moved / "unexpected").exists()
            enter_command(recovery, f"/workspace {workspace}")
            git(workspace, "init", "-q", "-b", "native-recovery-fixture")
            commit(workspace, "notes.txt", "Record the native Recovery note")
            (workspace / "notes.txt").write_text("synthetic native Recovery note")
            other = root / "outside-recovery-note"
            other.write_text("synthetic excluded Recovery note")
            (workspace / "outside.txt").symlink_to(other)
            reads = [[call("read", "read_file", path="notes.txt"), call("search", "search_text", query="synthetic"),
                      call("git", "git_status"),
                      call("escaped", "read_file", path="outside.txt")]]
            with provider({"Read selected workspace": reads}) as (url, seen):
                bridge(port, "providers:add", {"id": "recovery-with-tools", "name": "Recovery rooted fixture",
                                             "kind": "openai-compatible", "protocol": "openai-chat", "baseUrl": url, "apiKey": "",
                                             "models": [{"id": MODEL, "name": "Fixture model"}]})
                bridge(port, "model:set", "recovery-with-tools", MODEL)
                enter_command(recovery, "Read selected workspace")
                expect_transcript(recovery, "Fixture finished.", "native Recovery read the selected workspace")
                requests = seen["Read selected workspace"]
                assert {row["function"]["name"] for row in requests[0]["tools"]} == RECOVERY_READ_TOOLS | {"edit_file", "write_file"}
                direct, search, status, linked = [row["content"] for row in tool_results(requests[1])]
                assert "synthetic native Recovery note" in direct
                assert "notes.txt:1: synthetic native Recovery note" in search and "excluded" not in search
                assert "branch: native-recovery-fixture" in status and " M notes.txt" in status
                assert "Could not read that workspace file" in linked
        if mounted:
            # Return remains usable with the same focus and keyboard behavior.
            mouse("key", "Tab", "Return")
        else:
            # Simulate repairing only the disposable main page before reloading.
            # The repaired renderer records a marker only after its reattached
            # authority succeeds on the native desktop bridge.
            (bundle / "share/antimatter/renderer/index.html").write_text(
                """<!doctype html><title>Antimatter</title><meta charset="utf-8"><div id="root"></div>
                <script>
                    const bridge = (channel, ...args) => fetch('/api/bridge', {
                        method: 'POST', headers: {'Content-Type': 'application/json'},
                        body: JSON.stringify({channel, args})
                    }).then(response => response.json());
                    const marker = setInterval(async () => {
                        const owner = window.__antimatterWindowAuthority;
                        if (typeof owner !== 'string') return;
                        clearInterval(marker);
                        const windowState = await bridge('desktop:window-state', owner);
                        if (!windowState.ok || !windowState.result.windowActions.length) return;
                        await bridge('conversations:save', {version: 1, activeThreadId: 'recovered', threads: [{
                            id: 'recovered', title: 'Recovered desktop controls fixture', createdAt: 1,
                            messages: [{id: 'result', role: 'assistant', content: 'Reattached authority'}]
                        }]});
                    }, 20);
                </script>""",
                encoding="utf-8",
            )
            enter_command(recovery, "/reload")
            previous = token
            token = until(lambda: (current := authority(root / "tmp")) and current != previous and current,
                          "Recovery reload issued fresh native authority")
            reject(port, "desktop:window-action", 403, "minimize", previous)
        expect_shown(app, port, token, window)
        until(lambda: not visible(recovery), "native return or reload closed Recovery")
        if not mounted:
            until(lambda: any(thread["id"] == "recovered" for thread in bridge(port, "conversations:load")["threads"]),
                  "reload reattached main desktop authority")

        menu_click(host, tray, "Recovery shell")
        reopened = until(lambda: windows_named(TITLE), "tray reopened diagnostics")
        native_close(reopened[0])
        until(lambda: not windows_named(TITLE), "native window close dismissed diagnostics")
        assert visible(window) and app.poll() is None
        menu_click(host, tray, "Quit")
        expect_exit(app, window)
        until(lambda: not registered_items(host), "recovery fixture unregistered its tray item")


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--package", type=Path, default=DEFAULT_PACKAGE)
    parser.add_argument("--window-manager", type=Path, required=True)
    args = parser.parse_args()
    if not os.environ.get("DISPLAY") or "window id" in xprop("-root", "_NET_SUPPORTING_WM_CHECK"):
        parser.error("Use an isolated Xvfb display without a window manager.")
    bundle = args.package.resolve()
    with tempfile.TemporaryDirectory(prefix="antimatter-recovery-") as directory:
        root = Path(directory)
        broken_bundle = root / "broken-main"
        shutil.copytree(bundle, broken_bundle)
        (broken_bundle / "share/antimatter/renderer/index.html").write_text(
            f'<!doctype html><title>Antimatter</title><meta charset="utf-8"><div id="root"></div><p>{PRIVATE_MARKER}</p>',
            encoding="utf-8",
        )
        with private_bus(root) as address:
            manager = subprocess.Popen([args.window_manager], env=app_env(root / "manager", address),
                                       stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
            try:
                until(lambda: "window id" in xprop("-root", "_NET_SUPPORTING_WM_CHECK"), "X11 window manager")
                with watcher(address), tray_host(address) as host:
                    verify(bundle, root / "healthy", address, host, True)
                    verify(broken_bundle, root / "missing-root", address, host, False)
            finally:
                manager.terminate()
                manager.wait(timeout=5)
    print("Native Recovery bounded and redacted its newest conversation titles, refused linked storage, ran workspace commands, and restored desktop controls.")


if __name__ == "__main__":
    main()
