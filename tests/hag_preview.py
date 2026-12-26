#!/usr/bin/env python3
"""Verify packaged HAG status, private choices, and synthetic prerequisite evidence."""

from argparse import ArgumentParser
from contextlib import contextmanager
from hashlib import sha256
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from tempfile import TemporaryDirectory
from threading import Thread
import json
import os
import subprocess

from elf_package import HOST, bridge, check_members, packaged_server, private_env, request, unused_port
from local_chat import MODEL as ORDINARY_MODEL, add_source, start_payload, wait_for_update
from memory_tools import provider
from runtime_profile_capture import OWNER

ROOT = Path(__file__).resolve().parents[1]
SOURCE = "bundled-hag-experimental"
NO_PACKAGE = "This standalone package does not include the qualified HAG runtime."
INVALID_ARTIFACT = "The packaged HAG runtime or model descriptor could not be verified."
NO_MANAGER = "The packaged HAG runtime needs systemd user cgroup support."
NO_DEVICE = "HAG requires one supported AMD GC 11.5.1 device (PCI 1002:1586)."
NO_NODE = "The supported AMD render device is unavailable or this user cannot access it."
DESKTOP_ONLY = "Experimental HAG is available only in a supported desktop Chat preview."
DISABLED = "Enable the experimental HAG backend in Settings first."
TEXT_ONLY = "Experimental HAG supports bounded text-only chat"
HISTORY = "This conversation contains files, tool history, or custom instructions."
BUDGET = "This conversation exceeds the experimental HAG text-preview budget."
MODEL = "qwen3-0.6b-hag-16k"
SYSTEM = "You are a text-only experimental assistant. Answer briefly. No tools or project access are available. /no_think"


def scratch_environment(root):
    env = private_env(root)
    env["ANTIMATTER_BEHOLDD_PORT"] = str(unused_port())
    env["ANTIMATTER_LLAMA_VULKAN_PORT"] = str(unused_port())
    env["HF_HUB_CACHE"] = str(root / "disposable-cache")
    # Keep the missing-payload cases independent of which runtime bytes ship.
    env["ANTIMATTER_BUNDLE_DIR"] = str(root / "no-runtime-package")
    return env


def action_error(app, verb, arguments, status, message):
    received, body = request(app, "POST", "/api/bridge", headers={
        "Origin": f"http://{HOST}:{app}", "Content-Type": "application/json",
    }, body=json.dumps({"channel": f"hag:{verb}", "args": arguments}))
    assert received == status and json.loads(body) == {"ok": False, "error": message}, (received, body)


def rejected(app, channel, args, expected, message):
    code, raw = request(app, "POST", "/api/bridge", headers={
        "Origin": f"http://{HOST}:{app}", "Content-Type": "application/json",
    }, body=json.dumps({"channel": channel, "args": args}))
    error = json.loads(raw)
    assert code == expected and not error["ok"] and message in error["error"], (channel, code, message, error, args[0])


@contextmanager
def inactive_provider():
    received = []

    class Capture(BaseHTTPRequestHandler):
        def do_GET(self):
            received.append(("GET", self.path))
            self.send_error(500)

        def do_POST(self):
            received.append(("POST", self.path))
            self.send_error(500)

        def log_message(self, *_):
            pass

    with ThreadingHTTPServer((HOST, 0), Capture) as server:
        worker = Thread(target=server.serve_forever, daemon=True)
        worker.start()
        try:
            yield f"http://{HOST}:{server.server_port}/v1", received
        finally:
            server.shutdown()
            worker.join(timeout=3)


