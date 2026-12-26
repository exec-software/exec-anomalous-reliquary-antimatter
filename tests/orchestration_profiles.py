#!/usr/bin/env python3
"""Exercise Model Library orchestration profiles through the production bridge."""

import argparse
from pathlib import Path
import tempfile

from elf_package import packaged_server, private_env
from smoke import bridge, serve


def verify(root, package):
    profile = root / "profile"
    directory = profile / "profiles"
    env = private_env(root / "runtime") | {"ANTIMATTER_STATE_DIR": str(profile)}

    def server():
        return packaged_server(package, root, env) if package else serve(profile, env, ready_timeout=45)

    def call(port, operation, *args, **kwargs):
        return bridge(port, "orchestration:" + operation, *args, **kwargs)

    old_source = (
        "# Hand-written v55 file\r\n"
        "id: hand-authored\r\n"
        "name: A hand-written profile\r\n"
        "description: For experiments\r\n"
        "mode: single\r\n"
        "roles:\r\n"
        "  # this comment survives\r\n"
        "  default: worker\r\n"
        "  audio: {model: fixture/stt, provider: local-endpoint, workload: named}\r\n"
        "unknown: {future-setting: preserved}\r\n"
    ).encode()
    input_profile = {
        "id": "private-fixture", "name": "Private profile 🎛️", "description": 'A "named" workload #',
        "mode": "provider", "roles": {
            "default": {"provider": "local-endpoint", "model": "fixture/coder", "workload": "named"},
            "review": {"provider": None, "model": "demo:review"},
        },
    }

    with server() as port:
        assert call(port, "location") == str(directory)
        empty = call(port, "list")
        assert empty["selectedId"] is None
        assert {entry["id"] for entry in empty["profiles"]} == {
            "one-box", "two-box", "coder-next-straight", "coder-next-pool",
        }
        assert directory.stat().st_mode & 0o777 == 0o700
        call(port, "remove", "one-box")
        assert not (directory / "one-box.yaml").exists()
        assert "one-box" not in {entry["id"] for entry in call(port, "list")["profiles"]}
        hand = directory / "hand-authored.yml"
        hand.write_bytes(old_source)
        hand.chmod(0o600)
        bad = directory / "bad.yaml"
        bad.write_text("id: bad\nroles: {audio: value}\n")
        bad.chmod(0o600)
        outside = root / "outside.yaml"
        outside.write_bytes(old_source)
        outside.chmod(0o600)
        (directory / "symlink.yaml").symlink_to(outside)
        readable = directory / "public.yaml"
        readable.write_bytes(b"roles: {default: outside}\n")
        readable.chmod(0o644)
        state = call(port, "list")
        assert {entry["id"] for entry in state["profiles"]} == {
            "two-box", "coder-next-straight", "coder-next-pool", "hand-authored",
        }, state
        prior = next(entry for entry in state["profiles"] if entry["id"] == "hand-authored")
        assert prior["mode"] == "local" and not prior["editableSlots"]
        assert prior["roles"]["default"] == {"provider": None, "model": "worker", "workload": None}
        assert prior["roles"]["audio"]["workload"] == "named"
        updated = call(port, "rename", "hand-authored", 'quote " #')
        assert updated["name"] == 'quote " #'
        expected = old_source.replace(b"A hand-written profile", b'"quote \\" #"')
        assert hand.read_bytes() == expected, hand.read_bytes()
        tagged = call(port, "setMode", "hand-authored", "distributed")
        assert tagged["mode"] == "distributed"
        assert hand.read_bytes() == expected.replace(b"mode: single", b'mode: "distributed"')
        assert "mode" not in call(port, "setMode", "hand-authored", None)
        call(port, "save", input_profile | {"id": "hand-authored", "revision": prior["revision"]}, status=422)
        call(port, "select", "symlink", status=422)
        call(port, "remove", "symlink", status=422)
        call(port, "select", "../outside", status=422)
        call(port, "select", "", status=400)
        call(port, "list", status=403, headers={"Origin": "https://private-fixture.invalid"})
        call(port, "save", input_profile | {"roles": {"code": {"model": "orphan"}}}, status=422)
        saved = call(port, "save", input_profile)
        assert saved["editableSlots"] and saved["roles"]["default"] == input_profile["roles"]["default"]
        target = Path(saved["path"])
        assert target.stat().st_mode & 0o777 == 0o600
        call(port, "save", input_profile | {"name": "Colliding create"}, status=422)
        changed = call(port, "save", input_profile | {"name": "Edited name", "revision": saved["revision"]})
        assert changed["name"] == "Edited name" and changed["revision"] != saved["revision"]
        call(port, "save", input_profile | {"revision": saved["revision"]}, status=422)
        assert call(port, "select", "private-fixture") == "private-fixture"
        assert call(port, "list")["selectedId"] == "private-fixture"
        assert outside.read_bytes() == old_source
        snapshot = bridge(port, "orchestrator:snapshot")
        assert not snapshot["active"] and not snapshot["running"]
        bridge(port, "orchestrator:start", status=403)

    with server() as port:
        current = call(port, "list")
        assert current["selectedId"] == "private-fixture"
        assert any(entry["name"] == "Edited name" and entry["id"] == "private-fixture" for entry in current["profiles"])
        assert all(entry["id"] != "one-box" for entry in current["profiles"])
        assert call(port, "select", None) is None
        assert call(port, "select", "private-fixture") == "private-fixture"
        assert all(entry["id"] != "private-fixture" for entry in call(port, "remove", "private-fixture"))
        assert call(port, "list")["selectedId"] is None
        assert not target.exists()


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--package", type=Path)
    args = parser.parse_args()
    with tempfile.TemporaryDirectory(prefix="antimatter-orchestration-") as temporary:
        verify(Path(temporary), args.package)
    print("Orchestration profile starters, v55 YAML, inline edits, private CRUD and selection passed.")
