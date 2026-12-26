#!/usr/bin/env python3
"""Read a PNG through a confirmed Antimatter workspace and a private desktop authority."""

import argparse
from contextlib import contextmanager
from hashlib import sha256
import http.client
import json
from pathlib import Path
import secrets
import struct
import tempfile
import zlib

from elf_package import packaged_server, private_env
from smoke import bridge, serve
from workspace_bridge import create_threads


def image(width, height):
    def chunk(tag, body):
        return struct.pack(">I", len(body)) + tag + body + struct.pack(">I", zlib.crc32(tag + body))

    dimensions = struct.pack(">IIBBBBB", width, height, 8, 2, 0, 0, 0)
    row = b"\0" + b"\x19\x71\x79" * width
    return b"\x89PNG\r\n\x1a\n" + chunk(b"IHDR", dimensions) + chunk(b"IDAT", zlib.compress(row * height)) + chunk(b"IEND", b"")


def choose(port, exchange, thread, workspace):
    result = bridge(port, "workspace:begin-pick", thread)
    assert result["mode"] == "native"
    reply = exchange / "folder-reply"
    reply.write_text(json.dumps({"id": result["id"], "path": str(workspace), "error": ""}), encoding="utf-8")
    reply.chmod(0o600)
    assert bridge(port, "workspace:poll-pick", result["id"]) == {"done": True, "path": str(workspace)}


@contextmanager
def fixture(root, package):
    env = private_env(root / "runtime")
    exchange = root / "private window control"
    exchange.mkdir(mode=0o700)
    token = secrets.token_hex(24)
    authority = exchange / "window-authority"
    authority.write_text(token, encoding="utf-8")
    authority.chmod(0o600)
    profile = root / "profile"
    env |= {"ANTIMATTER_FOLDER_EXCHANGE": str(exchange), "ANTIMATTER_STATE_DIR": str(profile)}
    service = packaged_server(package, root, env, use_fixture_exchange=True) if package else serve(profile, env)
    first = root / "confirmed workspace"
    other = root / "second workspace"
    unbound = root / "unbound folder"
    first.mkdir()
    other.mkdir()
    unbound.mkdir()
    png = image(2300, 1100)
    other_png = image(13, 7)
    (first / "screenshot.png").write_bytes(png)
    (other / "screenshot.png").write_bytes(other_png)
    (unbound / "screenshot.png").write_bytes(other_png)
    (first / "external.png").symlink_to(other / "screenshot.png")
    with service as port:
        bridge(port, "setup:complete")
        create_threads(port, "primary", "alternative", "unbound", "former owner")
        choose(port, exchange, "primary", first)
        choose(port, exchange, "alternative", other)
        yield port, token, exchange, first, other, unbound, png, other_png


def post(port, endpoint, body, headers):
    connection = http.client.HTTPConnection("127.0.0.1", port, timeout=10)
    try:
        connection.request("POST", endpoint, body, headers)
        response = connection.getresponse()
        return response.status, response.headers, response.read()
    finally:
        connection.close()


def request(port, token, target, workspace, origin=None):
    headers = {"Origin": origin or f"http://127.0.0.1:{port}", "Content-Type": "application/json",
               "Accept": "image/png, image/jpeg, application/json"}
    args = [{"path": target, "workspace": workspace}, token]
    return post(port, "/api/bridge", json.dumps({"channel": "preview:image", "args": args}), headers)


def check_attachment_preview(root, port, token):
    origin = f"http://127.0.0.1:{port}"
    source = image(1200, 13)
    status, _, body = post(port, "/api/chat-image", source, {
        "Origin": origin, "Content-Type": "application/octet-stream",
        "X-Antimatter-Window": token, "X-Antimatter-Operation": "save",
    })
    attachment = json.loads(body)["result"]
    asset = attachment["imageAssetId"]
    assert status == 200 and asset == sha256(source).hexdigest()

    def read(id, owner=token, request_origin=origin):
        return post(port, "/api/bridge", json.dumps({
            "channel": "chat-attachments:image-preview", "args": [id, owner],
        }), {"Origin": request_origin, "Content-Type": "application/json", "Accept": "image/png, application/json"})

    status, headers, body = read(asset)
    assert status == 200 and body == source
    assert headers["Content-Type"] == "image/png" and headers["Cache-Control"] == "no-store"
    assert read(asset, "f" * 48)[0] == 403
    assert read(asset, request_origin="https://invalid.example")[0] == 403
    assert read("../image.png")[0] == 422 and read("e" * 64)[0] == 422
    saved = root / "profile" / "chat-images" / f"{asset}.png"
    saved.chmod(0o644)
    assert read(asset)[0] == 422
    saved.chmod(0o600)
    saved.write_bytes(image(8, 8))
    assert read(asset)[0] == 422


