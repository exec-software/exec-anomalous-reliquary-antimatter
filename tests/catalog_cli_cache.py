#!/usr/bin/env python3
"""Verify reuse of synthetic HF cache files through the packaged download service."""

import argparse
from hashlib import sha256
import os
from pathlib import Path
import stat
import tempfile

from catalog_downloads import CONTENT, FILENAME, METADATA_CONTENT, REVISION, assert_installed, choose, download_origin, find, paths, state
from elf_package import packaged_server, private_env
from smoke import bridge


def cache_file(root, name, contents=CONTENT, placement="link"):
    digest = sha256(contents).hexdigest()
    repo = root / ("models--fixture--" + name)
    blob = repo / "blobs" / digest
    link = repo / "snapshots" / REVISION / FILENAME
    for directory in (root, repo, blob.parent, repo / "snapshots", link.parent.parent, link.parent):
        directory.mkdir(parents=True, mode=0o755, exist_ok=True)
        directory.chmod(0o755)
    if placement == "regular":
        link.write_bytes(contents)
        link.chmod(0o644)
        return
    blob.write_bytes(contents)
    blob.chmod(0o644)
    partial = blob.with_suffix(".incomplete")
    partial.write_bytes(b"Only the HF CLI owns this partial.")
    partial.chmod(0o644)
    target = os.path.relpath(blob, link.parent)
    if placement == "link":
        link.symlink_to(target)
    if placement == "absolute":
        link.symlink_to(blob)
    if placement == "wrong":
        other = blob.with_name("other")
        other.write_bytes(contents)
        other.chmod(0o644)
        link.symlink_to(os.path.relpath(other, link.parent))
    if placement == "corrupt":
        link.symlink_to(target)
        blob.write_bytes(contents[:-1] + bytes([contents[-1] ^ 1]))
    if placement == "unsafe":
        link.symlink_to(target)
        blob.chmod(0o664)


def inventory(root):
    result = {}
    for path in sorted(root.rglob("*")):
        info = path.lstat()
        contents = path.readlink() if path.is_symlink() else sha256(path.read_bytes()).hexdigest() if path.is_file() else None
        result[str(path.relative_to(root))] = (info.st_ino, info.st_mode, info.st_mtime_ns, info.st_ctime_ns, contents)
    return result


def object_requests(requests, name):
    return [fields for path, _, fields in requests if path == "/objects/" + name]


def verify(package, workspace):
    profile = workspace / "profile"
    trust = workspace / "trust"
    trust.mkdir(mode=0o700)
    shared = workspace / "fake CLI cache"
    legacy = workspace / "different legacy location"
    hf_home = workspace / "explicit HF home"
    xdg = workspace / "xdg cache"
    alternate_home = workspace / "ordinary home"
    corrupt_legacy = legacy / "unused"
    detected = {"Linked": (METADATA_CONTENT, "link"), "BlobOnly": (CONTENT, "blob"), "RegularSnapshot": (CONTENT, "regular"),
                "Absolute": (CONTENT, "absolute"), "Wrong": (CONTENT, "wrong"), "Corrupt": (CONTENT, "corrupt"),
                "Unsafe": (CONTENT, "unsafe")}
    for name, (contents, placement) in detected.items():
        cache_file(shared, name, contents, placement)
    cache_file(corrupt_legacy, "LegacyPriority")
    cache_file(hf_home / "hub", "HfHomePriority")
    cache_file(xdg / "huggingface" / "hub", "XdgPriority")
    cache_file(alternate_home / ".cache" / "huggingface" / "hub", "HomePriority")
    roots = [shared, legacy, hf_home, xdg, alternate_home]
    before = [inventory(path) for path in roots]
    modes = {name: "complete" for name in detected}
    modes.update({name: "complete" for name in ["LegacyPriority", "HfHomePriority", "XdgPriority", "HomePriority"]})
    modes["InterruptedCache"] = "drop"
    with download_origin(trust, payloads={"Linked": METADATA_CONTENT}) as (upstream, _, requests, replies, _, _):
        replies.update(modes)
        env = private_env(workspace / "runtime") | {"ANTIMATTER_STATE_DIR": str(profile),
            "ANTIMATTER_TEST_CATALOG_PORT": str(upstream), "ANTIMATTER_CA_FILE": str(trust / "root.pem"),
            "HF_HUB_CACHE": "  fake CLI cache  ", "HUGGINGFACE_HUB_CACHE": str(legacy),
            "HF_HOME": str(hf_home), "XDG_CACHE_HOME": str(xdg)}
        with packaged_server(package, workspace, env) as port:
            for name in ("Linked", "BlobOnly", "RegularSnapshot"):
                identity = choose(port, name)
                record = (find(port, identity, lambda job: job["architecture"] == "qwen3")
                          if name == "Linked" else state(port, identity, "ready"))
                assert_installed(profile, identity, record, detected[name][0])
                assert not object_requests(requests, name), name
            for name in ("Absolute", "Wrong", "Corrupt", "Unsafe"):
                identity = choose(port, name)
                assert_installed(profile, identity, state(port, identity, "ready"))
                assert len(object_requests(requests, name)) == 1, name
            interrupted = choose(port, "InterruptedCache")
            assert state(port, interrupted, "failed")["bytesDone"] > 0

        target, network_partial, _ = paths(profile, interrupted)
        network_partial.unlink()
        abandoned = target.with_name(target.name + ".cache-incomplete")
        abandoned.write_bytes(b"bytes from an abandoned private copy")
        abandoned.chmod(0o600)
        replies["InterruptedCache"] = "complete"
        with packaged_server(package, workspace, env) as port:
            bridge(port, "hub:resume", interrupted)
            assert_installed(profile, interrupted, state(port, interrupted, "ready"))
            assert not abandoned.exists()
            assert [fields.get("Range") for fields in object_requests(requests, "InterruptedCache")] == [None, None]

        precedence = [
            ("LegacyPriority", {"HF_HUB_CACHE": "  ", "HUGGINGFACE_HUB_CACHE": "  different legacy location/unused "}),
            ("HfHomePriority", {"HF_HUB_CACHE": "", "HUGGINGFACE_HUB_CACHE": ""}),
            ("XdgPriority", {"HF_HUB_CACHE": "", "HUGGINGFACE_HUB_CACHE": "", "HF_HOME": ""}),
            ("HomePriority", {"HF_HUB_CACHE": "", "HUGGINGFACE_HUB_CACHE": "", "HF_HOME": "", "XDG_CACHE_HOME": "",
                              "HOME": str(alternate_home)}),
        ]
        for name, overrides in precedence:
            with packaged_server(package, workspace, env | overrides) as port:
                identity = choose(port, name)
                assert_installed(profile, identity, state(port, identity, "ready"))
                assert not object_requests(requests, name), name
    for original, root in zip(before, roots):
        updated = inventory(root)
        for name, record in original.items():
            # Publishing new children can change directory timestamps.
            if stat.S_ISDIR(record[1]):
                assert updated[name][:2] == record[:2], name
            else:
                assert updated[name] == record, name


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--package", type=Path, required=True)
    args = parser.parse_args()
    with tempfile.TemporaryDirectory(prefix="antimatter-hf-cache-fixture-") as directory:
        verify(args.package.resolve(strict=True), Path(directory))
    print("Pinned HF blobs and snapshots copied privately, unsafe or corrupt entries fetched, CLI files preserved.")
