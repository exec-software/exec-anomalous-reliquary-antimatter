#!/usr/bin/env python3
"""Exercise the packaged 3D Studio bridge with synthetic mesh and texture data."""

import argparse
from base64 import b64decode, b64encode
from hashlib import sha256
from pathlib import Path
import tempfile

from elf_package import DEFAULT_PACKAGE, bridge, packaged_server, private_env

OWNER = "c7e23b" * 8
MODEL = "model-bridge-fixture"
CHANNEL = "model-studio:action"
CHUNK = 196608


def model():
    return {
        "version": 1, "id": MODEL, "title": "Synthetic model", "revision": 0, "unit": "meter", "upAxis": "y",
        "meshes": [], "textures": [], "notes": [],
        "materials": [{"id": "mat", "name": "Default", "shaderId": "shader", "baseColor": "#cccccc",
                       "metallic": 0, "roughness": 0.65, "emissive": "#000000", "emissiveIntensity": 0,
                       "opacity": 1, "normalScale": 1, "aoIntensity": 1, "maps": {}}],
        "shaders": [{"id": "shader", "name": "PBR", "kind": "standard", "doubleSided": False,
                     "transparent": False, "wireframe": False, "uniforms": {}, "vertexSource": None,
                     "fragmentSource": None, "note": ""}],
        "view": {"frameMode": "shaded", "background": "#1a1a1f", "grid": True, "axes": False,
                 "environment": "studio", "exposure": 1, "autoRotate": False},
    }


def mesh(asset):
    zero = {"x": 0, "y": 0, "z": 0}
    return {"id": "triangle", "name": "Triangle", "format": "obj", "materialId": "mat", "assetId": asset,
            "visible": True, "locked": False, "source": None, "position": zero, "rotation": zero,
            "scale": {"x": 1, "y": 1, "z": 1}, "stats": {
                "vertices": 3, "triangles": 1, "submeshes": 1, "uvSets": 0, "hasNormals": False,
                "hasTangents": False, "hasSkin": False, "bounds": {"min": zero, "max": {"x": 1, "y": 1, "z": 0}}}}


def studio(port, action, *, owner=OWNER, status=200, **fields):
    return bridge(port, CHANNEL, owner, {"id": MODEL, "action": action, **fields}, status=status, timeout=25)


def upload(port, source, suffix, revision):
    ticket = studio(port, "begin", operation="asset", suffix=suffix, revision=revision, bytes=len(source))
    receipt = ticket["receipt"]
    assert ticket["bytes"] == len(source)
    studio(port, "finish", receipt=receipt, status=422)
    for start in range(0, len(source), CHUNK):
        part = source[start:start + CHUNK]
        data = b64encode(part).decode("ascii")
        if start == 0:
            studio(port, "chunk", receipt=receipt, offset=1, data=data, status=422)
            studio(port, "chunk", receipt="a" * 48, offset=0, data=data, status=422)
        assert studio(port, "chunk", receipt=receipt, offset=start, data=data) == start + len(part)
    asset = studio(port, "finish", receipt=receipt)
    assert asset == f"asset-{sha256(source).hexdigest()}.{suffix}"
    studio(port, "finish", receipt=receipt, status=422)
    studio(port, "begin", operation="download", assetId=asset, status=422)
    return asset


def download(port, asset):
    ticket = studio(port, "begin", operation="download", assetId=asset)
    content = bytearray()
    while len(content) < ticket["bytes"]:
        part = studio(port, "chunk", receipt=ticket["receipt"], offset=len(content))
        assert part
        content.extend(b64decode(part, validate=True))
    assert len(content) == ticket["bytes"]
    studio(port, "chunk", receipt=ticket["receipt"], offset=0, status=422)
    return content