def check(root, package):
    with fixture(root, package) as (port, token, exchange, first, other, unbound, png, other_png):
        state, headers, data = request(port, token, "screenshot.png", str(first))
        assert state == 200 and data == png
        assert headers["Content-Type"] == "image/png" and headers["Cache-Control"] == "no-store"
        assert request(port, token, str(first / "screenshot.png"), str(first))[2] == png
        for name, workspace in [
            ("external.png", str(first)), ("../second workspace/screenshot.png", str(first)),
            (str(other / "screenshot.png"), str(first)), ("screenshot.png", str(unbound)),
            ("screenshot.png", None), ("missing.jpg", str(first)),
            ("https://invalid.example/screenshot.png", str(first)), ("screenshot.png", "file:///home"),
        ]:
            assert request(port, token, name, workspace)[0] == 422
        assert request(port, "f" * 48, "screenshot.png", str(first))[0] == 403
        assert request(port, token, "screenshot.png", str(first), "https://invalid.example")[0] == 403
        (first / "mock.png").write_text("<html>disguised HTML</html>")
        assert request(port, token, "mock.png", str(first))[0] == 422
        oversized_header = png[:16] + struct.pack(">I", 20_000) + png[20:]
        (first / "too-big.png").write_bytes(oversized_header)
        assert request(port, token, "too-big.png", str(first))[0] == 422

        # Both directories contain the same relative path. Switching chats must not
        # hide a recorded image or return the current chat's file in its place.
        saved = bridge(port, "conversations:load")
        bridge(port, "conversations:save", saved | {"activeThreadId": "alternative"})
        assert request(port, token, "screenshot.png", str(first))[2] == png
        assert request(port, token, "screenshot.png", str(other))[2] == other_png

        # A renderer cannot create a thread grant even for a registered Code default.
        choose(port, exchange, "former owner", unbound)
        choose(port, exchange, "former owner", other)
        assert bridge(port, "env:open", str(unbound))["root"] == str(unbound)
        default = bridge(port, "mcp:workspaceState")
        assert default["path"] == str(unbound) and default["confirmed"]
        saved = bridge(port, "conversations:load")
        forged = next(thread for thread in saved["threads"] if thread["id"] == "unbound")
        forged.update(directory=str(unbound), workspaceBinding={
            "path": str(unbound), "identity": default["identity"], "confirmed": True,
        })
        bridge(port, "conversations:save", saved | {"activeThreadId": "unbound"})
        assert request(port, token, "screenshot.png", str(unbound))[0] == 422
        assert request(port, token, "screenshot.png", str(first))[2] == png

        choose(port, exchange, "primary", other)
        assert request(port, token, "screenshot.png", str(first))[0] == 422
        choose(port, exchange, "primary", first)
        assert request(port, token, "screenshot.png", str(first))[2] == png

        # Replacing a known root with a link or a new directory never transfers consent.
        first.rename(root / "original first workspace")
        first.symlink_to(other, target_is_directory=True)
        assert request(port, token, "screenshot.png", str(first))[0] == 422
        first.unlink()
        first.mkdir()
        (first / "screenshot.png").write_bytes(other_png)
        assert request(port, token, "screenshot.png", str(first))[0] == 422
        assert request(port, token, "screenshot.png", str(other))[2] == other_png
        check_attachment_preview(root, port, token)

    print("Workspace and attachment image previews returned exact bytes under trusted desktop authority and rejected forged roots, IDs, and changed files.")


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--package", type=Path, help="Test the relocated standalone ELF bundle")
    options = parser.parse_args()
    package = options.package.resolve() if options.package else None
    with tempfile.TemporaryDirectory(prefix="antimatter-image-preview-") as temporary:
        check(Path(temporary), package)
