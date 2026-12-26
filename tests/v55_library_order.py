#!/usr/bin/env python3
"""Verify selected v55 Library order imports in a private standalone profile."""

from argparse import ArgumentParser
import json
from pathlib import Path
import subprocess
from tempfile import TemporaryDirectory

from agent_tasks import application
from elf_package import HOST, bridge
from movie_media import private_dir, put_private
from movie_workbench import OWNER
from remote_desktop_view import chromium


CHANNEL = "library:order-import-v55"
RANKS = ["fixture:alpha", "previous:missing"]
LEGACY = ["fixture:charlie", "fixture:alpha", "fixture:bravo", "fixture:gone 🧪", "fixture:charlie"]
MERGED = RANKS + ["fixture:charlie", "fixture:bravo", "fixture:gone 🧪"]
DRAGGED = ["fixture:alpha", "fixture:bravo", "fixture:charlie", "previous:missing", "fixture:gone 🧪"]


def document(order, version=1):
    return json.dumps({"version": version, "order": order}, ensure_ascii=False)


def stamp(path):
    status = path.stat()
    return status.st_ino, status.st_mtime_ns, path.read_bytes()


def verify(bundle, room, browser=None, baseline=False):
    profile = private_dir(room / "profile")
    store = profile / "library-order.json"
    legacy = room / "library-order.json"
    old = document(LEGACY).encode()
    put_private(legacy, old)
    with application(bundle, room / "initial", profile) as (port, _):
        if baseline:
            bridge(port, "library:order-set", {"order": RANKS})
            before = stamp(store)
            bridge(port, CHANNEL, OWNER, document(LEGACY), status=501)
            assert stamp(store) == before
            return
        assert bridge(port, CHANNEL, OWNER, document([])) == {"imported": 0}
        assert not store.exists()
        assert bridge(port, CHANNEL, OWNER, document(["other:retired"])) == {"imported": 1}
        assert bridge(port, "library:order-get") == {"order": ["other:retired"]}
        assert store.stat().st_mode & 0o777 == 0o600
        bridge(port, "library:order-set", {"order": RANKS})
        before = stamp(store)
        bridge(port, CHANNEL, "wrong-desktop-window", document(LEGACY), status=403)
        bridge(port, CHANNEL, document(LEGACY), status=403)
        for invalid in ("not json", "[]", document([], 2), document("fixture:alpha"),
                        document(["fixture:bravo", 9]), document([" "]), document(["🧪" * 257]),
                        document([f"fixture:{i}" for i in range(2001)]),
                        document(["fixture:bravo"]) + " " * 262144):
            bridge(port, CHANNEL, OWNER, invalid, status=422)
            assert stamp(store) == before
        assert bridge(port, CHANNEL, OWNER, document([])) == {"imported": 0}
        assert stamp(store) == before

        if browser:
            bridge(port, "setup:complete")
            bridge(port, "providers:add", {"id": "fixture", "name": "Library fixture",
                "baseUrl": "http://127.0.0.1:1/v1", "kind": "openai-compatible", "protocol": "openai-chat",
                "models": [{"id": name.lower(), "name": name} for name in ("Alpha", "Bravo", "Charlie")]})
            invalid_file = room / "wrong-version.json"
            put_private(invalid_file, document(LEGACY, 2).encode())
            with chromium(room, browser) as debugger:
                script = Path(__file__).with_suffix(".mjs")
                subprocess.run(["node", script, debugger, f"http://{HOST}:{port}/", OWNER, legacy, invalid_file],
                               check=True, timeout=60)
        else:
            assert bridge(port, CHANNEL, OWNER, document(LEGACY)) == {"imported": 3}
        stored = DRAGGED if browser else MERGED
        assert bridge(port, "library:order-get") == {"order": stored}
        assert json.loads(store.read_bytes()) == {"version": 1, "order": stored}
        assert store.stat().st_mode & 0o777 == 0o600 and legacy.read_bytes() == old
        original = stamp(store)
        assert bridge(port, CHANNEL, OWNER, document(LEGACY)) == {"imported": 0}
        assert stamp(store) == original

        full = [f"fixture:{i}" for i in range(2000)]
        bridge(port, "library:order-set", {"order": []})
        assert bridge(port, CHANNEL, OWNER, document(full), timeout=20) == {"imported": 2000}
        assert json.loads(store.read_bytes()) == {"version": 1, "order": full}
        full_before = stamp(store)
        bridge(port, CHANNEL, OWNER, document(["fixture:2000"]), status=422, timeout=20)
        assert stamp(store) == full_before
        assert bridge(port, "library:order-set", {"order": stored}) == {"order": stored}

        conflicted = b'{"version":2,"order":["manual:unknown"]}'
        put_private(store, conflicted)
        corrupt = stamp(store)
        bridge(port, CHANNEL, OWNER, document(["fixture:unseen"]), status=422)
        assert stamp(store) == corrupt
        put_private(store, original[2])

    with application(bundle, room / "reopened", profile) as (port, _):
        assert bridge(port, "library:order-get") == {"order": stored}


if __name__ == "__main__":
    parser = ArgumentParser(description=__doc__)
    parser.add_argument("--package", type=Path, required=True)
    parser.add_argument("--browser")
    parser.add_argument("--baseline", action="store_true")
    args = parser.parse_args()
    with TemporaryDirectory(prefix="antimatter-v55-library-order-") as folder:
        verify(args.package.resolve(strict=True), Path(folder), args.browser, args.baseline)
    print("The baseline has no v55 Library order import." if args.baseline else
          "v55 Library order import preserved local and inactive ranks, bounds, private persistence, and no-op files.")