def verify(bundle, root):
    exchange = root / "exchange"
    exchange.mkdir(mode=0o700)
    authority = exchange / "window-authority"
    authority.write_text(OWNER)
    authority.chmod(0o600)
    profile = root / "profile"
    env = private_env(root / "native") | {
        "ANTIMATTER_STATE_DIR": str(profile),
        "ANTIMATTER_FOLDER_EXCHANGE": str(exchange),
    }
    obj = b"# synthetic OBJ\n" * 42000 + b"v 0 0 0\nv 1 0 0\nv 0 1 0\nf 1 2 3\n"
    png = b64decode("iVBORw0KGgoAAAANSUhEUgAAAAEAAAABCAQAAAC1HAwCAAAAC0lEQVR42mNk+A8AAQUBAScY42YAAAAASUVORK5CYII=")
    with packaged_server(bundle, root, env, use_fixture_exchange=True) as port:
        studio(port, "list", owner="a" * 48, status=403)
        assert studio(port, "list") == []
        current = studio(port, "create", document=model(), revision=0)["document"]
        assert studio(port, "select") is True
        assert not studio(port, "select", id="", previous="other-model")
        stack = studio(port, "stack")
        assert stack["blocked"] and not stack["ready"] and stack["gpu"]["accelerator"] in {"cpu", "cuda", "rocm"}
        assert [row["component"] for row in stack["components"]] == [
            "python", "venv", "torch", "sidecar", "geometry-weights", "texture-weights"]
        assert stack["root"] == str(profile / "model-studio") and stack["fresh"]
        assert not (profile / "model-studio").exists()
        generation = studio(port, "generation")
        assert generation["blocked"] and not generation["jobs"]
        profile_change = generation["profile"] | {"resolution": 512}
        assert studio(port, "configure", profile=profile_change)["profile"] == profile_change
        studio(port, "configure", profile=profile_change | {"resolution": -1}, status=422)
        asset = upload(port, obj, "obj", 0)
        current["meshes"] = [mesh(asset)]
        current = studio(port, "commit", revision=0, document=current)["document"]
        assert current["revision"] == 1
        studio(port, "commit", revision=0, document=current, status=422)
        assert download(port, asset) == obj

        # A title-only edit still needs its owned geometry. Losing a file,
        # replacing it with a link or making it public must leave history intact.
        [geometry] = profile.rglob(asset)
        preserved = studio(port, "read")
        def reject_change():
            studio(port, "commit", revision=1, document=current | {"title": "Must not persist"}, status=422)
            assert studio(port, "read") == preserved

        other = root / "moved.obj"
        geometry.rename(other)
        reject_change()
        geometry.symlink_to(other)
        reject_change()
        geometry.unlink()
        other.rename(geometry)
        geometry.chmod(0o644)
        reject_change()
        geometry.chmod(0o600)
        assert download(port, asset) == obj
        texture = upload(port, png, "png", 1)
        current["textures"] = [{"id": "map", "name": "Test", "slot": "baseColor", "assetId": texture,
                                "width": 1, "height": 1, "colorSpace": "srgb", "source": None}]
        current["materials"][0]["maps"]["baseColor"] = "map"
        current = studio(port, "commit", revision=1, document=current)["document"]
        assert download(port, texture) == png
        undone = studio(port, "undo", revision=2)
        assert not undone["document"]["textures"] and undone["canRedo"]
        assert download(port, texture) == png
        [owned] = profile.rglob(texture)
        owned.write_bytes(png[:-1] + bytes([png[-1] ^ 1]))
        studio(port, "redo", revision=3, status=422)
        assert studio(port, "read") == undone
        owned.write_bytes(png)
        assert studio(port, "redo", revision=3)["document"]["textures"] == current["textures"]

    with packaged_server(bundle, root, env, use_fixture_exchange=True) as port:
        assert studio(port, "generation")["profile"] == profile_change
        assert studio(port, "read")["document"]["revision"] == 4
        assert studio(port, "list")[0]["triangles"] == 1
        assert download(port, texture) == png
        [owned] = profile.rglob(texture)
        assert owned.stat().st_mode & 0o777 == 0o600
        owned.write_bytes(png + b"tampered")
        studio(port, "begin", operation="download", assetId=texture, status=422)
        owned.write_bytes(png)

        # Branch from before the texture import. Its image is now only the
        # concept for a mesh. The concept must survive save and undo, then be
        # collected when replacing its last reference in the redo branch.
        branch = studio(port, "undo", revision=4)["document"]
        source = {"kind": "authored", "generator": None, "jobId": None, "prompt": None,
                  "createdAt": current["createdAt"], "conceptAssetId": "asset-" + "f" * 64 + ".png"}
        branch["meshes"][0]["source"] = source
        studio(port, "commit", revision=5, document=branch, status=422)
        source["conceptAssetId"] = texture
        linked = studio(port, "commit", revision=5, document=branch)
        assert not linked["canRedo"] and not linked["document"]["textures"]
        assert download(port, texture) == png
        branch = studio(port, "undo", revision=6)["document"]
        assert download(port, texture) == png
        fork = studio(port, "commit", revision=7, document=branch | {"title": "New branch"})
        assert not fork["canRedo"] and not owned.exists()
        assert download(port, asset) == obj
        assert studio(port, "remove", revision=8) == []
        assert not geometry.exists()
        studio(port, "read", status=422)


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--package", type=Path, default=DEFAULT_PACKAGE)
    args = parser.parse_args()
    with tempfile.TemporaryDirectory(prefix="antimatter-studio-") as temporary:
        verify(args.package.resolve(), Path(temporary))
    print("Packaged 3D Studio authority, mesh and texture transfers, history, restart and tamper checks passed.")