def verify_no_launch(package, scratch):
    profile, exchange = (scratch / name for name in ("profile", "exchange"))
    profile.mkdir(mode=0o700)
    exchange.mkdir(mode=0o700)
    authority = exchange / "window-authority"
    authority.write_text(OWNER)
    authority.chmod(0o600)
    env = scratch_environment(scratch) | {
        "ANTIMATTER_STATE_DIR": str(profile), "ANTIMATTER_FOLDER_EXCHANGE": str(exchange),
    }
    thread, page = "hag-saved-thread", "hag-fixture-page"
    saved_source = profile / "local-providers.json"
    conversation = profile / "conversations.json"

    with inactive_provider() as (fixture_url, requests), provider({"Ordinary fixture": []}) as (ordinary_url, ordinary):
        source = {"id": SOURCE, "name": "Saved HAG collision", "baseUrl": fixture_url, "kind": "openai-compatible",
                  "protocol": "openai-chat", "models": [{"id": MODEL, "name": "Synthetic collision"}], "createdAt": 1}
        saved_source.write_text(json.dumps({"version": 1, "sources": [source], "choice": None}))
        saved_source.chmod(0o600)
        with packaged_server(package, scratch, env, use_fixture_exchange=True) as app:
            assert bridge(app, "chat:renderer-ready", OWNER, page)
            assert not bridge(app, "hag:state")["available"]
            assert all(item["id"] != SOURCE for item in bridge(app, "providers:list"))
            rejected(app, "providers:add", [source], 422, "reserved for experimental HAG")
            rejected(app, "model:set", [SOURCE, MODEL], 422, "Choose the enabled experimental HAG model.")
            for action in ("readiness", "test"):
                assert bridge(app, f"providers:{action}", SOURCE) == {"state": "unreachable", "detail": DISABLED}
            rejected(app, "providers:refresh", [SOURCE], 422, DESKTOP_ONLY)
            bridge(app, "agents:save", OWNER, {"id": "hag-pinned-agent", "name": "HAG fixture Agent",
                                               "prompt": "Return a short fixture report.", "access": "read",
                                               "tools": [], "provider": SOURCE, "model": MODEL})
            rejected(app, "agents:dispatch", [OWNER, {"agentId": "hag-pinned-agent", "prompt": "Synthetic task"}, None],
                     422, DESKTOP_ONLY)

            revision = 0

            def save(messages):
                nonlocal revision
                stored = bridge(app, "conversations:save", {"version": 1, "activeThreadId": thread, "threads": [{
                    "id": thread, "title": "HAG admission fixture", "createdAt": 1, "revision": revision, "messages": messages,
                }], "drafts": {thread: {"text": "The draft must survive a refusal."}}})
                revision = stored["threads"][0]["revision"]

            system = {"role": "system", "content": SYSTEM, "id": "system"}
            user = {"role": "user", "content": "Synthetic question", "id": "user"}
            preview = {"requestId": "hag-attempt", "threadId": thread, "providerId": SOURCE, "model": MODEL,
                       "messages": [system, user], "useTools": False, "maxTokens": 64, "temperature": 0}

            def refuse(edits, message):
                before = conversation.read_bytes()
                rejected(app, "chat:stream", [preview | edits, OWNER, page], 422, message)
                assert conversation.read_bytes() == before
                assert not requests

            save([user])
            refuse({}, DISABLED)
            native_payload = {key: value for key, value in preview.items() if key not in {"maxTokens", "temperature"}}
            native_payload["messages"] = [user]
            rejected(app, "chat:stream", [native_payload, OWNER, page], 422, DISABLED)
            rejected(app, "chat:stream", [preview], 403, "current Antimatter desktop conversation")
            rejected(app, "chat:stream", [preview, OWNER, "retired-page"], 403, "current Antimatter desktop conversation")
            refuse({"threadId": "elsewhere"}, "Select the current saved conversation")
            for edits in ({"useTools": True}, {"tools": [{"type": "function"}]}, {"maxTokens": 65},
                          {"maxTokens": 0}, {"temperature": 1}, {"model": "different"},
                          {"messages": [system | {"content": "User-supplied system"}, user]},
                          {"messages": [system, user | {"attachments": [{"kind": "file"}]}]},
                          {"messages": [system, user | {"content": [{"type": "text", "text": "mixed"}]}]}):
                refuse(edits, TEXT_ONLY)
            boundary = 1024 - 64 - 2 * 32 - (preview["maxTokens"] - 1) - len(SYSTEM.encode())
            refuse({"messages": [system, user | {"content": "a" * boundary}]}, DISABLED)
            refuse({"messages": [system, user | {"content": "a" * (boundary + 1)}]}, BUDGET)
            refuse({"messages": [system, user | {"content": "a" * (boundary - 2) + "λ"}]}, DISABLED)
            refuse({"messages": [system, user | {"content": "a" * (boundary - 1) + "λ"}]}, BUDGET)
            for row in (user | {"attachments": [{"kind": "image"}]},
                        user | {"toolCalls": [{"id": "fake"}]},
                        user | {"meta": {"tools": [{"toolName": "run_command"}]}},
                        user | {"role": "tool"}, user | {"role": "system"}):
                save([row])
                saved = json.loads(conversation.read_bytes())["threads"][0]["messages"]
                assert saved == [row], (row, saved)
                try:
                    refuse({}, HISTORY)
                except AssertionError as error:
                    raise AssertionError((row, str(error))) from error
            assert not (profile / "hag").exists()
            assert not requests

            ordinary_source = add_source(app, ordinary_url, ORDINARY_MODEL)
            normal = start_payload(ordinary_source, "normal-after-hag", "Ordinary fixture") | {"useTools": False}
            receipt = bridge(app, "chat:stream", normal)
            wait_for_update(app, receipt, 0, lambda state: state["phase"] == "complete")
            assert len(ordinary["Ordinary fixture"]) == 1 and not requests
            assert bridge(app, "providers:delete", SOURCE) is True


