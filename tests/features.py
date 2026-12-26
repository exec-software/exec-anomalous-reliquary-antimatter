#!/usr/bin/env python3
"""Check feature dashboard state and persistence through the Matrix bridge."""

import argparse
from concurrent.futures import ThreadPoolExecutor
import json
from pathlib import Path
import shutil
import socket
import stat
import tempfile

from elf_package import packaged_server, private_env
from smoke import bridge, request, serve

EMPTY = {"revision": 0, "applications": [], "audit": [],
         "api": {"enabled": False, "endpoint": None, "error": None, "available": True}}


def get(port):
    return bridge(port, "features:get")


def update(port, revision, kind, status=200, **fields):
    return bridge(port, "features:update", revision, {"kind": kind, **fields}, status=status)


def only_flag(snapshot):
    return snapshot["applications"][0]["features"][0]


def assert_private(path):
    assert stat.S_IMODE(path.stat().st_mode) == 0o600


def check(root, package):
    profile = root / "profile"
    features_file = profile / "features.json"

    def server():
        if package:
            return packaged_server(package, root, private_env(root / "runtime") | {
                "ANTIMATTER_STATE_DIR": str(profile),
            })
        return serve(profile)

    with server() as port:
        assert get(port) == EMPTY
        assert not features_file.exists()
        bridge(port, "features:get", 0, status=400)
        bridge(port, "features:configure-api", "true", status=400)
        bridge(port, "features:configure-api", True, False, status=400)
        bridge(port, "features:update", "0", {}, status=400)
        bridge(port, "features:update", 0, None, status=422)
        bridge(port, "features:update", 0, {"kind": "application", "id": "site", "name": "Foreign"},
               status=403, headers={"Origin": "https://example.invalid"})

        for invalid in ("", "9app", "../app", "a space", "é", "A" * 81):
            update(port, 0, "application", id=invalid, name="Fixture", status=422)
        for invalid in ("", "　", "a\x00b", "name\n", "name\t", "🧪" * 61):
            update(port, 0, "application", id="site", name=invalid, status=422)
        assert get(port) == EMPTY

        created = update(port, 0, "application", id="Site.Main_v2", name=" Demo 🧪　")
        assert created["applications"] == [{"id": "Site.Main_v2", "name": "Demo 🧪", "features": []}]
        assert created["audit"][0]["key"] is None and created["audit"][0]["actor"] == "desktop"
        assert created["revision"] == 1 and created["audit"][0]["at"] > 0
        assert_private(features_file)
        original_bytes = features_file.read_bytes()
        update(port, 0, "remove-application", id="Site.Main_v2", status=422)
        update(port, 1, "declare", application="other", key="Preview", description="", defaultEnabled=False, status=422)
        update(port, 1, "declare", application="Site.Main_v2", key="Preview", description="", defaultEnabled=1, status=422)
        update(port, 1, "declare", application="Site.Main_v2", key="Preview", description="🧪" * 251, defaultEnabled=False, status=422)
        update(port, 1, "override", application="Site.Main_v2", key="Preview", value=True, status=422)
        assert features_file.read_bytes() == original_bytes

        def create_flag():
            body = json.dumps({"channel": "features:update", "args": [1, {
                "kind": "declare", "application": "Site.Main_v2", "key": "Preview", "description": "  May show  ",
                "defaultEnabled": False,
            }]})
            return request(port, "POST", "/api/bridge", {
                "Origin": f"http://127.0.0.1:{port}", "Content-Type": "application/json",
            }, body)

        with ThreadPoolExecutor(2) as pool:
            responses = list(pool.map(lambda _: create_flag(), range(2)))
        assert sorted(code for code, _ in responses) == [200, 422], responses
        declared = get(port)
        assert declared["revision"] == 2
        assert only_flag(declared) == {"key": "Preview", "description": "May show", "defaultEnabled": False,
                                       "override": None, "enabled": False}
        update(port, 2, "override", application="Site.Main_v2", key="Preview", status=422)
        update(port, 2, "override", application="Site.Main_v2", key="Preview", value=1, status=422)
        overridden = update(port, 2, "override", application="Site.Main_v2", key="Preview", value=True)
        assert only_flag(overridden)["enabled"] and only_flag(overridden)["override"] is True
        edited = update(port, 3, "declare", application="Site.Main_v2", key="Preview",
                        description="<strong>text</strong>", defaultEnabled=False)
        assert only_flag(edited) == {"key": "Preview", "description": "<strong>text</strong>", "defaultEnabled": False,
                                     "override": True, "enabled": True}
        reset = update(port, 4, "override", application="Site.Main_v2", key="Preview", value=None)
        assert only_flag(reset)["enabled"] is False and only_flag(reset)["override"] is None
        renamed = update(port, 5, "application", id="Site.Main_v2", name="Renamed")
        assert renamed["applications"][0]["name"] == "Renamed"
        assert only_flag(renamed) == only_flag(reset)
        configured = bridge(port, "features:configure-api", True)
        assert configured["revision"] == 7 and configured["audit"] == renamed["audit"]
        assert configured["api"]["enabled"] and configured["api"]["available"]
        assert configured["api"]["endpoint"] and configured["api"]["error"] is None
        assert bridge(port, "features:configure-api", True) == configured
        assert json.loads(features_file.read_text())["apiEnabled"] is True

    with server() as port:
        restored = get(port)
        assert {**restored, "api": None} == {**configured, "api": None}
        assert restored["api"]["enabled"] and restored["api"]["available"] and restored["api"]["error"] is None
        assert restored["api"]["endpoint"] != configured["api"]["endpoint"]
        disabled = bridge(port, "features:configure-api", False)
        assert disabled["revision"] == 8 and disabled["api"] == EMPTY["api"]
        assert disabled["applications"] == configured["applications"]
        assert [entry["action"] for entry in disabled["audit"]] == [
            "application", "override", "declare", "override", "declare", "application",
        ]
        removed = update(port, 8, "remove-feature", application="Site.Main_v2", key="Preview")
        assert removed["applications"][0]["features"] == [] and removed["audit"][0]["key"] == "Preview"
        update(port, 9, "remove-feature", application="Site.Main_v2", key="Preview", status=422)
        final = update(port, 9, "remove-application", id="Site.Main_v2")
        assert final["applications"] == [] and final["audit"][0]["action"] == "remove-application"
        assert_private(features_file)

        legacy = {
            "version": 1, "revision": 20, "apiEnabled": False,
            "applications": [{"id": "Legacy", "name": " Legacy ", "features": [
                {"key": "Preview", "description": "Demo", "defaultEnabled": True, "override": None, "enabled": False},
            ]}],
            "audit": [{"at": number, "application": "Legacy", "key": "Preview", "action": "declare", "actor": "sdk"}
                      for number in range(200, 0, -1)],
        }
        features_file.write_text(json.dumps(legacy), encoding="utf-8")
        assert only_flag(get(port))["enabled"]
        carried = update(port, 20, "override", application="Legacy", key="Preview", value=False)
        assert only_flag(carried)["enabled"] is False and only_flag(carried)["override"] is False
        assert len(carried["audit"]) == 200 and carried["audit"][1]["actor"] == "sdk"
        assert carried["audit"][-1]["at"] == 2

        for broken in ("{", json.dumps({**legacy, "applications": legacy["applications"] * 2}),
                       json.dumps({**legacy, "audit": legacy["audit"] + legacy["audit"][:1]})):
            features_file.write_text(broken, encoding="utf-8")
            bridge(port, "features:get", status=422)
            bridge(port, "features:configure-api", True, status=422)
            update(port, 20, "remove-application", id="Legacy", status=422)
            assert features_file.read_text() == broken

        outside = root / "elsewhere.json"
        shutil.move(features_file, outside)
        features_file.symlink_to(outside)
        rejected = outside.read_bytes()
        bridge(port, "features:get", status=422)
        bridge(port, "features:configure-api", True, status=422)
        assert features_file.is_symlink() and outside.read_bytes() == rejected


