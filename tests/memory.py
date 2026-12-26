#!/usr/bin/env python3
"""Exercise private manual Memory and its controls through the Matrix bridge."""

import argparse
from contextlib import contextmanager
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
import json
from pathlib import Path
import secrets
import stat
import tempfile
from threading import Thread
import time

from elf_package import packaged_server, private_env
from local_chat import MODEL, add_source, start_payload, wait_for_update
from smoke import bridge, serve
from workspace_bridge import create_threads, pick


@contextmanager
def provider():
    seen = []

    class Source(BaseHTTPRequestHandler):
        def log_message(self, *_args):
            pass

        def respond(self, payload):
            body = json.dumps(payload).encode()
            self.send_response(200)
            self.send_header("Content-Type", "application/json")
            self.send_header("Content-Length", str(len(body)))
            self.end_headers()
            self.wfile.write(body)

        def do_GET(self):
            assert self.path == "/v1/models"
            self.respond({"data": [{"id": MODEL, "name": "Fixture"}]})

        def do_POST(self):
            assert self.path == "/v1/chat/completions"
            seen.append(json.loads(self.rfile.read(int(self.headers["Content-Length"]))))
            self.respond({"choices": [{"message": {"content": "Fixture response"}, "finish_reason": "stop"}]})

    with ThreadingHTTPServer(("127.0.0.1", 0), Source) as server:
        worker = Thread(target=server.serve_forever, daemon=True)
        worker.start()
        try:
            yield f"http://127.0.0.1:{server.server_port}/v1", seen
        finally:
            server.shutdown()
            worker.join(timeout=3)


def save(port, target, scope, name, content, summary="", identifier=None, status=200):
    note = {"name": name, "description": summary, "content": content}
    if identifier is not None:
        note["id"] = identifier
    return bridge(port, "memory:save", target, scope, note, status=status)


def page(port, **target):
    return bridge(port, "memory:state", target)


def memory_server(root, profile, package, env=None, *, fixture_exchange=False):
    if package:
        env = (env if env is not None else private_env(root / "package-runtime")) | {"ANTIMATTER_STATE_DIR": str(profile)}
        return packaged_server(package, root, env, use_fixture_exchange=fixture_exchange)
    return serve(profile, env)