def verify_choices(package, scratch):
    env = scratch_environment(scratch)
    profile, exchange = (scratch / name for name in ("profile", "exchange"))
    profile.mkdir(mode=0o700)
    exchange.mkdir(mode=0o700)
    authority = exchange / "window-authority"
    authority.write_text(OWNER)
    authority.chmod(0o600)
    env |= {"ANTIMATTER_STATE_DIR": str(profile), "ANTIMATTER_FOLDER_EXCHANGE": str(exchange)}
    settings = profile / "hag/settings.json"
    ordinary = {
        "available": False, "enabled": False, "showWelcome": False, "unavailableReason": NO_PACKAGE,
        "status": "disabled", "error": None, "sourceId": SOURCE,
        "model": {"id": "qwen3-0.6b-hag-16k", "name": "Qwen3 0.6B · HAG experimental", "maxEvaluatedTokens": 16384},
        "modelDownloadBytes": None, "downloadProgress": None,
    }

    with packaged_server(package, scratch, env, use_fixture_exchange=True) as app:
        assert bridge(app, "hag:state") == ordinary
        bridge(app, "hag:state", str(scratch), status=400)
        for verb in ("enable", "disable", "dismissWelcome"):
            action_error(app, verb, ["old-window"], 403, "HAG preferences require the trusted Antimatter window.")
        action_error(app, "enable", [OWNER], 422, NO_PACKAGE)
        assert bridge(app, "hag:disable", OWNER) == ordinary and not settings.exists()
        assert all(item["id"] != SOURCE for item in bridge(app, "providers:list"))
        assert bridge(app, "hag:dismissWelcome", OWNER) == ordinary
        assert settings.stat().st_mode & 0o777 == 0o600 and settings.parent.stat().st_mode & 0o777 == 0o700
        expected = {"version": 1, "enabled": False, "welcomeSeen": True, "modelPath": None}
        assert json.loads(settings.read_bytes()) == expected
        inode = settings.stat().st_ino
        bridge(app, "hag:dismissWelcome", OWNER)
        assert settings.stat().st_ino == inode

    # Preserve a v55-shaped choice without touching its private model path.
    saved = expected | {"enabled": True, "modelPath": str(scratch / "never-read.gguf"), "extraFixtureField": [1]}
    settings.write_text(json.dumps(saved))
    with packaged_server(package, scratch, env, use_fixture_exchange=True) as app:
        snapshot = bridge(app, "hag:state")
        assert snapshot == ordinary | {"enabled": True, "status": "error"}
        assert bridge(app, "providers:readiness", SOURCE) == {"state": "unreachable", "detail": NO_PACKAGE}
        rejected(app, "model:set", [SOURCE, MODEL], 422, NO_PACKAGE)
        assert bridge(app, "hag:disable", OWNER) == ordinary
        assert json.loads(settings.read_bytes()) == saved | {"enabled": False}
        assert not (profile / "hag/models").exists()
        assert not (scratch / "never-read.gguf").exists()
        assert all(item["id"] != SOURCE for item in bridge(app, "providers:list"))
        authority.write_text("d" * 48)
        action_error(app, "dismissWelcome", [OWNER], 403, "HAG preferences require the trusted Antimatter window.")

    outside = scratch / "other-private-preferences.json"
    outside.write_text(json.dumps(saved))
    outside.chmod(0o600)
    settings.unlink()
    settings.symlink_to(outside)
    with packaged_server(package, scratch, env, use_fixture_exchange=True) as app:
        assert bridge(app, "hag:state") == ordinary | {"error": "HAG preferences could not be read safely."}
        action_error(app, "disable", ["d" * 48], 422, "HAG preferences could not be read safely.")
        assert json.loads(outside.read_bytes()) == saved


