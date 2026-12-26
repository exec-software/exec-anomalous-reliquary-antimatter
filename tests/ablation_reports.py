#!/usr/bin/env python3
"""Verify standalone report imports through the native chooser's private handoff."""

from argparse import ArgumentParser
from hashlib import sha256
import json
from pathlib import Path
from tempfile import TemporaryDirectory

from agent_tasks import application
from elf_package import bridge
from movie_media import put_private
from movie_workbench import OWNER
from universe_entitlements import rejected


CHOOSE = "universes:choose-ablation-report"
POLL = "universes:poll-ablation-report"


def reply(root, receipt, selection):
    put_private(root / "exchange/folder-reply",
                json.dumps({"id": receipt, "kind": "file", "path": selection, "error": ""}).encode())


def verify(bundle, root):
    profile = root / "profile"
    profile.mkdir(mode=0o700)
    selected = root / "synthetic é.json"
    raw = '\ufeff{\n  "fixture": "synthetic test — 😀"\n}'.encode()
    selected.write_bytes(raw)
    link = root / "linked-report.json"
    link.symlink_to(selected)
    oversized = root / "oversized.json"
    with oversized.open("wb") as file:
        file.truncate(1024 * 1024 + 1)
    invalid = root / "invalid-utf8.json"
    invalid.write_bytes(b'\xff')

    server = root / "server"
    with application(bundle, server, profile) as (port, _):
        rejected(port, CHOOSE, "f" * 48, status=403)
        receipt = bridge(port, CHOOSE, OWNER)
        chooser = json.loads((server / "exchange/folder-request").read_text())
        assert chooser["id"] == receipt and chooser["filters"][0]["extensions"] == ["json"], chooser
        assert bridge(port, POLL, OWNER, receipt)["done"] is False
        rejected(port, POLL, OWNER, "f" * 48, status=422, reason="selection")
        reply(server, receipt, str(selected))
        result = bridge(port, POLL, OWNER, receipt)
        report = result["selected"]
        assert result["done"] and report["text"].encode() == raw, result
        assert report["provenance"] | {"importedAt": "timestamp"} == {
            "fileName": selected.name, "byteSize": len(raw), "sha256": sha256(raw).hexdigest(),
            "importedAt": "timestamp", "origin": "file",
        }, report
        assert report["provenance"]["importedAt"].endswith("Z")
        assert str(root) not in json.dumps(result)
        rejected(port, POLL, OWNER, receipt, status=422, reason="selection")

        cancelled = bridge(port, CHOOSE, OWNER)
        reply(server, cancelled, None)
        assert bridge(port, POLL, OWNER, cancelled) == {"done": True, "selected": None}

        for path, reason in [(link, "regular evaluation report"), (oversized, "1 MiB"), (invalid, "UTF-8")]:
            denied = bridge(port, CHOOSE, OWNER)
            reply(server, denied, str(path))
            rejected(port, POLL, OWNER, denied, status=422, reason=reason)
        assert not (profile / "universes/heretic-ablation").exists()


if __name__ == "__main__":
    parser = ArgumentParser(description=__doc__)
    parser.add_argument("--package", type=Path, required=True)
    args = parser.parse_args()
    with TemporaryDirectory(prefix="antimatter-ablation-reports-") as scratch:
        verify(args.package.resolve(strict=True), Path(scratch))
    print("ELF report chooser verified ownership, one-use completion, provenance, cancellation and safe file bounds.")
