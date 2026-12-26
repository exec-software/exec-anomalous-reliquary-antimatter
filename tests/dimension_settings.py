#!/usr/bin/env python3
"""Exercise the packaged Dimension host using private profiles and real restarts."""
from argparse import ArgumentParser
import json
from pathlib import Path
from tempfile import TemporaryDirectory

from agent_tasks import application
from elf_package import bridge, private_env, packaged_server
from movie_media import private_dir, put_private
from movie_workbench import OWNER


SELECT = "co.antimatter.next.settings:select-interface"


def check_binding(port, data):
    before = data.read_bytes()
    change = {"surface": "lambda"}
    bridge(port, "surface:set", "lambda", status=403)
    for args in [(), (change,), ("", change), ("0" * 48, change), (OWNER, change, "instance-a2e")]:
        bridge(port, SELECT, *args, status=403)
    for invalid in [None, "lambda", [], {}, {"other": "lambda"}, {"surface": True},
                    {"surface": "classic"}, change | {"context": "instance-a2e"},
                    change | {"requires": ["preferences.write"]}, change | {"layout": "other"}]:
        bridge(port, SELECT, OWNER, invalid, status=422)
    bridge(port, "co.antimatter.next.composer:send", OWNER, change, status=501)
    assert data.read_bytes() == before
    assert bridge(port, "surface:get") == "legacy"
    assert bridge(port, SELECT, OWNER, change) == "lambda"
    assert bridge(port, "surface:get") == "lambda"


def verify(bundle, room):
    root = private_dir(room / "shared state")
    directory = root / "dimension-settings"
    data = directory / "settings.bin"
    key = "antimatter.lambda.views"
    initial = {key: '["A previous desk"]'}
    put_private(root / "desktop-surface.json", b'"legacy"')
    put_private(root / "lambda-layout.json", json.dumps(initial).encode())

    def start(name, instance=""):
        return application(bundle, room / name, root, extra_env={"ANTIMATTER_INSTANCE": instance})

    def read(port):
        return bridge(port, "surface:open-layout", timeout=25)

    def put(port, content, expected, status=200):
        return bridge(port, "surface:commit-layout", content, expected, status=status, timeout=25)

    with start("upgrade") as (port, _):
        assert bridge(port, "surface:get") == "legacy"
        assert read(port) == {"version": 0, "values": initial}
        check_binding(port, data)
        put(port, {}, -1, 422)
        put(port, {}, "0", 422)
        put(port, [], 0, 422)
        # Measure in bytes. The layout itself would not fit in a scalar property.
        large = {key: "x" * 600000 + "λ"}
        revision = put(port, large, 0)
        assert revision == 1 and read(port) == {"version": 1, "values": large}
        before = data.read_bytes()
        assert len(before) < 2048 and b"previous desk" not in before
        assert data.stat().st_mode & 0o777 == 0o600 and directory.stat().st_mode & 0o777 == 0o700
        first, = directory.glob("layout-*.json")
        assert first.stat().st_mode & 0o777 == 0o600
        assert put(port, {key: "stale"}, 0) is None
        put(port, {key: "x" * (900 * 1024)}, revision, 422)
        assert before == data.read_bytes() and list(directory.glob("layout-*.json")) == [first]
        latest = {key: "Desk 🪐"}
        assert put(port, latest, revision) == 2
        assert not first.exists()
        active, = directory.glob("layout-*.json")
        assert json.loads(active.read_text()) == latest
        assert json.loads((root / "lambda-layout.json").read_text()) == initial

    # Even an explicitly reused state root cannot collapse the unnamed,
    # "default", and "a2e" settings contexts.
    for name in ("a2e", "default"):
        with start(name, name) as (port, _):
            assert bridge(port, "surface:get") == "lambda"
            assert read(port) == {"version": 0, "values": {}}
            assert bridge(port, SELECT, OWNER, {"surface": "legacy"}) == "legacy"
            assert put(port, {key: name}, 0) == 1
    with start("reopen") as (port, _):
        assert bridge(port, "surface:get") == "lambda"
        assert read(port) == {"version": 2, "values": latest}
        original = active.read_bytes()
        active.write_text("{}")
        bridge(port, "surface:open-layout", status=422)
        active.write_bytes(original)
        assert read(port)["values"] == latest
        # The older route participates in the exact same version sequence.
        assert bridge(port, "surface:save-layout", {key: "compatibility"})
        assert put(port, latest, 2) is None and read(port)["version"] == 3
    with start("a2e-reopen", "a2e") as (port, _):
        assert bridge(port, "surface:get") == "legacy"
        assert read(port) == {"version": 1, "values": {key: "a2e"}}
        assert bridge(port, SELECT, OWNER, {"surface": "lambda"}) == "lambda"
        put_private(room / "a2e-reopen/exchange/renderer-retired", (OWNER + "\n").encode())
        bridge(port, SELECT, OWNER, {"surface": "legacy"}, status=403)
        bridge(port, "surface:set", "legacy", status=403)
        assert bridge(port, "surface:get") == "lambda"

    # A standalone --serve launch has no native window to supply the verb token.
    browser = room / "browser"
    env = private_env(browser) | {"ANTIMATTER_STATE_DIR": str(root)}
    with packaged_server(bundle, browser, env) as port:
        bridge(port, SELECT, OWNER, {"surface": "legacy"}, status=403)
        bridge(port, "surface:set", "unknown", status=422)
        assert bridge(port, "surface:set", "legacy") == "legacy"
    with start("after-browser") as (port, _):
        assert bridge(port, "surface:get") == "legacy"
        assert read(port) == {"version": 3, "values": {key: "compatibility"}}

    corrupt = b"not a settings snapshot"
    data.write_bytes(corrupt)
    with start("corrupt") as (port, _):
        # A failed store never becomes a second blank profile. The ordinary
        # renderer can still recover via the one-launch legacy option.
        bridge(port, "surface:get", status=422)
        bridge(port, "surface:open-layout", status=422)
        bridge(port, "surface:set", "lambda", status=403)
        bridge(port, SELECT, OWNER, {"surface": "lambda"}, status=422)
        assert data.read_bytes() == corrupt
    print("Dimension migration, compact layout references, stale writers, private scopes and failure recovery passed.")


if __name__ == "__main__":
    parser = ArgumentParser(description=__doc__)
    parser.add_argument("--package", type=Path, required=True)
    args = parser.parse_args()
    with TemporaryDirectory(prefix="am-dimension-") as tmp:
        verify(args.package.resolve(strict=True), Path(tmp))
