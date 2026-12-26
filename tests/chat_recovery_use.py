#!/usr/bin/env python3
"""Verify read-only Chat Recovery calls against a native shell and an expired owner."""

import argparse
import json
import os
from pathlib import Path
import shutil
import signal
import subprocess
import sys
from tempfile import TemporaryDirectory
from threading import Event

from agent_tasks import application
from chat_partial_recovery import prepare
from desktop_about_window import windows_named, xprop
from desktop_recovery_diagnostics import TITLE, clipboard_text, enter_command, expect_transcript
from desktop_recovery_file_edits import review_button
from desktop_client_chrome import mouse
from desktop_tray import app_env, desktop, expect_hidden, menu_click, native_close, private_bus, tray_host, tray_menu, visible, watcher
from desktop_window_actions import until
from elf_package import bridge
from local_chat import MODEL, add_source
from memory_tools import Turn, call, names, provider, tool_results
from movie_media import private_dir, put_private
from movie_workbench import OWNER
from recovery_inference import RECOVERY_READ_TOOLS
from workspace_bridge import create_threads


TOOL = "recovery_use"
SLOT = "recovery-chat-query.json"
INFERENCE = "recovery-inference-request.json"
FRAME = "recovery-inference-frame.json"


def json_file(path):
    try:
        return json.loads(path.read_bytes())
    except FileNotFoundError:
        return {}


def replace_private(path, data):
    staged = path.with_suffix(".fixture")
    put_private(staged, data)
    staged.replace(path)


def chat_fixture(port, url, owner):
    model = add_source(port, url, MODEL)
    bridge(port, "model:set", model["id"], MODEL)
    create_threads(port, "active-chat", "same-project-visible-title", "other-project-private-title", "unconfirmed-private-title")
    page = "private-recovery-use-page"
    assert bridge(port, "chat:renderer-ready", owner, page)
    return model, chat_invoker(model, owner, page)


def chat_invoker(model, owner, page):
    def invoke(target, channel, *args):
        if channel == "chat:stream":
            request, = args
            saved = prepare(target, model, request["messages"][-1]["content"], request["requestId"].lower().replace(" ", "-"), request["threadId"])
            return bridge(target, channel, saved | {"accessMode": request["accessMode"], "useTools": request["useTools"]}, owner, page)
        return bridge(target, channel, *args)

    return invoke


