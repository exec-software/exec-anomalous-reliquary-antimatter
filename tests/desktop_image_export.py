#!/usr/bin/env python3
"""Save a multi-chunk PNG through the packaged GTK file chooser and verify its bytes."""

import argparse
from base64 import b64decode, b64encode
from hashlib import sha256
from http.client import HTTPConnection
import json
import os
from pathlib import Path
import random
import stat
import struct
import subprocess
import tempfile
import zlib

from desktop_about_window import windows_named, xprop
from desktop_file_picker import dialog_named, select_path
from desktop_window_actions import authority, until
from elf_package import DEFAULT_PACKAGE, launch, private_env, require_port_closed, unused_port
from image_workbench import canvas
from smoke import bridge, request


def png_fixture():
    width, height = 640, 500
    generator = random.Random(47)
    pixels = b"".join(b"\x00" + generator.randbytes(width * 3) for _ in range(height))

    def chunk(kind, data):
        return struct.pack(">I", len(data)) + kind + data + struct.pack(">I", zlib.crc32(kind + data))

    return b"\x89PNG\r\n\x1a\n" + chunk(b"IHDR", struct.pack(">IIBBBBB", width, height, 8, 2, 0, 0, 0)) \
        + chunk(b"IDAT", zlib.compress(pixels)) + chunk(b"IEND", b"")


def expect_picker_rejection(port, channel, token, receipt):
    headers = {"Origin": f"http://127.0.0.1:{port}", "Content-Type": "application/json"}
    body = json.dumps({"channel": channel, "args": [token, receipt]})

    def rejected():
        status, raw = request(port, "POST", "/api/bridge", headers, body)
        response = json.loads(raw)
        if status == 422:
            assert response["ok"] is False, response
            return True
        assert status == 200 and response["ok"] and response["result"]["done"] is False, (status, response)
        return False

    until(rejected, f"native picker rejection for {channel}")


def import_and_read(port, token, parent, root, source):
    entry = root / "Selected raster fixture.png"
    entry.write_bytes(source)
    first = canvas()
    id = first["id"]
    bridge(port, "image-editor:create", id, first)
    second = "second-image"
    bridge(port, "image-editor:create", second, first | {"id": second})
    bridge(port, "image-editor:raster-begin", "a" * 48, id, 0, status=403)
    receipt = bridge(port, "image-editor:raster-begin", token, id, 0)
    bridge(port, "image-editor:raster-poll", token, "a" * 48, status=422)
    select_path("Import image layer", entry, parent)

    def settled():
        result = bridge(port, "image-editor:raster-poll", token, receipt)
        return result if result["done"] else None

    active = until(settled, "native raster import", timeout=25)["view"]
    edited = active["document"]
    assert edited["revision"] == 1 and active["canUndo"]
    layer = edited["layers"][-1]
    asset = "asset-" + sha256(source).hexdigest() + ".png"
    assert layer["assetId"] == asset
    assert layer["sourceWidth"] == 640 and layer["sourceHeight"] == 500
    assert abs(layer["width"] - 307.2) < .001 and layer["height"] == 240
    bridge(port, "image-editor:raster-read", token, second, asset, status=422)

    connection = HTTPConnection("127.0.0.1", port, timeout=8)
    try:
        body = json.dumps({"channel": "image-editor:raster-read", "args": [token, id, asset]})
        connection.request("POST", "/api/bridge", body=body, headers={
            "Origin": f"http://127.0.0.1:{port}", "Content-Type": "application/json",
            "Accept": "image/png",
        })
        reading = connection.getresponse()
        assert reading.status == 200 and reading.getheader("Content-Type") == "image/png"
        assert reading.getheader("Cache-Control") == "no-store" and reading.read() == source
    finally:
        connection.close()

    race = bridge(port, "image-editor:raster-begin", token, id, 1)
    bridge(port, "image-editor:commit", id, 1, edited | {"revision": 2, "title": "Concurrent title edit"})
    select_path("Import image layer", entry, parent)
    until(lambda: not dialog_named("Import image layer"), "stale raster picker closed")
    expect_picker_rejection(port, "image-editor:raster-poll", token, race)
    assert len(bridge(port, "image-editor:read", id)["document"]["layers"]) == 2

    cancelled = bridge(port, "image-editor:raster-begin", token, id, 2)
    select_path("Import image layer", None, parent)
    def cancelled_result():
        result = bridge(port, "image-editor:raster-poll", token, cancelled)
        return result if result["done"] else None
    assert until(cancelled_result, "cancelled raster picker")["view"] is None

    reverted = bridge(port, "image-editor:undo", id, 2)
    assert reverted["document"]["revision"] == 3
    reverted = bridge(port, "image-editor:undo", id, 3)
    assert len(reverted["document"]["layers"]) == 1
    bridge(port, "image-editor:raster-read", token, id, asset, status=422)
    assert bridge(port, "image-editor:redo", id, 4)["document"]["layers"][-1]["assetId"] == asset