def check_desktop_open(root, package=None):
    env = private_env(root / "gio-profile")
    applications = Path(env["XDG_DATA_HOME"]) / "applications"
    applications.mkdir()
    opened = root / "opened-paths"
    handler = root / "open-fixture"
    handler.write_text('#!/bin/sh\nprintf "%s\\n" "$@" >> "$MEMORY_FIXTURE_RECEIPT"\n', encoding="utf-8")
    handler.chmod(0o700)
    (applications / "antimatter-memory-fixture.desktop").write_text(
        '[Desktop Entry]\nType=Application\nName=Antimatter GIO fixture\n'
        f'Exec="{handler}" %f\nMimeType=inode/directory;text/markdown;text/plain;\n',
        encoding="utf-8",
    )
    (Path(env["XDG_CONFIG_HOME"]) / "mimeapps.list").write_text(
        "[Default Applications]\ninode/directory=antimatter-memory-fixture.desktop;\n"
        "text/markdown=antimatter-memory-fixture.desktop;\n"
        "text/plain=antimatter-memory-fixture.desktop;\n",
        encoding="utf-8",
    )
    exchange = root / "fixture-exchange"
    exchange.mkdir(mode=0o700)
    token = secrets.token_hex(24)
    authority = exchange / "window-authority"
    authority.write_text(token, encoding="utf-8")
    authority.chmod(0o600)
    env.update({
        "ANTIMATTER_FOLDER_EXCHANGE": str(exchange),
        "MEMORY_FIXTURE_RECEIPT": str(opened),
        "XDG_CONFIG_DIRS": str(root / "unused-config"),
        "XDG_DATA_DIRS": str(root / "unused-data"),
        "GIO_USE_VFS": "local",
        "GIO_USE_PORTALS": "0",
        "DBUS_SESSION_BUS_ADDRESS": f"unix:path={root / 'no-session-bus'}",
        "DISPLAY": "",
        "WAYLAND_DISPLAY": "",
    })
    if package:
        env["ANTIMATTER_TEXT_OPENER"] = str(package / "bin/nilwebview-open-text")
    profile = root / "desktop profile 🧪"
    workspace = root / "confirmed workspace"
    workspace.mkdir()
    target = {"threadId": "desktop"}
    with memory_server(root, profile, package, env, fixture_exchange=True) as port:
        bridge(port, "memory:open-folder", {}, "user", status=403)
        bridge(port, "memory:open-folder", {}, "user", "0" * 48, status=403)
        bridge(port, "memory:open-folder", {}, "user", token, status=403, headers={"Origin": "https://invalid.example"})
        bridge(port, "memory:open-folder", target, "project", token, status=422)
        bridge(port, "memory:open-folder", {"project": str(workspace)}, "project", token, status=422)
        bridge(port, "memory:open-folder", {}, "../workspace", token, status=422)
        assert not (profile / "memory").exists() and not opened.exists()
        create_threads(port, "desktop")
        ticket = bridge(port, "workspace:begin-pick", "desktop")
        assert ticket["mode"] == "native"
        reply = exchange / "folder-reply"
        reply.write_text(json.dumps({"id": ticket["id"], "path": str(workspace), "error": ""}), encoding="utf-8")
        reply.chmod(0o600)
        assert bridge(port, "workspace:poll-pick", ticket["id"]) == {"done": True, "path": str(workspace)}

        state = page(port, **target)
        user = Path(state["user"]["directory"])
        project = Path(state["project"]["directory"])
        for scope, directory in (("user", user), ("project", project)):
            assert not directory.exists()
            assert bridge(port, "memory:open-folder", target, scope, token) is None
            assert directory.is_relative_to(profile)
            assert stat.S_IMODE(directory.stat().st_mode) == 0o700
        deadline = time.monotonic() + 3
        while time.monotonic() < deadline:
            paths = opened.read_text(encoding="utf-8").splitlines() if opened.exists() else []
            if len(paths) == 2:
                break
            time.sleep(0.025)
        assert sorted(paths) == sorted([str(user), str(project)])
        assert not (workspace / "memory").exists()

        if package or env.get("ANTIMATTER_TEXT_OPENER"):
            agents = workspace / "AGENTS.md"
            agents.write_text("# Fixture 🧪", encoding="utf-8")
            claude = workspace / "CLAUDE.md"
            claude.write_text("# Fallback", encoding="utf-8")
            outsider = root / "AGENTS.md"
            outsider.write_text("# Outside", encoding="utf-8")
            assert page(port, **target)["project"]["instructions"][0]["path"] == str(agents)
            bridge(port, "memory:open-instructions", target, str(agents), status=403)
            bridge(port, "memory:open-instructions", target, str(agents), "0" * 48, status=403)
            bridge(port, "memory:open-instructions", {"threadId": "unknown"}, str(agents), token, status=422)
            bridge(port, "memory:open-instructions", target, str(outsider), token, status=422)
            bridge(port, "memory:open-instructions", target, str(claude), token, status=422)
            agents.chmod(0o700)
            bridge(port, "memory:open-instructions", target, str(agents), token, status=422)
            agents.chmod(0o600)
            assert bridge(port, "memory:open-instructions", target, str(agents), token) is None
            agents.unlink()
            agents.symlink_to(outsider)
            bridge(port, "memory:open-instructions", target, str(agents), token, status=422)
            assert bridge(port, "memory:open-instructions", target, str(claude), token) is None
            deadline = time.monotonic() + 3
            expected = [*paths, str(agents), str(claude)]
            while time.monotonic() < deadline:
                if opened.read_text(encoding="utf-8").splitlines() == expected:
                    break
                time.sleep(0.025)
            paths = expected
            assert opened.read_text(encoding="utf-8").splitlines() == paths

        handler.unlink()
        bridge(port, "memory:open-folder", target, "project", token, status=422)
        workspace.rename(root / "moved-workspace")
        workspace.mkdir()
        bridge(port, "memory:open-folder", {"project": str(workspace), **target}, "project", token, status=422)
        if package or env.get("ANTIMATTER_TEXT_OPENER"):
            (workspace / "AGENTS.md").write_text("# Replaced", encoding="utf-8")
            bridge(port, "memory:open-instructions", target, str(workspace / "AGENTS.md"), token, status=422)
        user.rmdir()
        user.symlink_to(workspace)
        bridge(port, "memory:open-folder", {}, "user", token, status=422)
        assert sorted(opened.read_text(encoding="utf-8").splitlines()) == sorted(paths)