def native_checks(bundle, root, address, host):
    current = private_dir(root / "current project")
    outside = private_dir(root / "another project")
    marker = outside / "unexpected-effect"
    scenarios = {}
    with provider(scenarios) as (url, seen), desktop(bundle, root, address) as (app, port, owner, window):
        tray = tray_menu(host)
        exchange = next((root / "tmp").glob("antimatter-elf.*/window-authority")).parent
        model, invoke = chat_fixture(port, url, owner)
        def grant(folder):
            stat = folder.stat()
            return {"path": str(folder), "identity": f"{stat.st_dev}:{stat.st_ino}"}

        profile = root / "profile"
        replace_private(profile / "workspaces.json", json.dumps({
            "version": 1, "roots": [grant(current), grant(outside)],
        }).encode())
        snap = profile / "conversations.json"
        fixture = json_file(snap)
        threads = {thread["id"]: thread for thread in fixture["threads"]}
        for key, folder in (("active-chat", current), ("same-project-visible-title", current), ("other-project-private-title", outside)):
            threads[key].update(directory=str(folder), workspaceBinding=grant(folder) | {"confirmed": True})
        threads["active-chat"]["draft"] = "PRIVATE DRAFT"
        threads["same-project-visible-title"]["messages"] = [
            {"id": "private-history", "role": "user", "content": "PRIVATE HISTORY", "meta": {"createdAt": 42}},
        ]
        binding = threads["active-chat"]["workspaceBinding"]
        fixture["threads"].extend([
            {"id": "stale-id", "title": "stale-identity-private-title", "directory": str(current),
             "workspaceBinding": binding | {"identity": "0:1"}, "createdAt": 1, "messages": []},
            {"id": "unconfirmed-id", "title": "wrong-grant-private-title", "directory": str(current),
             "workspaceBinding": binding | {"confirmed": False}, "createdAt": 2, "messages": []},
        ])
        replace_private(snap, json.dumps(fixture).encode())

        def choose_recovery(folder):
            native_close(window)
            expect_hidden(app, port, owner, window)
            menu_click(host, tray, "Recovery shell")
            child = until(lambda: next((item for item in windows_named(TITLE) if visible(item)), None), "native Recovery appears")
            enter_command(child, f"/workspace {folder}")
            expect_transcript(child, f"Workspace: {folder}", "native Recovery stored the selected workspace")
            enter_command(child, "/exit")
            until(lambda: visible(window) and not visible(child), "main UI returned from Recovery")

        def run(prompt, *calls, mode="ask"):
            scenarios[prompt] = [calls]
            turn = Turn(port, model, prompt, thread="active-chat", mode=mode, invoke_bridge=invoke, wait_seconds=18)
            turn.finish()
            assert not json_file(exchange / SLOT), json_file(exchange / SLOT)
            return {item["tool_call_id"]: item["content"] for item in tool_results(seen[prompt][-1])}

        choose_recovery(outside)
        status_file = exchange / "recovery-status.json"
        original_status = json_file(status_file)
        assert original_status["workspace"] == str(outside) and not original_status["visible"]
        report = run("Read the native Recovery shell", call("help", TOOL, line="/help"), call("status", TOOL, line="/status"),
                     call("logs", TOOL, line="/logs 1"), call("workspace", TOOL, line="/workspace"),
                     call("conversations", TOOL, line="/conversations"))
        assert TOOL in names(seen["Read the native Recovery shell"][0])
        assert "/logs [n]" in report["help"] and "/run" not in report["help"]
        assert "Ready at launch" in report["status"] and f"Model: {MODEL} ({model['id']})" in report["status"]
        assert report["workspace"] == "No Recovery workspace is confirmed for this conversation."
        assert report["logs"] == "Main window shown", report["logs"]
        assert "same-project-visible-title" in report["conversations"]
        assert not any(item in str(report) for item in (
            str(outside), str(current), "other-project-private-title", "unconfirmed-private-title",
            "stale-identity-private-title", "wrong-grant-private-title", "PRIVATE HISTORY", "PRIVATE DRAFT",
        )), report
        assert json_file(status_file) == original_status and not windows_named(TITLE)

        choose_recovery(current)
        original_status = json_file(status_file)
        report = run("Read the matching Recovery workspace", call("workspace", TOOL, line="/workspace"))
        assert report["workspace"] == f"Workspace: {current}"
        report = run("Reject all effects", call("set", TOOL, line=f"/workspace {outside}"),
                     call("run", TOOL, line=f"/run touch '{marker}'"), call("clear", TOOL, line="/clear"),
                     call("payload", TOOL, line="/help\n/restart"), call("logs", TOOL, line="/logs 401"),
                     call("extra", TOOL, line="/status", path=str(outside)))
        assert report.pop("set") == "Choose the exact workspace already confirmed for this conversation."
        assert len(report) == 5 and all("single line" in value or "accepts only" in value for value in report.values()), report
        assert not marker.exists() and json_file(status_file) == original_status and not windows_named(TITLE)
        report = run("Read mode rejects Recovery", call("denied", TOOL, line="/help"), mode="read")
        assert TOOL not in names(seen["Read mode rejects Recovery"][0])
        assert "current native conversation" in report["denied"], report
        menu_click(host, tray, "Quit")
        assert app.wait(timeout=12) == 0