def sdk_request(endpoint, *parts):
    with socket.socket(socket.AF_UNIX, socket.SOCK_STREAM) as client:
        client.settimeout(4)
        client.connect(str(endpoint))
        for part in parts:
            client.sendall(part)
        with client.makefile("rb") as response:
            return response.read()


def check_sdk(root, package):
    root.mkdir()
    profile = root / "profile"

    def server():
        if package:
            return packaged_server(package, root, private_env(root / "runtime") | {
                "ANTIMATTER_STATE_DIR": str(profile),
            })
        return serve(profile)

    with server() as port:
        assert bridge(port, "features:sdk-revision") == 0
        update(port, 0, "application", id="Workspace", name="Real SDK")
        state = bridge(port, "features:configure-api", True)
        endpoint = Path(state["api"]["endpoint"])
        assert stat.S_ISSOCK(endpoint.stat().st_mode) and stat.S_IMODE(endpoint.stat().st_mode) == 0o600
        assert stat.S_IMODE(endpoint.parent.stat().st_mode) == 0o700
        assert sdk_request(endpoint, b"1\tLIST\tWorkspace\n") == b"OK\t[]\n"
        assert sdk_request(endpoint, b"1\tLIST\tOther\n").startswith(b"ERR\tRegister")
        assert sdk_request(endpoint, b"1\tLIST\tWorkspace\nextra").startswith(b"ERR\tOne request")
        assert sdk_request(endpoint, b"1\tDECLARE\t", b"Workspace\tExperimental\t1\n") == b"OK\t1\n"
        assert sdk_request(endpoint, b"1\tGET\tWorkspace\tExperimental\n") == b"OK\t1\n"
        assert sdk_request(endpoint, b"1\tSET\tWorkspace\tExperimental\t0\n") == b"OK\t0\n"
        assert sdk_request(endpoint, b"1\tSET\tWorkspace\tExperimental\t-1\n") == b"OK\t1\n"
        assert json.loads(sdk_request(endpoint, b"1\tLIST\tWorkspace\n").split(b"\t", 1)[1]) == [
            {"key": "Experimental", "description": "", "defaultEnabled": True, "override": None, "enabled": True},
        ]
        assert bridge(port, "features:sdk-revision") == 3
        assert get(port)["audit"][0]["actor"] == "sdk"
        assert bridge(port, "features:configure-api", False)["api"] == EMPTY["api"]
        assert not endpoint.exists()
        next_endpoint = Path(bridge(port, "features:configure-api", True)["api"]["endpoint"])
        assert next_endpoint != endpoint and next_endpoint.exists()
    assert not next_endpoint.exists()

    with server() as port:
        restored = Path(get(port)["api"]["endpoint"])
        assert restored != next_endpoint
        assert sdk_request(restored, b"1\tGET\tWorkspace\tExperimental\n") == b"OK\t1\n"
        assert get(port)["audit"][0]["actor"] == "sdk"
    assert not restored.exists()


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--package", type=Path, help="Test a relocated standalone ELF bundle")
    options = parser.parse_args()
    with tempfile.TemporaryDirectory(prefix="antimatter-features-") as temporary:
        root = Path(temporary)
        package = options.package and options.package.resolve()
        check(root, package)
        check_sdk(root / "sdk", package)
    print("Feature management and the private Unix SDK passed durable state, mutation, and restart checks.")