def run(root, package=None):
    profile = root / "profile"
    outside = root / "Outside"
    outside.mkdir()
    (outside / "AGENTS.md").write_text("OUTSIDE_RULE_FORBIDDEN", encoding="utf-8")
    one = outside / "a-b"
    two = outside / "a"
    one.mkdir()
    two.mkdir()
    two = two / "b"
    two.mkdir()
    (one / "AGENTS.md").write_text("FIRST_CONFIRMED_RULE 🧪", encoding="utf-8")
    (one / "CLAUDE.md").write_text("CLAUDE_FALLBACK_NOT_SELECTED", encoding="utf-8")
    (two / "AGENTS.md").symlink_to(outside / "AGENTS.md")
    (two / "CLAUDE.md").write_text("SECOND_CONFIRMED_RULE", encoding="utf-8")
    target = {"threadId": "one"}
    with provider() as (url, seen):
        with memory_server(root, profile, package) as port:
            initial = page(port)
            assert initial["settings"] == {"enabled": True, "instructions": True}
            assert initial["location"] == str(profile)
            assert initial["project"]["root"] == "" and initial["project"]["editable"] is False
            save(port, target, "project", "Unconfirmed", "no", status=422)
            assert page(port)["projects"] == []
            bridge(port, "memory:state", {"project": str(outside)}, status=422)
            bridge(port, "memory:settings", {"enabled": "yes"}, status=422)
            bridge(port, "memory:settings", {"enabled": True}, status=403, headers={"Origin": "https://invalid.example"})
            bridge(port, "user:set", {"name": "Fixture Ada", "pronouns": "they/them"})
            assert page(port)["person"]["name"] == "Fixture Ada"

            create_threads(port, "one", "two")
            assert pick(port, str(one), "one") == str(one)
            assert pick(port, str(two), "two") == str(two)
            assert page(port, threadId="one")["project"]["root"] == str(one)
            assert page(port, threadId="one")["project"]["instructions"][0]["label"] == "AGENTS.md"
            assert page(port, threadId="two")["project"]["instructions"][0]["label"] == "CLAUDE.md"
            assert not (profile / "projects").exists()

            user = save(port, {}, "user", "Default owner", "Private body not sent to a provider.", "USER_SUMMARY")
            assert user["id"] == "default-owner" and user["scope"] == "user"
            duplicate = save(port, {}, "user", "Default owner", "Duplicate.", "DUPLICATE_SUMMARY")
            assert duplicate["id"] == "default-owner-2"
            generated = save(port, {}, "user", "Fallback summary", "First sentence. Other text.")
            assert generated["description"] == "First sentence."
            assert bridge(port, "memory:remove", {}, "user", generated["id"]) is True
            edited = save(port, {}, "user", "Updated owner", "Private body remains.", "USER_SUMMARY", user["id"])
            assert edited["id"] == user["id"] and edited["name"] == "Updated owner"
            assert bridge(port, "memory:remove", {}, "user", duplicate["id"]) is True
            assert bridge(port, "memory:remove", {}, "user", duplicate["id"]) is False
            save(port, {}, "user", "Out of scope", "body", identifier="../danger", status=422)
            save(port, {}, "user", "Stale", "body", identifier="missing", status=422)
            save(port, {}, "user", "Credential", "api_key='synthetic-secret-value'", status=422)
            save(port, {}, "user", "Credential", "sk-" + "X" * 24, status=422)
            save(port, {}, "user", "Too long", "🧪" * 8001, status=422)
            save(port, {}, "user", "No content", " ", status=422)
            note_file = profile / "memory" / "default-owner.md"
            assert stat.S_IMODE(note_file.stat().st_mode) == 0o600
            assert stat.S_IMODE(note_file.parent.stat().st_mode) == 0o700
            assert 'name: "Updated owner"' in note_file.read_text()
            copied = note_file.parent / "plain.md"
            copied.write_text("---\nname: Plain note\ndescription: Other summary\n---\n\nExternal text.\n", encoding="utf-8")
            (note_file.parent / "linked.md").symlink_to(outside / "AGENTS.md")
            assert {item["id"] for item in page(port)["user"]["notes"]} == {"default-owner", "plain"}

            first = save(port, target, "project", "First rule", "Raw project body.", "FIRST_PROJECT_SUMMARY")
            second = save(port, {"threadId": "two"}, "project", "Second rule", "Raw second body.", "SECOND_PROJECT_SUMMARY")
            first_page = page(port, threadId="one")
            second_page = page(port, threadId="two")
            assert first_page["project"]["notes"] == [first] and second_page["project"]["notes"] == [second]
            assert first_page["project"]["directory"] != second_page["project"]["directory"]
            assert len(second_page["projects"]) == 2
            assert page(port, threadId="one", project=str(two))["project"]["notes"] == [second]
            other_project = page(port, threadId="one", project=str(two))["project"]
            assert [item["path"] for item in other_project["instructions"]] == [str(two / "CLAUDE.md")]
            assert not (one / "memory").exists() and not (two / "memory").exists()

            model = add_source(port, url, MODEL)

            def send(thread, turn_name):
                payload = {**start_payload(model, turn_name, "Check memory"), "threadId": thread}
                turn = bridge(port, "chat:stream", payload)
                update = wait_for_update(port, turn, 0, lambda state: state["phase"] != "running")
                assert update["phase"] == "complete", update
                return "\n".join(item["content"] for item in seen[-1]["messages"] if item["role"] == "system")

            prompt = send("one", "default-memory")
            assert "USER_SUMMARY" in prompt and "FIRST_PROJECT_SUMMARY" in prompt and "FIRST_CONFIRMED_RULE" in prompt
            assert all(expelled not in prompt for expelled in ("SECOND_PROJECT_SUMMARY", "OUTSIDE_RULE_FORBIDDEN", "CLAUDE_FALLBACK_NOT_SELECTED", "Private body remains.", "Raw project body."))
            prompt = send("two", "another-project")
            assert "SECOND_PROJECT_SUMMARY" in prompt and "SECOND_CONFIRMED_RULE" in prompt
            assert "FIRST_PROJECT_SUMMARY" not in prompt and "OUTSIDE_RULE_FORBIDDEN" not in prompt
            prompt = send("missing", "unconfirmed")
            assert "USER_SUMMARY" in prompt and "PROJECT_SUMMARY" not in prompt and "CONFIRMED_RULE" not in prompt
            two.rename(outside / "moved")
            two.mkdir()
            (two / "AGENTS.md").write_text("UNAPPROVED_REPLACEMENT", encoding="utf-8")
            prompt = send("two", "replaced-folder")
            assert "USER_SUMMARY" in prompt and "SECOND_PROJECT_SUMMARY" not in prompt and "UNAPPROVED_REPLACEMENT" not in prompt
            assert page(port, threadId="two")["project"]["root"] == ""
            save(port, {"project": str(two)}, "project", "Changed", "Body", status=422)

            assert bridge(port, "memory:settings", {"instructions": False}) == {"enabled": True, "instructions": False}
            updated = send("one", "instructions-disabled")
            assert "FIRST_PROJECT_SUMMARY" in updated and "FIRST_CONFIRMED_RULE" not in updated
            assert bridge(port, "memory:remove", target, "project", first["id"]) is True
            assert "FIRST_PROJECT_SUMMARY" not in send("one", "removed-note")
            assert bridge(port, "memory:settings", {"enabled": False}) == {"enabled": False, "instructions": False}
            assert send("one", "disabled") == ""
            assert bridge(port, "memory:settings", {"instructions": True}) == {"enabled": False, "instructions": True}

    with memory_server(root, profile, package) as port:
        restored = page(port)
        assert restored["settings"] == {"enabled": False, "instructions": True}
        assert [item["root"] for item in restored["projects"]] == [str(two)]
        assert {item["id"] for item in restored["user"]["notes"]} == {"default-owner", "plain"}
        assert restored["person"]["name"] == "Fixture Ada"


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--package", type=Path, help="Test a relocated standalone ELF bundle.")
    options = parser.parse_args()
    package = options.package.resolve() if options.package else None
    with tempfile.TemporaryDirectory(prefix="antimatter-memory-") as directory:
        root = Path(directory)
        run(root, package)
        check_desktop_open(root, package)
    print("Memory notes, confirmed workspaces, sharing controls and native opening passed")