def check_prerequisites(args, scratch):
    runner = args.package / "bin/nilinterpreter"
    env = scratch_environment(scratch)
    programs = []
    for binary in (False, True):
        program = scratch / f"prerequisites-{binary}.nil"
        flags = ["--emit-binary-nil"] if binary else []
        subprocess.run([args.compiler, "--quiet", "--no-bundle", *flags, "-I", args.stdlib, "-I", args.web / "src", "-I",
                        ROOT / "backend", "-o", program, ROOT / "tests/hag_prerequisites.matrix"], check=True, timeout=90)
        programs.append(program)

    payload, drm, nodes = (scratch / name for name in ("payload", "synthetic-drm", "synthetic-devices"))
    engine, descriptor = payload / "bin/beholdd", payload / "model.json"
    manager = scratch / "synthetic-systemctl"
    controllers = scratch / "controllers"
    executable_contents = f"#!/bin/sh\ntouch '{scratch / 'forbidden-exec'}'\n".encode()
    descriptor_contents = b'{"mock": "not a HAG checkpoint descriptor"}'
    env |= {
        "SYNTHETIC_PAYLOAD": str(payload), "SYNTHETIC_SYSFS": str(drm), "SYNTHETIC_DEVICES": str(nodes),
        "SYNTHETIC_MANAGER": str(manager), "SYNTHETIC_CONTROLLERS": str(controllers),
        "SYNTHETIC_ENGINE_BYTES": str(len(executable_contents)), "SYNTHETIC_ENGINE_SHA": sha256(executable_contents).hexdigest(),
        "SYNTHETIC_DESCRIPTOR_BYTES": str(len(descriptor_contents)), "SYNTHETIC_DESCRIPTOR_SHA": sha256(descriptor_contents).hexdigest(),
    }

    def reason(expected, program=programs[-1]):
        checked = subprocess.run([runner, "--no-ai", "--memory-mode=safe", program], env=env,
                                 capture_output=True, text=True, timeout=10, check=True)
        assert checked.stdout.strip() == expected, checked.stdout
        assert not (scratch / "forbidden-exec").exists()

    for program in programs:
        reason(NO_PACKAGE, program)
    engine.parent.mkdir(parents=True)
    engine.write_bytes(executable_contents)
    engine.chmod(0o700)
    descriptor.write_bytes(descriptor_contents)
    descriptor.write_bytes(b"X" + descriptor_contents[1:])
    reason(INVALID_ARTIFACT)
    descriptor.write_bytes(descriptor_contents)
    engine.chmod(0o600)
    reason(INVALID_ARTIFACT)
    engine.chmod(0o700)
    other_payload = scratch / "other-payload"
    engine.rename(other_payload)
    engine.symlink_to(other_payload)
    reason(INVALID_ARTIFACT)
    engine.unlink()
    other_payload.rename(engine)
    reason(NO_MANAGER)
    manager.write_bytes(executable_contents)
    manager.chmod(0o700)
    for controllers_text in ("cpu cpuset pids\n", "memory pids\n", "cpu memory cgroup_pids\n",
                             "cpu memory pids pids\n", "cpu memory\npids\n", "CPU memory pids\n",
                             "cpu memory pids /not-a-controller\n", "z" * 1025):
        controllers.write_text(controllers_text)
        for program in programs:
            reason(NO_MANAGER, program)
    controllers.write_text("pids cpu memory cpuset\n")
    nodes.mkdir()
    card = drm / "renderD128/device"
    card.mkdir(parents=True)
    (card / "vendor").write_text("0x1002\n")
    (card / "device").write_text("0x744c\n")
    reason(NO_DEVICE)
    (card / "device").write_text("0x1586\n")
    reason(NO_NODE)
    (card.parent / "dev").write_text("226:128\n")
    node = nodes / "renderD128"
    os.mkfifo(node, 0o600)
    for program in programs:
        reason(NO_NODE, program)
    node.unlink()
    node.symlink_to("/dev/null")
    reason(NO_NODE)
    node.unlink()
    node.write_bytes(b"synthetic ordinary file")
    reason(NO_NODE)
    second = drm / "renderD129/device"
    second.mkdir(parents=True)
    (second / "vendor").write_text("0x1002\n")
    (second / "device").write_text("0x1586\n")
    reason(NO_DEVICE)


if __name__ == "__main__":
    parser = ArgumentParser(description=__doc__)
    for key in ("package", "compiler", "stdlib", "web"):
        parser.add_argument(f"--{key}", required=True, type=lambda path: Path(path).resolve(strict=True))
    options = parser.parse_args()
    check_members(options.package)
    with TemporaryDirectory(prefix="am-hag-choices-") as directory:
        verify_choices(options.package, Path(directory))
    with TemporaryDirectory(prefix="am-hag-admission-") as directory:
        verify_no_launch(options.package, Path(directory))
    with TemporaryDirectory(prefix="am-hag-prerequisites-") as directory:
        check_prerequisites(options, Path(directory))
    print("Verified packaged HAG availability, private choices, text-only Chat admission, and source isolation without launch.")
