#!/usr/bin/env python3
"""Exercise the Particle client and a real desktop with disposable profiles under Xvfb."""

from argparse import ArgumentParser
from contextlib import contextmanager
import json
import os
from pathlib import Path
import stat
import sys
from tempfile import TemporaryDirectory

from desktop_window_actions import authority, until
from elf_package import bridge, launch, private_env, request, require_port_closed, unused_port

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "particle/tests"))
from run_tests import fake_server, particle_surface, run_particle, settings_for


@contextmanager
def desktop(bundle, root, env, instance=None):
    port = unused_port()
    process_env = env | {"ANTIMATTER_PORT": str(port), "GDK_BACKEND": "x11"}
    if instance:
        process_env["ANTIMATTER_INSTANCE"] = instance
    with launch([bundle / "antimatter"], root, process_env) as (app, _):
        owner = until(lambda: authority(Path(env["TMPDIR"])), "desktop authority", 90)
        until(lambda: "close" in bridge(port, "desktop:window-state", owner).get("windowActions", []),
              "desktop window controls", 45)
        yield port, owner
        bridge(port, "desktop:window-action", "close", owner)
        assert app.wait(timeout=40) == 0
    require_port_closed(port)


def terminal(program, root, env, path, read):
    model, port = fake_server.serve()
    try:
        client = settings_for(root / "client", port, "fake-small")
        client = {key: client[key] for key in ("HOME", "ANTIMATTER_HOME")} | {
            "LANG": "C.UTF-8", "PATH": env["PATH"], "XDG_DATA_HOME": env["XDG_DATA_HOME"]}
        listed = run_particle(program, ["chats"], client)
        assert listed.returncode == 0 and "Desktop fixture" in listed.stdout, listed
        with particle_surface(program, ["resume", "desktop"], client) as surface:
            surface.expect("Hello from desktop")
            question = "Continue this chat from Particle."
            sending = surface.enter(question)
            surface.expect("A particle is small.", sending)
            until(lambda: read(path)["messages"][-1]["content"] == "A particle is small.",
                  "terminal turn in shared history", 20)
            # The host may commit before the terminal consumes the reply.
            # Wait for the composer, then leave via the explicit command.
            surface.expect("ask anything", sending)
            surface.expect(b"\x1b[?1049l", surface.enter("/quit"))
        assert not model.saw_authorization
        assert model.requests[-1]["messages"] == [
            {"role": "user", "content": "An initial question"},
            {"role": "assistant", "content": "Hello from desktop"},
            {"role": "user", "content": question},
        ]
    finally:
        model.shutdown()
        model.server_close()


