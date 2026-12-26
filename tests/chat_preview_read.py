#!/usr/bin/env python3
"""Verify the Chat tool against a real isolated WebKit Preview."""

from argparse import ArgumentParser
from contextlib import contextmanager
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
import json
import os
from pathlib import Path
from tempfile import TemporaryDirectory
from threading import Thread

from chat_partial_recovery import prepare
from chat_preview_capture import RECTANGLE, window_exchange
from desktop_preview_page import preview_command, preview_page
from desktop_window_actions import until
from elf_package import bridge, launch, packaged_server, private_env, require_port_closed, unused_port
from local_chat import MODEL, add_source, wait_for_update
from memory_tools import call, names, provider, tool_results
from workspace_bridge import create_threads

TOOL = "preview_read"


@contextmanager
def preview_fixture():
    class Page(BaseHTTPRequestHandler):
        def log_message(self, *_args):
            pass

        def do_GET(self):
            suffix = self.path.removeprefix("/")
            if suffix not in {"alpha", "beta"}:
                self.send_error(404)
                return
            data = f"""<!doctype html><meta charset=utf-8><title>Preview {suffix}</title>
<p>Rendered {suffix} φ</p><p hidden>PRIVATE HIDDEN TEXT</p>
<script>
console.log("INFORMATIONAL MESSAGE");
console.warn("warning {suffix}");
console.error("error {suffix}");
</script>""".encode()
            self.send_response(200)
            self.send_header("Content-Type", "text/html; charset=utf-8")
            self.send_header("Content-Length", str(len(data)))
            self.end_headers()
            self.wfile.write(data)

    with ThreadingHTTPServer(("127.0.0.1", 0), Page) as server:
        worker = Thread(target=server.serve_forever, daemon=True)
        worker.start()
        try:
            yield f"http://127.0.0.1:{server.server_port}"
        finally:
            server.shutdown()
            worker.join(timeout=4)


def verify(package, root):
    plans = {
        "Read the closed pane": [[call("closed", TOOL)]],
        "Read the visible page": [[call("read", TOOL)]],
        "Read after navigation": [[call("next", TOOL)]],
        "Read with an invalid argument": [[call("invalid", TOOL, window="other")]],
        "Read from another conversation": [[call("other", TOOL)]],
        "Read from an unregistered page": [[call("unregistered", TOOL)]],
        "Read after hiding the Preview": [[call("hidden", TOOL)]],
    }
    runtime = private_env(root / "native") | {
        "ANTIMATTER_STATE_DIR": str(root / "profile"), "GTK_A11Y": "none",
        "NO_AT_BRIDGE": "1", "GSETTINGS_BACKEND": "memory", "GSK_RENDERER": "cairo",
    }
    for key in ("DISPLAY", "XAUTHORITY", "WAYLAND_DISPLAY", "GDK_BACKEND"):
        if key in os.environ:
            runtime[key] = os.environ[key]
    if "WAYLAND_DISPLAY" in runtime:
        runtime["XDG_RUNTIME_DIR"] = os.environ["XDG_RUNTIME_DIR"]
    with packaged_server(package, root, runtime) as setup:
        bridge(setup, "setup:complete")
        create_threads(setup, "primary", "secondary")
        saved = bridge(setup, "conversations:load")
        for thread in saved["threads"]:
            name = thread["id"]
            thread["messages"] = [
                {"id": f"seed-{name}", "role": "user", "content": f"Seed prompt for the {name} conversation."},
                {"id": f"answer-{name}", "role": "assistant", "content": f"Ready in {name}."},
            ]
        bridge(setup, "conversations:save", saved)
    port = unused_port()
    with preview_fixture() as address, provider(plans) as (url, seen), launch(
            ["dbus-run-session", "--", package / "antimatter"], root,
            runtime | {"ANTIMATTER_PORT": str(port)}) as (app, log):
        exchange, owner = until(lambda: window_exchange(Path(runtime["TMPDIR"])), "native window exchange")
        until(lambda: bridge(port, "desktop:window-state", owner).get("windowActions"), "mapped native window")
        source = add_source(port, url, MODEL)
        bridge(port, "preview:page:inspect", owner, status=400)

        def open_page(suffix):
            bridge(port, "preview:page:bounds", RECTANGLE, owner)
            preview_command(port, owner, "open", f"{address}/{suffix}")
            preview_page(port, owner, f"Preview {suffix}")
            until(lambda: registered(suffix), "current native Preview generation")

        def registered(suffix):
            try:
                observed = json.loads((exchange / "preview-capture-owner").read_text())
            except FileNotFoundError:
                return False
            return observed.get("url") == f"{address}/{suffix}"

        def send(prompt, call_id, *, thread="primary", registered_page=True):
            data = prepare(port, source, prompt, f"preview-read-{call_id}", thread)
            data["accessMode"] = "read"
            page = f"chat-preview-read-fixture-{call_id}"
            if registered_page:
                assert bridge(port, "chat:renderer-ready", owner, page)
            token = bridge(port, "chat:stream", data, owner, *([page] if registered_page else []))
            terminal = wait_for_update(port, token, 0, lambda row: row["phase"] != "running")
            assert terminal["phase"] == "complete", terminal
            until(lambda: not list(exchange.glob("preview-inspection-*.json")), "private observation transfer released")
            return next(record for row in terminal["events"] if row["kind"] == "tool"
                        if (record := json.loads(row["content"]))["callId"] == call_id)

        assert send("Read the closed pane", "closed")["status"] == "failed"
        for suffix, prompt, call_id in (("alpha", "Read the visible page", "read"), ("beta", "Read after navigation", "next")):
            open_page(suffix)
            activity = send(prompt, call_id)
            assert activity["status"] == "done" and activity["tier"] == "read" and "preview" not in activity, activity
            assert TOOL in names(seen[prompt][0])
            result, = tool_results(seen[prompt][-1])
            text = result["content"]
            assert f"{address}/{suffix} - Preview {suffix}" in text and f"Rendered {suffix} φ" in text, text
            assert f"[warning] warning {suffix}" in text and f"[error] error {suffix}" in text, text
            assert "2 recent warnings or errors out of 3 messages" in text, text
            assert not any(value in text for value in ("PRIVATE HIDDEN", "INFORMATIONAL MESSAGE")), text
            other = "beta" if suffix == "alpha" else "alpha"
            assert not any(f"{value} {other}" in text for value in ("Rendered", "warning", "error")), text

        assert send("Read with an invalid argument", "invalid")["status"] == "failed"
        assert send("Read from another conversation", "other", thread="secondary")["status"] == "denied"
        assert send("Read from an unregistered page", "unregistered", registered_page=False)["status"] == "denied"
        assert TOOL not in names(seen["Read from an unregistered page"][0])
        bridge(port, "preview:page:bounds", None, owner)
        assert send("Read after hiding the Preview", "hidden")["status"] == "failed"
        bridge(port, "desktop:window-action", "close", owner)
        result = app.wait(timeout=15)
        assert result == 0, (result, log.read().decode(errors="replace"))
    require_port_closed(port)


if __name__ == "__main__":
    parser = ArgumentParser(description=__doc__)
    parser.add_argument("--package", required=True, type=lambda value: Path(value).resolve(strict=True))
    with TemporaryDirectory(prefix="am-preview-read-") as directory:
        verify(parser.parse_args().package, Path(directory))
    print("Native Chat read the visible Preview and refused other conversations and hidden panes.")