def revocation_checks(bundle, root):
    profile = private_dir(root / "profile")
    server = root / "server"
    exchange = server / "exchange"
    path = exchange / SLOT
    scenarios = {name: [[call(name, TOOL, line="/help")]] for name in ("cancel", "switch", "rotate")}
    with provider(scenarios) as (url, seen), application(bundle, server, profile) as (port, process):
        model, invoke = chat_fixture(port, url, OWNER)
        put_private(exchange / "recovery-status.json", b"{}")

        def pending(name):
            turn = Turn(port, model, name, thread="active-chat", invoke_bridge=invoke)
            turn.poll_until(lambda _: any(row["toolName"] == TOOL and row["status"] == "running" for row in turn.activities()))
            request = json_file(path)
            assert request["phase"] == "request" and request["owner"] == OWNER
            return turn, request

        cancelled, _ = pending("cancel")
        assert cancelled.invoke("chat:cancel")
        cancelled.finish("cancelled")
        assert json_file(path) == {} and len(seen["cancel"]) == 1

        def reject_stale_result(name, change, marker):
            turn, request = pending(name)
            process.send_signal(signal.SIGSTOP)
            try:
                change()
                replace_private(path, json.dumps({
                    "id": request["id"], "phase": "done", "expires": request["expires"], "output": marker,
                }).encode())
            finally:
                process.send_signal(signal.SIGCONT)
            turn.finish()
            assert any(item["status"] == "denied" for item in turn.activities())
            assert all(marker not in message["content"] for message in tool_results(seen[name][-1]))
            assert json_file(path) == {}

        def select(thread):
            snapshot = profile / "conversations.json"
            saved = json_file(snapshot) | {"activeThreadId": thread}
            replace_private(snapshot, json.dumps(saved).encode())

        reject_stale_result("switch", lambda: select("other-project-private-title"), "inactive-thread-result")
        select("active-chat")
        reject_stale_result("rotate", lambda: replace_private(exchange / "window-authority", b"2" * 48), "expired-owner-result")


def idle_recovery_bundle(bundle, root):
    # Keep the main page idle so it cannot overwrite a synthetic Chat client's
    # saved threads or registration. The embedded native Recovery page is unchanged.
    isolated = root / "idle-main"
    shutil.copytree(bundle, isolated, symlinks=True)
    (isolated / "share/antimatter/renderer/index.html").write_text(
        '<!doctype html><title>Antimatter</title><div id="root"><main>Private Recovery fixture</main></div>',
        encoding="utf-8",
    )
    return isolated


