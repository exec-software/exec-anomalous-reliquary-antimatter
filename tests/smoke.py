"""Exercise the interpreted application over loopback with isolated durable state."""

import contextlib
import http.client
import json
import os
from pathlib import Path
import secrets
import socket
import stat
import subprocess
import tempfile
import time

ROOT = Path(__file__).resolve().parents[1]


def request(port, method, path, headers=None, body=None):
    connection = http.client.HTTPConnection("127.0.0.1", port, timeout=5)
    try:
        connection.request(method, path, headers=headers or {}, body=body)
        response = connection.getresponse()
        return response.status, response.read()
    finally:
        connection.close()


@contextlib.contextmanager
def serve(state_dir, extra_env=None, *, ready_timeout=8):
    with socket.socket() as reservation:
        reservation.bind(("127.0.0.1", 0))
        port = reservation.getsockname()[1]
    token = secrets.token_hex(16)
    env = os.environ | {"ANTIMATTER_KEYRING": "off"} | (extra_env or {}) | {
        "ANTIMATTER_PORT": str(port),
        "ANTIMATTER_READY_TOKEN": token,
        "ANTIMATTER_STATE_DIR": str(state_dir),
    }
    with tempfile.TemporaryFile() as output:
        with subprocess.Popen(
            [ROOT / "scripts/serve.sh"], cwd=ROOT, env=env, stdout=output, stderr=output
        ) as host:
            try:
                deadline = time.monotonic() + ready_timeout
                while time.monotonic() < deadline:
                    if host.poll() is not None:
                        break
                    try:
                        if request(port, "GET", "/healthz") == (200, token.encode()):
                            break
                    except OSError:
                        pass
                    time.sleep(0.05)
                else:
                    raise RuntimeError("NIL server readiness timed out")
                if host.poll() is not None:
                    output.seek(0)
                    raise RuntimeError(output.read().decode(errors="replace"))
                yield port
            finally:
                if host.poll() is None:
                    host.terminate()
                    host.wait(timeout=5)


def bridge(port, channel, *args, status=200, headers=None):
    fields = {"Origin": f"http://127.0.0.1:{port}", "Content-Type": "application/json"}
    fields.update(headers or {})
    body = json.dumps({"channel": channel, "args": args})
    actual, raw = request(port, "POST", "/api/bridge", fields, body)
    assert actual == status, (channel, actual, raw)
    payload = json.loads(raw)
    assert payload["ok"] is (status == 200), (channel, payload)
    return payload.get("result")


def main():
    renderer = Path(os.environ.get("ANTIMATTER_RENDERER_DIR", ROOT / "dist"))
    assets = sorted(path for path in (renderer / "assets").glob("*") if path.is_file())
    assert assets, "Run npm run build before testing the production renderer."
    with tempfile.TemporaryDirectory(prefix="antimatter-smoke-") as temp:
        state = Path(temp) / "profile"
        with serve(state) as port:
            status, html = request(port, "GET", "/")
            assert status == 200 and b"<title>Antimatter</title>" in html
            for asset in assets:
                relative = asset.relative_to(renderer).as_posix()
                assert request(port, "GET", "/" + relative) == (200, asset.read_bytes()), relative
            assert request(port, "HEAD", "/about.html") == (200, b"")
            assert request(port, "GET", "/", {"Host": "example.invalid"})[0] == 403
            bridge(port, "setup:get", status=403, headers={"Origin": "https://example.invalid"})
            bridge(port, "setup:get", status=415, headers={"Content-Type": "text/plain"})
            bridge(port, "unported:action", status=501)
            assert request(port, "GET", "/api/events")[0] == 501

            assert bridge(port, "setup:get")["showOnStartup"] is True
            assistant = {"name": "Antimátter 🧪", "personality": "Keep it clear."}
            assert bridge(port, "setup:assistant", assistant)["assistant"] == assistant
            assert bridge(port, "setup:complete")["showOnStartup"] is False
            assert bridge(port, "user:set", {"name": " Ada "})["name"] == "Ada"
            theme = bridge(port, "appearance:update", {"theme": "light", "secondaryAccent": "#AABBCC"})
            assert (theme["theme"], theme["secondaryAccent"]) == ("light", "#aabbcc")
            bridge(port, "appearance:update", {"secondaryAccent": "url(https://example.invalid)"}, status=422)

            initial_sidebar = bridge(port, "sidebar:load")
            sidebar = bridge(port, "sidebar:update", {
                "revision": initial_sidebar["revision"],
                "action": {"kind": "create-project", "parentId": "projects", "name": "Side project"},
            })
            created = next(project for project in sidebar["projects"] if project["name"] == "Side project")
            assert created["parentId"] == "projects"
            bridge(port, "sidebar:update", {
                "revision": initial_sidebar["revision"],
                "action": {"kind": "delete-project", "id": created["id"]},
            }, status=422)

            desktop = bridge(port, "desktop:update", {
                "macroPadEnabled": True,
                "replyMacros": [{"id": "short", "title": "Short", "text": "Please keep it short."}],
            })
            assert desktop["macroPadEnabled"] and desktop["replyMacros"][0]["id"] == "short"
            bridge(port, "desktop:update", {"unknownPreference": True}, status=422)

            assert bridge(port, "prompt-library:get") == {"revision": 0, "entries": []}
            prompt_library = bridge(port, "prompt-library:save", {
                "title": "",
                "body": "## Summarize this\n\nKeep the examples.",
                "variables": {"section": "Overview"},
            })
            prompt = prompt_library["entries"][0]
            assert prompt["title"] == "Summarize this" and prompt["variables"] == {"section": "Overview"}

            empty = bridge(port, "conversations:load")
            assert empty["threads"] == []
            thread = {
                "id": "test-thread",
                "title": "Saved conversation",
                "createdAt": 1,
                "updatedAt": 1,
                "messages": [],
            }
            snapshot = bridge(port, "conversations:save", {
                **empty,
                "threads": [thread],
                "activeThreadId": thread["id"],
                "drafts": {thread["id"]: {"text": "draft 🧪"}},
            })
            assert snapshot["activeThreadId"] == thread["id"]
            assert bridge(port, "conversations:info")["threads"] == 1

        for filename in ("setup.json", "user.json", "appearance.json"):
            assert stat.S_IMODE((state / filename).stat().st_mode) == 0o600

        with serve(state) as port:
            assert bridge(port, "setup:get")["assistant"] == assistant
            assert bridge(port, "setup:get")["showOnStartup"] is False
            assert bridge(port, "user:get")["name"] == "Ada"
            assert bridge(port, "appearance:get") == theme
            assert bridge(port, "conversations:load") == snapshot
            assert bridge(port, "sidebar:load") == sidebar
            assert bridge(port, "desktop:get") == desktop
            assert bridge(port, "prompt-library:get") == prompt_library
            assert bridge(port, "prompt-library:remove", prompt["id"])["entries"] == []
            assert bridge(port, "conversations:removeTranscript", thread["id"]) is None
            removed = bridge(port, "conversations:save", {**snapshot, "threads": []})
            assert (removed["threads"], removed["drafts"], removed["activeThreadId"]) == ([], {}, None)

    print("NIL loopback, setup, settings, Prompt Library, sidebar and conversation persistence passed.")


if __name__ == "__main__":
    main()
