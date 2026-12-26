#!/usr/bin/env python3
"""Capture real isolated WebKit preview pixels through desktop Chat."""

from argparse import ArgumentParser
from contextlib import ExitStack, contextmanager
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from tempfile import TemporaryDirectory
from threading import Thread
from time import monotonic, sleep
import base64
import json
import os
import signal

from PIL import Image

from chat_partial_recovery import prepare
from desktop_preview_page import preview_command, preview_page
from desktop_window_actions import until
from elf_package import bridge, launch, packaged_server, private_env, require_port_closed, unused_port
from image_preview import image, request
from local_chat import MODEL, add_source, wait_for_update
from memory_tools import call, names, provider, tool_results
from workspace_bridge import create_threads, pick

TOOL = "preview_capture"
PAGE = "preview-capture-fixture-page"
RECTANGLE = {"x": 160, "y": 165, "width": 560, "height": 395}
COLORS = {"a": ((214, 40, 67), (30, 215, 120)), "b": ((44, 64, 218), (220, 166, 34))}


@contextmanager
def preview_fixture():
    class Page(BaseHTTPRequestHandler):
        def log_message(self, *_):
            pass

        def do_GET(self):
            name = self.path.removeprefix("/")
            if name not in COLORS:
                self.send_error(404)
                return
            background, marker = COLORS[name]
            response = f"""<!doctype html><meta charset=utf-8><title>Capture fixture {name}</title>
<style>
body {{ margin:0; background:rgb{background}; }}
canvas {{ position:absolute; left:12px; top:14px; }}
#marker {{ position:absolute; left:400px; top:30px; width:110px; height:70px; background:rgb{marker}; }}
#below {{ position:absolute; top:2500px; height:10px; width:10px; background:orange; }}
</style><canvas width=352 height=256></canvas><div id=marker></div><div id=below></div>
<script>
const ctx = document.querySelector('canvas').getContext('2d');
const pixels = ctx.createImageData(352, 256);
let state = {93247813 if name == 'a' else 87134117};
for (let i=0; i<pixels.data.length; ++i) {{
  state ^= state << 13; state ^= state >>> 17; state ^= state << 5;
  pixels.data[i] = (i % 4 === 3) ? 255 : state & 255;
}}
ctx.putImageData(pixels, 0, 0);
</script>""".encode()
            self.send_response(200)
            self.send_header("Content-Type", "text/html")
            self.send_header("Content-Length", str(len(response)))
            self.send_header("Cache-Control", "no-store")
            self.end_headers()
            self.wfile.write(response)

    with ThreadingHTTPServer(("127.0.0.1", 0), Page) as server:
        worker = Thread(target=server.serve_forever, daemon=True)
        worker.start()
        try:
            yield f"http://127.0.0.1:{server.server_port}"
        finally:
            server.shutdown()
            worker.join(timeout=4)


def checked_pixels(path, name):
    with Image.open(path) as frame:
        assert frame.format == "PNG" and frame.size == (560, 395)
        pixels = frame.convert("RGB")
        background, marker = COLORS[name]
        assert pixels.getpixel((2, 2)) == background, pixels.getpixel((2, 2))
        assert pixels.getpixel((426, 48)) == marker, pixels.getpixel((426, 48))
        assert pixels.getpixel((550, 372)) == background
        assert pixels.getpixel((310, 220)) != background
    assert path.stat().st_size > 196608


def window_exchange(root):
    for candidate in root.rglob("window-authority"):
        try:
            token = candidate.read_text()
        except FileNotFoundError:
            continue
        if len(token) == 48:
            return candidate.parent, token


def observed_json(path):
    try:
        return json.loads(path.read_text())
    except (FileNotFoundError, json.JSONDecodeError):
        return {}


def capture_step(probe, label):
    deadline = monotonic() + 8
    while monotonic() < deadline:
        if value := probe():
            return value
        sleep(.008)
    raise AssertionError(label)


def owned_worker(app, package, name):
    """Find an exact packaged interpreter worker descended from this fixture."""
    expected = os.fsencode(package / "share/antimatter" / f"{name}.nil")
    interpreter = package / "bin/nilinterpreter"
    remaining = [app.pid]
    while remaining:
        pid = remaining.pop()
        root = Path(f"/proc/{pid}")
        try:
            if os.getpgid(pid) != app.pid:
                continue
            remaining.extend(map(int, (root / f"task/{pid}/children").read_text().split()))
            if (root / "exe").readlink() == interpreter and expected in (root / "cmdline").read_bytes().split(b"\0"):
                return pid, os.pidfd_open(pid)
        except (FileNotFoundError, ProcessLookupError):
            continue
    raise AssertionError(f"Could not identify the fixture {name} worker")


def pause_worker(pid, descriptor):
    signal.pidfd_send_signal(descriptor, signal.SIGSTOP)
    capture_step(lambda: "\nState:\tT" in Path(f"/proc/{pid}/status").read_text(), "owned worker stopped")


