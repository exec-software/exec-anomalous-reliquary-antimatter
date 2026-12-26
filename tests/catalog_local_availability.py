#!/usr/bin/env python3
"""Verify Discover reports usable local bytes from private files and a synthetic CLI cache."""

from argparse import ArgumentParser
from hashlib import sha256
from pathlib import Path
from tempfile import TemporaryDirectory

from catalog_cli_cache import cache_file, inventory, object_requests
from catalog_downloads import CONTENT, PREFIX, REVISION, choose, download_origin, find, paths, state
from discover import verify_browser
from elf_package import packaged_server, private_env
from smoke import bridge
from workspace_bridge import create_threads


def verify(package, workspace, chrome):
    profile = workspace / "profile"
    trust = workspace / "trust"
    trust.mkdir(mode=0o700)
    cache = workspace / "private-cli-cache"
    placements = {"Browser": "link", "BlobOnly": "blob", "Regular": "regular", "Unsafe": "unsafe",
                  "WrongLink": "wrong", "AbsoluteLink": "absolute", "WrongSize": "blob", "PartialOnly": "blob"}
    for name, placement in placements.items():
        cache_file(cache, name, placement=placement)
    digest = sha256(CONTENT).hexdigest()
    (cache / "models--fixture--WrongSize" / "blobs" / digest).write_bytes(CONTENT[:-1])
    (cache / "models--fixture--PartialOnly" / "blobs" / digest).unlink()
    original = inventory(cache)

    with download_origin(trust) as (upstream, _, requests, replies, started, release):
        replies.update({name: "complete" for name in placements})
        environment = private_env(workspace / "runtime") | {
            "ANTIMATTER_STATE_DIR": str(profile),
            "ANTIMATTER_TEST_CATALOG_PORT": str(upstream),
            "ANTIMATTER_CA_FILE": str(trust / "root.pem"),
            "HF_HUB_CACHE": str(cache),
        }

        def model(port, name):
            result = bridge(port, "hub:model", "fixture/" + name)
            assert result["revision"] == REVISION
            return result["variants"][0]

        def expect(row, local, destination):
            assert row["bytes"] == len(CONTENT) and row["localBytes"] == local and row["destinationBytes"] == destination, row

        with packaged_server(package, workspace, environment) as port:
            for name in ("Browser", "BlobOnly", "Regular"):
                expect(model(port, name), len(CONTENT), 0)
            for name in ("Unsafe", "WrongLink", "AbsoluteLink", "WrongSize", "PartialOnly"):
                expect(model(port, name), 0, 0)
            assert bridge(port, "hub:downloads") == [] and inventory(cache) == original
            assert all(not path.startswith("/objects/") for path, _, _ in requests)

            paused = choose(port, "Paused")
            assert started.wait(5)
            find(port, paused, lambda item: item["bytesDone"] == PREFIX)
            expect(model(port, "Paused"), PREFIX, PREFIX)
            bridge(port, "hub:pause", paused)
            assert state(port, paused, "paused")["bytesDone"] == PREFIX
            target, partial, _ = paths(profile, paused)
            expect(model(port, "Paused"), partial.stat().st_size, partial.stat().st_size)
            assert not target.exists() and not (cache / "models--fixture--Paused").exists()
            release.set()

        with packaged_server(package, workspace, environment) as port:
            expect(model(port, "Paused"), PREFIX, PREFIX)
            replies["Paused"] = "complete"
            bridge(port, "hub:resume", paused)
            state(port, paused, "ready")
            expect(model(port, "Paused"), len(CONTENT), len(CONTENT))
            assert [headers.get("Range") for headers in object_requests(requests, "Paused")] == [None, f"bytes={PREFIX}-"]

            if chrome:
                bridge(port, "setup:complete")
                create_threads(port, "catalog-cache-browser-fixture")
                verify_browser(port, chrome, workspace / "browser", ("cache",))
                assert not object_requests(requests, "Browser")
                expect(model(port, "Browser"), len(CONTENT), len(CONTENT))


if __name__ == "__main__":
    parser = ArgumentParser(description=__doc__)
    parser.add_argument("--package", type=Path, required=True)
    parser.add_argument("--browser", type=Path)
    args = parser.parse_args()
    with TemporaryDirectory(prefix="antimatter-hub-local-bytes-") as temporary:
        verify(args.package.resolve(strict=True), Path(temporary), args.browser)
    print("Discover verified importable cache sizes, physical resume data, destination allocation, and unsafe cache misses.")