def model_approval_checks(bundle, root, address, host):
    target = "exact-recovery-alt"
    alias = "Alternate display label"
    scenarios = {}
    isolated = idle_recovery_bundle(bundle, root)
    with provider(scenarios) as (url, seen), desktop(isolated, root, address) as (app, port, owner, _):
        tray = tray_menu(host)
        profile = root / "profile"
        catalog = profile / "local-providers.json"
        exchange = next((root / "tmp").glob("antimatter-elf.*/window-authority")).parent
        heading = "Change the selected model?"

        def mapped_recovery():
            return next((item for item in windows_named(TITLE) if visible(item)), None)

        def open_recovery():
            menu_click(host, tray, "Recovery shell")
            child = until(mapped_recovery, "shown native Recovery window")
            until(lambda: json_file(exchange / "recovery-status.json").get("visible"), "ready native Recovery window")
            return child

        model, invoke = chat_fixture(port, url, owner)
        bridge(port, "providers:model-declare", model["id"], {"id": target, "name": alias})
        original = catalog.read_bytes()

        def start(label, line=f"/model {target}", thread="active-chat"):
            scenarios[label] = [[call(label, TOOL, line=line)]]
            return Turn(port, model, label, thread=thread, invoke_bridge=invoke, wait_seconds=36)

        def finish(turn, label, expected):
            turn.finish()
            results = tool_results(seen[label][-1])
            assert len(results) == 1 and expected in results[0]["content"], results
            assert json_file(exchange / SLOT) == {}

        def expect_review(child):
            report = expect_transcript(child, heading, "request shown in native Recovery")
            assert f'Model ID: "{target}"' in report and f'Source ID: "{model["id"]}"' in report, report
            assert json_file(exchange / SLOT)["phase"] == "request"
            assert json_file(catalog)["choice"]["modelId"] == MODEL

        finish(start("closed"), "closed", "Open the native Recovery window")
        assert catalog.read_bytes() == original and not windows_named(TITLE)

        child = open_recovery()
        finish(start("alias", f"/model {alias}"), "alias", "exact ID")
        finish(start("missing", "/model"), "missing", "exact configured model ID")
        other_catalog = json.loads(original)
        other_catalog["sources"].append(other_catalog["sources"][0] | {"id": "duplicate-source"})
        replace_private(catalog, json.dumps(other_catalog).encode())
        finish(start("duplicate"), "duplicate", "No uniquely configured model")
        replace_private(catalog, original)
        assert heading not in clipboard_text(child)

        turn = start("decline")
        expect_review(child)
        request = json_file(exchange / SLOT)
        assert bridge(port, "tools:approve", turn.token["id"], turn.token["receipt"], request["id"], True,
                      owner, "private-recovery-use-page") is False
        review_button(child, 4)
        finish(turn, "decline", "declined in Recovery")
        assert catalog.read_bytes() == original

        turn = start("stale-catalog")
        expect_review(child)
        replace_private(catalog, original)
        review_button(child, 5)
        finish(turn, "stale-catalog", "configured models or selection changed")
        assert catalog.read_bytes() == original

        turn = start("cancel-model")
        expect_review(child)
        assert turn.invoke("chat:cancel")
        turn.finish("cancelled")
        until(lambda: heading not in clipboard_text(child), "Chat cancellation removed the native model approval")
        assert catalog.read_bytes() == original and len(seen["cancel-model"]) == 1

        turn = start("hidden-model")
        expect_review(child)
        mouse("windowminimize", child)
        until(lambda: not visible(child), "native Recovery presentation minimized")
        finish(turn, "hidden-model", "approval is no longer current")
        child = open_recovery()
        assert heading not in clipboard_text(child) and catalog.read_bytes() == original

        turn = start("stale-workspace")
        expect_review(child)
        snapshot = profile / "conversations.json"
        saved = json_file(snapshot)
        project = private_dir(root / "fixture project")
        stat = project.stat()
        binding = {"path": str(project), "identity": f"{stat.st_dev}:{stat.st_ino}"}
        replace_private(profile / "workspaces.json", json.dumps({"version": 1, "roots": [binding]}).encode())
        bound = next(item for item in saved["threads"] if item["id"] == "active-chat")
        bound.update(directory=str(project), workspaceBinding=binding | {"confirmed": True})
        replace_private(snapshot, json.dumps(saved).encode())
        finish(turn, "stale-workspace", "conversation changed")
        assert catalog.read_bytes() == original
        until(lambda: heading not in clipboard_text(child), "workspace change removed the model approval")

        turn = start("approve-model")
        expect_review(child)
        review_button(child, 5)
        finish(turn, "approve-model", f"Now answering on {target} ({model['id']})")
        changed = json_file(catalog)
        assert changed == json.loads(original) | {"choice": {"providerId": model["id"], "modelId": target}}, changed
        until(lambda: heading not in clipboard_text(child), "approved receipt removed the native approval")
        enter_command(child, "/status")
        expect_transcript(child, f"Model: {target} ({model['id']})", "native status reads the committed exact model")

        # Profile authority can change while a native confirmation is on screen.
        def select_thread(thread):
            snapshot = bridge(port, "conversations:load") | {"activeThreadId": thread}
            assert bridge(port, "conversations:save", snapshot)["activeThreadId"] == thread

        select_thread("same-project-visible-title")
        turn = start("retired-model", f"/model {MODEL}", "same-project-visible-title")
        expect_transcript(child, f'Model ID: "{MODEL}"', "next exact model reached a fresh native review")
        replacement_page = "private-recovery-replacement-page"
        assert bridge(port, "chat:renderer-ready", owner, replacement_page)
        turn.finish("cancelled")
        until(lambda: heading not in clipboard_text(child), "page retirement removed the native model approval")
        assert json_file(catalog) == changed and len(seen["retired-model"]) == 1

        invoke = chat_invoker(model, owner, replacement_page)
        select_thread("other-project-private-title")
        turn = start("new-owner", f"/model {MODEL}", "other-project-private-title")
        expect_transcript(child, f'Model ID: "{MODEL}"', "fresh approved choice awaited a real click")
        replace_private(exchange / "window-authority", b"3" * 48)
        turn.poll_until(lambda update: update["phase"] != "running")
        until(lambda: heading not in clipboard_text(child), "old window owner lost the visible approval")
        assert json_file(catalog) == changed and json_file(exchange / SLOT) == {}
        menu_click(host, tray, "Quit")
        assert app.wait(timeout=12) == 0