def setup_workspace(package, room, env, workspace):
    with packaged_server(package, room, env) as port:
        create_threads(port, "primary", "secondary")
        assert pick(port, str(workspace), "primary") == str(workspace)


def fixture(package, room):
    workspace = room / "workspace"
    workspace.mkdir(mode=0o700)
    outside = room / "outside.png"
    outside.write_bytes(image(12, 10))
    (workspace / "linked.png").symlink_to(outside)
    (workspace / "document.png").write_text("keep this unrelated file")
    profile = room / "profile"
    runtime = private_env(room / "native") | {"ANTIMATTER_STATE_DIR": str(profile)}
    for key in ("DISPLAY", "XAUTHORITY", "WAYLAND_DISPLAY", "GDK_BACKEND", "WEBKIT_DISABLE_SANDBOX_THIS_IS_DANGEROUS"):
        if key in os.environ:
            runtime[key] = os.environ[key]
    if "WAYLAND_DISPLAY" in runtime:
        runtime["XDG_RUNTIME_DIR"] = os.environ["XDG_RUNTIME_DIR"]
    runtime |= {"GTK_A11Y": "none", "NO_AT_BRIDGE": "1", "GSETTINGS_BACKEND": "memory", "GSK_RENDERER": "cairo"}
    setup_workspace(package, room, runtime, workspace)
    plans = {
        "Closed preview": [[call("closed", TOOL)]],
        "Show default capture": [[call("default", TOOL)]],
        "Refresh saved capture": [[call("replace", TOOL, path="preview.png")]],
        "Save nested capture": [[call("nested", TOOL, path="shots/page.png")]],
        "Refuse arbitrary paths": [[call("linked", TOOL, path="linked.png"), call("other", TOOL, path="document.png"),
                                    call("escape", TOOL, path="../outside.png"), call("unknown", TOOL, window="Other")]],
        "Competing capture destination": [[call("racing", TOOL, path="race.png")]],
        "Hide the pane now": [[call("hiding", TOOL, path="hidden.png")]],
        "Replace the admitted folder": [[call("displaced", TOOL, path="displaced.png")]],
        "Retire the desktop page": [[call("cancelled", TOOL, path="cancelled.png")]],
        "No registered desktop page": [[call("no-page", TOOL, path="unauthenticated.png")]],
    }

    with ExitStack() as stack:
        address = stack.enter_context(preview_fixture())
        url, seen = stack.enter_context(provider(plans))
        port = unused_port()
        app, log = stack.enter_context(launch(["dbus-run-session", "--", package / "antimatter"], room, runtime | {"ANTIMATTER_PORT": str(port)}))
        exchange, owner = until(lambda: window_exchange(Path(runtime["TMPDIR"])), "native window exchange")
        until(lambda: bridge(port, "desktop:window-state", owner).get("windowActions"), "mapped native Antimatter window")
        desktop_pid, desktop = owned_worker(app, package, "desktop")
        stack.callback(os.close, desktop)
        source = add_source(port, url, MODEL)
        bridge(port, "preview:page:capture", owner, status=400)

        def open_page(name):
            bridge(port, "preview:page:bounds", RECTANGLE, owner)
            preview_command(port, owner, "open", f"{address}/{name}")
            preview_page(port, owner, f"Capture fixture {name}")
            until(lambda: observed_json(exchange / "preview-capture-owner").get("url") == f"{address}/{name}",
                  "native capture generation")

        def start(prompt, slug, use_page=True):
            data = prepare(port, source, prompt, slug)
            data["accessMode"] = "read"
            page = PAGE + "-" + slug
            if use_page:
                assert bridge(port, "chat:renderer-ready", owner, page)
            return bridge(port, "chat:stream", data, owner, *([page] if use_page else [])), page

        def issued_after(old, prompt):
            def pending():
                command = observed_json(exchange / "preview-command")
                return command.get("action") == "capture" and command.get("receipt") != old and command.get("receipt")

            return capture_step(pending, f"exact native capture request for {prompt}")

        def send(prompt, slug, *, after_request=None, use_page=True):
            old = observed_json(exchange / "preview-command").get("receipt")
            if after_request:
                pause_worker(desktop_pid, desktop)
                try:
                    token, _ = start(prompt, slug, use_page)
                    issued_after(old, prompt)
                    after_request()
                finally:
                    signal.pidfd_send_signal(desktop, signal.SIGCONT)
            else:
                token, _ = start(prompt, slug, use_page)
            terminal = wait_for_update(port, token, 0, lambda row: row["phase"] != "running")
            assert terminal["phase"] == "complete", terminal
            until(lambda: not list(exchange.glob("preview-capture-*.png")), "private capture transfer released")
            return {event["callId"]: event for row in terminal["events"] if row["kind"] == "tool"
                    if (event := json.loads(row["content"]))["toolName"] == TOOL}

        closed = send("Closed preview", "closed")["closed"]
        assert closed["status"] == "failed" and "preview" not in closed
        assert not (workspace / "preview.png").exists()

        open_page("a")
        default = send("Show default capture", "default")["default"]
        assert default["status"] == "done" and default["tier"] == "read" and not default["awaitingApproval"], default
        assert default["preview"] == {"kind": "image", "target": "preview.png", "title": "Preview - preview.png", "workspace": str(workspace)}
        checked_pixels(workspace / "preview.png", "a")
        captured = (workspace / "preview.png").read_bytes()
        assert request(port, owner, "preview.png", str(workspace))[2] == captured
        assert TOOL in names(seen["Show default capture"][0])
        result = tool_results(seen["Show default capture"][-1])
        assert result[0]["content"] == "Photographed the Preview pane and saved it to preview.png."
        assert base64.b64encode(captured).decode() not in json.dumps(seen["Show default capture"][-1])

        open_page("b")
        saved = send("Refresh saved capture", "replace")["replace"]
        assert saved["status"] == "done"
        checked_pixels(workspace / "preview.png", "b")
        nested = send("Save nested capture", "nested")["nested"]
        assert nested["status"] == "done" and nested["preview"]["target"] == "shots/page.png"
        checked_pixels(workspace / "shots/page.png", "b")
        denied = send("Refuse arbitrary paths", "unsafe")
        for record in denied.values():
            assert record["status"] == "failed" and "preview" not in record, record
        assert set(denied) == {"linked", "other", "escape", "unknown"}
        assert outside.read_bytes() == image(12, 10)
        assert (workspace / "document.png").read_text() == "keep this unrelated file"

        target = workspace / "race.png"
        identical = image(11, 9)
        target.write_bytes(identical)
        old_inode = target.stat().st_ino

        def compete():
            replacement = workspace / "race-new.png"
            replacement.write_bytes(identical)
            replacement.replace(target)

        raced = send("Competing capture destination", "race", after_request=compete)["racing"]
        assert raced["status"] == "failed" and "preview" not in raced, raced
        assert target.stat().st_ino != old_inode and target.read_bytes() == identical
        assert observed_json(exchange / "preview-capture-proof")["phase"] == "permitted"
        hidden = send("Hide the pane now", "hidden",
                      after_request=lambda: bridge(port, "preview:page:bounds", None, owner))["hiding"]
        assert hidden["status"] == "failed" and "preview" not in hidden, hidden
        assert not (workspace / "hidden.png").exists()

        open_page("a")
        earlier = room / "previous-workspace"

        def displace():
            workspace.rename(earlier)
            workspace.mkdir(mode=0o700)

        displaced = send("Replace the admitted folder", "displaced", after_request=displace)["displaced"]
        assert displaced["status"] == "failed" and "preview" not in displaced, displaced
        assert not (workspace / "displaced.png").exists() and not (earlier / "displaced.png").exists()
        workspace.rmdir()
        earlier.rename(workspace)

        untrusted = send("No registered desktop page", "unwatched", use_page=False)
        assert TOOL not in names(seen["No registered desktop page"][0])
        assert all("preview" not in activity for activity in untrusted.values())
        assert not (workspace / "unauthenticated.png").exists()
        # Hold the server before it can confirm, then hold the desktop before
        # resuming Chat. Retirement now happens with a real staged PNG and
        # before the desktop can issue a publication permit.
        server_pid, server = owned_worker(app, package, "server")
        stack.callback(os.close, server)
        old = observed_json(exchange / "preview-command").get("receipt")
        try:
            pause_worker(desktop_pid, desktop)
            token, page = start("Retire the desktop page", "retire")
            receipt = issued_after(old, "page retirement")
            pause_worker(server_pid, server)
            signal.pidfd_send_signal(desktop, signal.SIGCONT)
            staged = exchange / f"preview-capture-{receipt}.png"
            capture_step(staged.is_file, "capture was staged while the server was suspended")
            capture_step(lambda: observed_json(exchange / "preview-capture-proof").get("phase") == "ready"
                         and observed_json(exchange / "preview-capture-proof").get("receipt") == receipt,
                         "native stage acknowledged")
            pause_worker(desktop_pid, desktop)
            signal.pidfd_send_signal(server, signal.SIGCONT)
            assert bridge(port, "chat:renderer-close", owner, page)
        finally:
            for descriptor in (desktop, server):
                signal.pidfd_send_signal(descriptor, signal.SIGCONT)
        terminal = wait_for_update(port, token, 0, lambda row: row["phase"] != "running")
        assert terminal["phase"] == "cancelled", terminal
        until(lambda: not staged.exists(), "retirement removed only its private PNG stage")
        assert not (workspace / "cancelled.png").exists()
        preview_command(port, owner, "close")
        bridge(port, "desktop:window-action", "close", owner)
        assert app.wait(timeout=15) == 0
    require_port_closed(port)


if __name__ == "__main__":
    parser = ArgumentParser(description=__doc__)
    parser.add_argument("--package", required=True, type=lambda path: Path(path).resolve(strict=True))
    args = parser.parse_args()
    with TemporaryDirectory(prefix="am-pvc-") as directory:
        fixture(args.package, Path(directory))
    print("Native Chat captured only the visible Preview and refused stale destinations, owners and workspaces.")