def check(bundle, program, root):
    env = private_env(root)
    env.update({key: os.environ[key] for key in ("DISPLAY", "DBUS_SESSION_BUS_ADDRESS", "XAUTHORITY")})
    data = Path(env["XDG_DATA_HOME"])
    descriptor = data / "antimatter-next/particle-history.json"
    with desktop(bundle, root, env) as (port, owner):
        discovery = until(lambda: json.loads(descriptor.read_text()), "Particle discovery", 20)
        assert stat.S_IMODE(descriptor.stat().st_mode) == 0o600
        assert discovery["version"] == 1 and len(discovery["token"]) == 64
        listener = discovery["port"]
        assert 0 < listener <= 65535 and listener != port
        catalog = "/v1/chats"
        path = catalog + "/desktop"
        headers = {"Authorization": "Bearer " + discovery["token"], "Content-Type": "application/json"}

        def call(target, turn=None, status=200, fields=headers):
            payload = None if turn is None else json.dumps(turn, ensure_ascii=False).encode()
            code, body = request(listener, "GET" if turn is None else "POST", target,
                                 body=payload, headers=fields, timeout=45)
            assert code == status, (target, code, status, body[:160])
            assert discovery["token"].encode() not in body
            return json.loads(body)

        call(catalog, fields={}, status=401)
        call(catalog, fields=headers | {"Origin": f"http://127.0.0.1:{listener}"}, status=401)
        call(catalog, fields=headers | {"Host": "localhost"}, status=401)
        call("/api/bridge", {"channel": "setup:get", "args": []}, 404)
        call(catalog + "/missing", status=404)
        call(catalog, [], 400)
        call(catalog, {"user": "x", "assistant": "y"}, 415, headers | {"Content-Type": "text/plain"})
        assert request(port, "GET", catalog, headers=headers)[0] == 404

        bridge(port, "conversations:save", {
            "version": 1, "activeThreadId": "desktop", "pinned": [],
            "drafts": {"desktop": {"text": "private draft", "attachments": []}},
            "threads": [{"id": "desktop", "title": "Desktop fixture", "createdAt": 1, "messages": [
                {"id": "system", "role": "system", "content": "private instruction"},
                {"id": "question", "role": "user", "content": "An initial question",
                 "attachments": [{"id": "file", "name": "private filename", "size": 1, "content": "private bytes"}]},
                {"id": "answer", "role": "assistant", "content": "Hello from desktop",
                 "meta": {"tools": [{"callId": "sample", "serverName": "sample", "toolName": "sample",
                                     "status": "done", "args": "private arguments", "result": "private result"}]}},
            ]}],
        })
        initial = call(path)
        assert initial["messages"] == [{"role": "user", "content": "An initial question"},
                                       {"role": "assistant", "content": "Hello from desktop"}]
        assert "private" not in json.dumps([initial, call(catalog)])
        cursor = bridge(port, "remote:conversation-changes", owner, "", 0)["cursor"]
        assert cursor["epoch"]
        if program:
            terminal(program, root, env, path, call)
        latest = call(path)
        turn = {"user": "Please continue", "assistant": "", "model": "test", "revision": latest["revision"]}
        call(path + "/turn", turn, 400)
        call(path + "/turn", turn | {"interrupted": True, "revision": 999}, 409)
        saved = call(path + "/turn", turn | {"interrupted": True})
        assert saved["interrupted"] and saved["revision"] == latest["revision"] + 1
        assert call(path)["messages"] == latest["messages"] + [{"role": "user", "content": "Please continue"}]
        call(path + "/turn", turn | {"interrupted": True}, 409)
        created = call(catalog, {"user": "A  new\nchat", "assistant": "Hi", "model": "test"}, 201)
        assert created["revision"] == 1 and created["title"] == "A new chat"
        assert call(catalog)["activeThreadId"] == "desktop"
        updates = bridge(port, "remote:conversation-changes", owner, cursor["epoch"], cursor["sequence"])
        assert not updates["reset"]
        assert [event["threadId"] for event in updates["changes"]][-2:] == ["desktop", created["id"]]
        stored = bridge(port, "conversations:load")
        assert stored["drafts"]["desktop"]["text"] == "private draft"
        messages = next(row for row in stored["threads"] if row["id"] == "desktop")["messages"]
        assert messages[-1]["meta"]["interrupted"] and messages[-1]["meta"]["sourceName"] == "Particle"
        assert messages[2]["meta"]["tools"][0]["args"] == "private arguments"
        assert messages[1]["attachments"][0]["content"] == "private bytes"
    assert not descriptor.exists()
    require_port_closed(listener)
    with desktop(bundle, root, env, "a2e") as (named, _):
        assert not descriptor.exists()
        assert not (data / "antimatter-next-a2e/particle-history.json").exists()
        assert not bridge(named, "conversations:load")["threads"]
    with desktop(bundle, root, env):
        current = until(lambda: json.loads(descriptor.read_text()), "restarted Particle discovery", 20)
        assert current["token"] != discovery["token"]
        assert request(current["port"], "GET", catalog, headers=headers)[0] == 401
        listener = current["port"]
        headers["Authorization"] = "Bearer " + current["token"]
        assert call(path)["interrupted"]
        # A byte-identical descriptor in another profile must not transfer
        # the authority of the process that locked the original directory.
        saved = descriptor.parent.rename(data / "previous-profile")
        try:
            descriptor.parent.mkdir(mode=0o700)
            descriptor.write_bytes((saved / descriptor.name).read_bytes())
            descriptor.chmod(0o600)
            call(catalog, status=401)
            call(catalog, {"user": "Hello", "assistant": "No"}, 401)
            assert not (descriptor.parent / "conversations.json").exists()
        finally:
            descriptor.parent.rename(data / "unused-profile")
            saved.rename(descriptor.parent)
        replacement = descriptor.with_suffix(".replacement")
        replacement.write_text("replacement")
        replacement.chmod(0o600)
        replacement.replace(descriptor)
        call(catalog, status=401)
    assert descriptor.read_text() == "replacement"
    require_port_closed(listener)


if __name__ == "__main__":
    parser = ArgumentParser(description=__doc__)
    parser.add_argument("--package", type=Path, required=True)
    parser.add_argument("--particle", type=Path, help="also exercise a real Particle terminal against a local model fixture")
    args = parser.parse_args()
    if not __debug__:
        parser.error("Python assertions must be enabled")
    with TemporaryDirectory(prefix="particle-desktop-") as directory:
        check(args.package.resolve(strict=True), args.particle.resolve(strict=True) if args.particle else None, Path(directory))
    print("Particle history, privacy, revision checks, notifications, restart and profile isolation passed.")