def workspace_approval_checks(bundle, root, address, host):
    chosen = private_dir(root / "current grant")
    previous = private_dir(root / "previous Recovery workspace")

    def binding(folder):
        info = folder.stat()
        return {"path": str(folder), "identity": f"{info.st_dev}:{info.st_ino}"}

    scopes = (binding(chosen), binding(previous))
    original = scopes[0] | {"confirmed": True, "grantId": "native-test-grant"}
    scenarios = {}
    heading = "Use this Recovery workspace?"
    with provider(scenarios) as (url, seen), desktop(idle_recovery_bundle(bundle, root), root, address) as (app, port, owner, _):
        tray = tray_menu(host)
        profile = root / "profile"
        snapshot = profile / "conversations.json"
        registry = profile / "workspaces.json"
        default = profile / "default-workspace"
        exchange = next((root / "tmp").glob("antimatter-elf.*/window-authority")).parent
        model, invoke = chat_fixture(port, url, owner)
        replace_private(registry, json.dumps({"version": 1, "roots": list(scopes)}).encode())
        replace_private(default, json.dumps(scopes[1]).encode())
        devices = {item: item.read_bytes() for item in (registry, default)}

        def set_grant(grant):
            saved = bridge(port, "conversations:load")
            source = next(item for item in saved["threads"] if item["id"] == "active-chat")
            source.update(directory=str(chosen), workspaceBinding=grant)
            replace_private(snapshot, json.dumps(saved).encode())

        def open_child():
            menu_click(host, tray, "Recovery shell")
            child = until(lambda: next((item for item in windows_named(TITLE) if visible(item)), None), "visible native Recovery child")
            until(lambda: json_file(exchange / "recovery-status.json").get("visible"), "native Recovery input mounted")
            return child

        def current_workspace():
            return json_file(exchange / "recovery-status.json").get("workspace")

        def start(label, line=f"/workspace {chosen}"):
            scenarios[label] = [[call(label, TOOL, line=line)]]
            return Turn(port, model, label, thread="active-chat", invoke_bridge=invoke, wait_seconds=18)

        def finish(turn, label, expected):
            turn.finish()
            results = tool_results(seen[label][-1])
            assert len(results) == 1 and expected in results[0]["content"], results
            assert json_file(exchange / SLOT) == {}

        def pending(label):
            turn = start(label)
            displayed = expect_transcript(child, heading, "visible trusted workspace approval")
            assert f'Workspace: "{chosen}"' in displayed and "Later Recovery commands can operate in this folder." in displayed, displayed
            assert current_workspace() == str(previous)
            return turn

        set_grant(original)
        finish(start("workspace-window-closed"), "workspace-window-closed", "Open the native Recovery window")
        assert not windows_named(TITLE) and current_workspace() == ""
        child = open_child()
        enter_command(child, f"/workspace {previous}", click_run=True)
        expect_transcript(child, f"Workspace: {previous}", "existing native Recovery workspace selected")
        finish(start("workspace-other", f"/workspace {previous}"), "workspace-other", "exact workspace already confirmed")
        finish(start("workspace-alias", f"/workspace {chosen}/."), "workspace-alias", "exact workspace already confirmed")
        assert current_workspace() == str(previous) and heading not in clipboard_text(child)

        turn = pending("workspace-decline")
        record = json_file(exchange / SLOT)
        assert bridge(port, "tools:approve", turn.token["id"], turn.token["receipt"], record["id"], True,
                      owner, "private-recovery-use-page") is False
        review_button(child, 4)
        finish(turn, "workspace-decline", "workspace change was declined in Recovery")
        assert current_workspace() == str(previous)

        turn = pending("workspace-grant-replaced")
        renewed = original | {"grantId": "replacement-test-grant"}
        set_grant(renewed)
        finish(turn, "workspace-grant-replaced", "conversation changed")
        until(lambda: heading not in clipboard_text(child), "rebound grant dismissed the old review")
        assert current_workspace() == str(previous)

        turn = pending("workspace-folder-replaced")
        moved = root / "moved grant"
        chosen.rename(moved)
        private_dir(chosen)
        try:
            finish(turn, "workspace-folder-replaced", "conversation changed")
            until(lambda: heading not in clipboard_text(child), "replaced folder dismissed the old review")
            assert current_workspace() == str(previous)
        finally:
            chosen.rmdir()
            moved.rename(chosen)

        turn = pending("workspace-minimized")
        mouse("windowminimize", child)
        until(lambda: not visible(child), "native workspace approval lost its presentation")
        finish(turn, "workspace-minimized", "approval is no longer current")
        child = open_child()
        assert heading not in clipboard_text(child) and current_workspace() == str(previous)

        turn = pending("workspace-page-retired")
        page = "native-workspace-replacement-page"
        assert bridge(port, "chat:renderer-ready", owner, page)
        turn.finish("cancelled")
        until(lambda: heading not in clipboard_text(child), "old Chat page retired its workspace approval")
        assert current_workspace() == str(previous)
        invoke = chat_invoker(model, owner, page)

        turn = pending("workspace-accept")
        review_button(child, 5)
        finish(turn, "workspace-accept", f"Workspace: {chosen}")
        until(lambda: current_workspace() == str(chosen), "approved folder became the native Recovery workspace")
        finish(start("inspect-workspace", "/workspace"), "inspect-workspace", f"Workspace: {chosen}")
        encounter = next(item for item in json_file(snapshot)["threads"] if item["id"] == "active-chat")
        assert encounter["workspaceBinding"] == renewed and encounter["directory"] == str(chosen)
        assert {item: item.read_bytes() for item in devices} == devices
        assert heading not in clipboard_text(child)
        menu_click(host, tray, "Quit")
        assert app.wait(timeout=12) == 0