def project_roundtrip(port, token, parent, root, source):
    document_id = "image-fixture"
    read_view = bridge(port, "image-editor:read", document_id)
    version = read_view["document"]["revision"]

    def poll(receipt):
        result = bridge(port, "image-editor:project-poll", token, receipt)
        return result if result["done"] else None

    save = bridge(port, "image-editor:project-save", token, document_id, version)
    filename = root / "Editable fixture.antimage"
    select_path("Export editable image project", filename, parent)
    assert until(lambda: poll(save), "native editable project save", timeout=45)["saved"]
    assert filename.stat().st_size > 1024 * 1024 and stat.S_IMODE(filename.stat().st_mode) == 0o600
    portable = json.loads(filename.read_bytes())
    assert portable["format"] == "antimatter-image" and portable["version"] == 1
    assert portable["document"] == read_view["document"] and len(portable["assets"]) == 1
    asset, url = next(iter(portable["assets"].items()))
    assert url.startswith("data:image/png;base64,") and b64decode(url.split(",", 1)[1]) == source

    selection = bridge(port, "image-editor:project-open", token)
    select_path("Open Antimatter image project", filename, parent)
    reopened = until(lambda: poll(selection), "v55-compatible image project round trip", timeout=45)["view"]
    assert reopened["document"]["id"] != document_id
    assert reopened["document"]["revision"] == 0 and not reopened["canUndo"]
    assert reopened["document"]["layers"][-1]["assetId"] == asset

    portable["document"]["layers"][-1]["sourceWidth"] += 1
    damaged = root / "Mismatched project.antimage"
    damaged.write_text(json.dumps(portable))
    rejected = bridge(port, "image-editor:project-open", token)
    select_path("Open Antimatter image project", damaged, parent)
    until(lambda: not dialog_named("Open Antimatter image project"), "invalid project picker closed")
    expect_picker_rejection(port, "image-editor:project-poll", token, rejected)
    assert len(bridge(port, "image-editor:list")) == 3

def verify(bundle, root):
    env = private_env(root / "native")
    env.update({key: os.environ[key] for key in (
        "DISPLAY", "XAUTHORITY", "DBUS_SESSION_BUS_ADDRESS", "LD_LIBRARY_PATH", "XDG_DATA_DIRS",
    ) if key in os.environ})
    port = unused_port()
    env.update({"ANTIMATTER_PORT": str(port), "GDK_BACKEND": "x11", "GTK_USE_PORTAL": "0",
                "GIO_USE_VFS": "local", "GSETTINGS_BACKEND": "memory"})
    source = png_fixture()
    assert 512 * 1024 < len(source) < 1024 * 1024
    title = "Export PNG"

    with launch([bundle / "antimatter"], root, env) as (app, _log):
        token = until(lambda: authority(Path(env["TMPDIR"])), "native renderer authority")
        parent = until(lambda: windows_named("Antimatter"), "native main")[0]
        until(lambda: bridge(port, "desktop:window-state", token).get("windowActions"), "native window ready")

        def call(operation, *args, **kwargs):
            return bridge(port, "image-editor:export-png-" + operation, token, *args, **kwargs)

        def begin(data):
            receipt = call("begin", "Fixture canvas", len(data))
            serialized = b64encode(data).decode()
            written = 0
            call("chunk", receipt, 1, serialized[:16], status=422)
            call("choose", receipt, status=422)
            size = 262144
            for start in range(0, len(serialized), size):
                written = call("chunk", receipt, written, serialized[start:start + size])
            assert written == len(data)
            return receipt

        def settle(receipt):
            def check():
                result = call("poll", receipt)
                return result if result["done"] else None

            return until(check, "PNG save result", timeout=20)["saved"]

        bridge(port, "image-editor:export-png-begin", "a" * 48, "Denied", 1, status=403)
        bad = begin(b"not a png")
        call("choose", bad, status=422)
        assert not dialog_named(title)

        cancelled = begin(source)
        assert call("choose", cancelled)
        select_path(title, None, parent)
        assert settle(cancelled) is False

        receipt = begin(source)
        assert call("choose", receipt)
        destination = root / "Multi chunk canvas.png"
        select_path(title, destination, parent)
        assert settle(receipt) is True
        assert destination.read_bytes() == source and stat.S_IMODE(destination.stat().st_mode) == 0o600
        call("poll", receipt, status=422)

        last = begin(source)
        call("choose", last)
        rival = root / "Still existing.png"
        select_path(title, rival, parent)
        until(lambda: not dialog_named(title), "native PNG chooser closed")
        rival.write_bytes(b"another writer")
        inode = rival.stat().st_ino
        expect_picker_rejection(port, "image-editor:export-png-poll", token, last)
        assert rival.read_bytes() == b"another writer" and rival.stat().st_ino == inode

        import_and_read(port, token, parent, root, source)
        project_roundtrip(port, token, parent, root, source)
        assert bridge(port, "desktop:window-action", "close", token)["platform"] == "linux"
        assert app.wait(timeout=12) == 0
    require_port_closed(port)


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--package", type=Path, default=DEFAULT_PACKAGE)
    parser.add_argument("--window-manager", type=Path, required=True)
    args = parser.parse_args()
    if not (os.environ.get("DISPLAY") and os.environ.get("DBUS_SESSION_BUS_ADDRESS")):
        parser.error("Run with a private X11 display and D-Bus session.")
    with tempfile.TemporaryDirectory(prefix="antimatter-png-") as directory:
        root = Path(directory)
        manager = subprocess.Popen([args.window_manager], stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
        try:
            until(lambda: "window id" in xprop("-root", "_NET_SUPPORTING_WM_CHECK"), "X11 window manager")
            verify(args.package.resolve(), root)
        finally:
            manager.terminate()
            manager.wait(timeout=5)
    print("Native Image imported a scoped raster, exported byte-exact PNG, and round-tripped a v55-compatible editable project larger than 1 MiB.")