def prompt_checks(bundle, root, address, host):
    scoped = private_dir(root / "granted project")
    outside = private_dir(root / "unrelated Recovery project")
    (scoped / "shared.txt").write_text("CURRENT-PRIVATE-TEXT")
    (scoped / "listed-only.txt").write_text("listed")
    (outside / "shared.txt").write_text("OTHER-PRIVATE-TEXT")
    (outside / "outside-listing.txt").write_text("none")
    original_files = {file: file.read_bytes() for folder in (scoped, outside) for file in folder.iterdir()}
    marker = "isolated private Recovery answer"
    scenario = {
        "plain read-only inspection": [
            [call("list", "list_directory"), call("read", "read_file", path="shared.txt"),
             call("escape", "read_file", path=str(outside / "shared.txt"))],
            [call("write", "write_file", path="forbidden.txt", content="unexpected"),
             call("recur", TOOL, line="Unexpected recursion")],
            {"choices": [{"message": {"content": marker}, "finish_reason": "stop"}]},
        ],
        "manual workspace-only prompt": [],
        "held private cancellation": [],
        "held private changed grant": [],
        "held private retired page": [],
        "held private retired owner": [],
    }
    gates = {name: Event() for name in scenario if name.startswith(("held private", "manual"))}

    def block(prompt, round_number):
        if prompt in gates and round_number == 0:
            assert gates[prompt].wait(14), prompt

    mirror = idle_recovery_bundle(bundle, root)
    with provider(scenario, before_response=block) as (url, seen), desktop(mirror, root, address) as (app, port, owner, _):
        tray = tray_menu(host)
        profile = root / "profile"
        snapshot = profile / "conversations.json"
        exchange = next((root / "tmp").glob("antimatter-elf.*/window-authority")).parent
        model, invoke = chat_fixture(port, url, owner)
        menu_click(host, tray, "Recovery shell")
        child = until(lambda: next((item for item in windows_named(TITLE) if visible(item)), None), "shown native Recovery")
        enter_command(child, f"/workspace {outside}")
        expect_transcript(child, f"Workspace: {outside}", "human Recovery selected another workspace")
        initial_notes = clipboard_text(child)

        def call_prompt(name, prompt, thread="active-chat"):
            scenario[name] = [[call(name, TOOL, line=prompt)]]
            return Turn(port, model, name, thread=thread, invoke_bridge=invoke, wait_seconds=18)

        def finish(turn, prompt, expected):
            turn.finish()
            results = tool_results(seen[prompt][-1])
            assert len(results) == 1 and expected in results[0]["content"], results
            return results[0]["content"]

        def folder_binding(directory):
            stat = directory.stat()
            return {"path": str(directory), "identity": f"{stat.st_dev}:{stat.st_ino}"}

        project_binding = folder_binding(scoped)
        fallback = folder_binding(outside)
        replace_private(profile / "workspaces.json", json.dumps({"version": 1, "roots": [project_binding, fallback]}).encode())
        replace_private(profile / "default-workspace", json.dumps(fallback).encode())

        finish(call_prompt("no-root", "unbound request"), "no-root", "confirmed workspace")
        assert "unbound request" not in seen and json_file(exchange / INFERENCE) == {}

        def grant_threads(grant):
            saved = json_file(snapshot)
            for thread in saved["threads"]:
                thread.update(directory=str(scoped), workspaceBinding=project_binding | {"confirmed": True, "grantId": grant})
            replace_private(snapshot, json.dumps(saved).encode())

        grant_threads("first-test-grant")
        finish(call_prompt("workspace-read", "plain read-only inspection"), "workspace-read", marker)
        inner = seen["plain read-only inspection"]
        assert len(inner) == 3 and names(inner[0]) == RECOVERY_READ_TOOLS, inner
        assert [row["content"] for row in inner[0]["messages"] if row["role"] == "user"] == ["plain read-only inspection"]
        observed = {item["tool_call_id"]: item["content"] for item in tool_results(inner[-1])}
        assert "listed-only.txt" in observed["list"] and "CURRENT-PRIVATE-TEXT" in observed["read"], observed
        assert "OTHER-PRIVATE-TEXT" not in str(observed) and "outside-listing.txt" not in str(observed), observed
        assert {"escape", "write", "recur"} <= observed.keys()
        assert not (scoped / "forbidden.txt").exists() and "Unexpected recursion" not in seen
        assert clipboard_text(child) == initial_notes

        enter_command(child, "manual workspace-only prompt")
        expect_transcript(child, "manual workspace-only prompt", "manual Recovery holds its request visibly")
        until(lambda: "manual workspace-only prompt" in seen, "manual Recovery request occupied the single slot")
        manual = json_file(exchange / INFERENCE)
        finish(call_prompt("busy", "another private request"), "busy", "Recovery already has a turn")
        assert json_file(exchange / INFERENCE) == manual and "another private request" not in seen
        gates["manual workspace-only prompt"].set()
        expect_transcript(child, "Fixture finished.", "existing human request completed without replacement")
        until(lambda: json_file(exchange / INFERENCE) == {}, "human request released its slot")
        original_notes = clipboard_text(child)

        def pending(label, prompt, thread="active-chat"):
            turn = call_prompt(label, prompt, thread)
            until(lambda: prompt in seen, "private Recovery model request began")
            captured = json_file(exchange / INFERENCE)
            assert captured["origin"] == "chat" and captured["workspacePath"] == str(scoped)
            assert captured["chatThread"] == thread and captured["chatOwner"] == owner
            assert not captured.get("reviewEdits")
            return turn

        def retired(prompt):
            gates[prompt].set()
            until(lambda: json_file(exchange / INFERENCE) == {} and json_file(exchange / FRAME) == {},
                  "private receipt and any late reply retired")
            assert clipboard_text(child) == original_notes

        plain = "held private cancellation"
        turn = pending("cancel-prompt", plain)
        assert turn.invoke("chat:cancel")
        turn.finish("cancelled")
        retired(plain)
        assert len(seen["cancel-prompt"]) == 1

        plain = "held private changed grant"
        turn = pending("workspace-change", plain)
        grant_threads("new-test-grant")
        gates[plain].set()
        answer = finish(turn, "workspace-change", "changed")
        assert "Fixture finished." not in answer
        retired(plain)

        plain = "held private retired page"
        turn = pending("page-change", plain)
        page = "prompt-replacement-page"
        assert bridge(port, "chat:renderer-ready", owner, page)
        turn.finish("cancelled")
        retired(plain)
        assert len(seen["page-change"]) == 1

        invoke = chat_invoker(model, owner, page)
        plain = "held private retired owner"
        turn = pending("owner-change", plain)
        replace_private(exchange / "window-authority", b"4" * 48)
        turn.poll_until(lambda update: update["phase"] != "running")
        retired(plain)
        assert all("Fixture finished." not in row["content"] for row in tool_results(seen["owner-change"][-1]))
        assert {file: file.read_bytes() for folder in (scoped, outside) for file in folder.iterdir()} == original_files
        menu_click(host, tray, "Quit")
        assert app.wait(timeout=12) == 0


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    for name in ("package", "xvfb-run", "openbox"):
        parser.add_argument("--" + name, type=lambda item: Path(item).resolve(strict=True), required=True)
    case = parser.add_mutually_exclusive_group()
    case.add_argument("--model-approval", action="store_true", help="Run native exact-model approval checks.")
    case.add_argument("--prompt", action="store_true", help="Run scoped plain-prompt checks.")
    case.add_argument("--workspace-approval", action="store_true", help="Run exact workspace approval checks.")
    parser.add_argument("--private-display", action="store_true", help=argparse.SUPPRESS)
    args = parser.parse_args()
    with TemporaryDirectory(prefix="am-recovery-use-") as directory:
        root = Path(directory)
        if not args.private_display:
            if not (args.model_approval or args.prompt or args.workspace_approval):
                revocation_checks(args.package, root)
            auth = root / "Xauthority"
            env = {key: value for key, value in os.environ.items() if key not in (
                "DISPLAY", "WAYLAND_DISPLAY", "WAYLAND_SOCKET", "DBUS_SESSION_BUS_ADDRESS", "XAUTHORITY",
            )}
            env.update(HOME=directory, XDG_RUNTIME_DIR=directory, AM_RECOVERY_TEST_AUTHORITY=str(auth),
                       PATH=f"{args.xvfb_run.parent}:/usr/bin:/bin")
            subprocess.run([args.xvfb_run, "-a", "-f", auth, "-s", "-screen 0 1450x1050x24 -nolisten tcp",
                            sys.executable, __file__, *sys.argv[1:], "--private-display"], env=env, check=True, timeout=115)
            if args.model_approval:
                print("Packaged Recovery required a fresh native choice for a configured model and withheld stale approvals.")
            elif args.prompt:
                print("Packaged Chat ran an isolated Recovery prompt with scoped reads, single-owner cancellation, and no human transcript changes.")
            elif args.workspace_approval:
                print("Packaged Recovery confirmed only the current Chat workspace through a one-use native approval.")
            else:
                print("Packaged native Chat read the scoped Recovery shell. Side effects, stale owners, and cancelled calls were withheld.")
            return
        auth = os.environ.get("AM_RECOVERY_TEST_AUTHORITY")
        if not auth or os.environ.get("XAUTHORITY") != auth or not Path(auth).is_file():
            parser.error("Run this test using its own private Xvfb.")
        with private_bus(root) as address, subprocess.Popen(
            [args.openbox, "--sm-disable"], env=app_env(root / "manager", address),
            stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL,
        ) as manager:
            try:
                until(lambda: "window id" in xprop("-root", "_NET_SUPPORTING_WM_CHECK"), "private X11 window manager")
                with watcher(address), tray_host(address) as host:
                    verify = native_checks
                    if args.prompt:
                        verify = prompt_checks
                    elif args.model_approval:
                        verify = model_approval_checks
                    elif args.workspace_approval:
                        verify = workspace_approval_checks
                    verify(args.package, private_dir(root / "desktop"), address, host)
            finally:
                if manager.poll() is None:
                    manager.terminate()


if __name__ == "__main__":
    main()
