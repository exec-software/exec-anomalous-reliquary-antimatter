#!/usr/bin/env python3
"""Check first-run, upgrade and main-assistant behavior in a private Linux package."""

from argparse import ArgumentParser
from pathlib import Path
from stat import S_IMODE
from tempfile import TemporaryDirectory
import json

from elf_package import DEFAULT_PACKAGE, bridge, packaged_server, private_env, request


LEGACY = {"name": "Antimatter", "personality": ""}
DEFAULT = {
    "name": "Atoma",
    "personality": (
        "Work alongside the user as an energetic, practical engineering colleague. "
        "Turn requests into concrete next steps, follow through, and verify the result. "
        "Share meaningful progress and call out blockers early. State assumptions that affect "
        "the work, and respect the active permissions and required approvals."
    ),
}
BOUNDARY = "This identity does not change your available tools, permissions, or the role assigned to a specialist agent."
DEFAULT_IDENTITY = (
    'Your name is "Atoma". You are the user\'s main assistant in Antimatter.\n'
    "Use this default working style.\n" + DEFAULT["personality"] + "\n" + BOUNDARY
)


def state(assistant, *, show=False, completed=None):
    return {"assistant": assistant, "completedAt": completed, "showOnStartup": show}


def use_legacy_assistant(port):
    """Keep tests with deliberately tight context windows on the original wire format."""
    assert bridge(port, "setup:assistant", LEGACY)["assistant"] == LEGACY


def private_record(path, data):
    path.touch(mode=0o600, exist_ok=False)
    path.write_text(data if isinstance(data, str) else json.dumps(data, indent=2) + "\n\n", encoding="utf-8")


def fingerprint(path):
    info = path.stat()
    return info.st_ino, info.st_mtime_ns, path.read_bytes()


def assert_saved(path, assistant):
    assert not path.is_symlink() and S_IMODE(path.stat().st_mode) == 0o600
    assert json.loads(path.read_bytes())["assistant"] == assistant


def check_prompt(port, source, seen, case, identity, *, threadless=False):
    from local_chat import start_payload, wait_for_update

    brief = "Keep the supplied brief."
    payload = start_payload(source, "identity-" + case, case)
    if threadless:
        del payload["threadId"]
    payload["useTools"] = False
    payload["messages"].insert(0, {"id": "brief", "role": "system", "content": brief})
    turn = bridge(port, "chat:stream", payload)
    result = wait_for_update(port, turn, 0, lambda update: update["phase"] != "running")
    assert result["phase"] == "complete", result
    request, = seen[case]
    assert request["messages"] == [
        {"role": "system", "content": identity + "\n\n" + brief if identity else brief},
        {"role": "user", "content": case},
    ], request["messages"]


def fresh(bundle, root, profile, env):
    from chat_steering import Reply, fixture
    from local_chat import MODEL, add_source

    path = profile / "setup.json"
    cases = ("default", "custom", "restarted", "threadless", "plain", "generic")
    plans = {case: [Reply.ready("Answer.")] for case in cases}
    with fixture(plans) as (url, seen):
        with packaged_server(bundle, root, env) as port:
            # The marker must exist before any renderer or setup request.
            assert_saved(path, DEFAULT)
            assert bridge(port, "setup:get") == state(DEFAULT, show=True)
            source = add_source(port, url, MODEL)
            check_prompt(port, source, seen, "default", DEFAULT_IDENTITY)
            before = fingerprint(path)
            assert bridge(port, "setup:assistant", {}) == state(DEFAULT, show=True)
            assert fingerprint(path) == before
            for patch in (None, [], {"extra": True}, {"name": " "}, {"name": "one\ntwo"},
                          {"name": "a" * 61}, {"name": "🙂" * 31}, {"personality": False},
                          {"personality": "a" * 4001}, {"name": "Ada", "personality": "a\x07b"}):
                bridge(port, "setup:assistant", patch, status=422)
                assert fingerprint(path) == before, patch

            renamed = {**DEFAULT, "name": 'Nova "B"'}
            assert bridge(port, "setup:assistant", {"name": ' Nova "B" '}) == state(renamed, show=True)
            assert_saved(path, renamed)

        # A provider now exists, but an interrupted first run must still resume.
        with packaged_server(bundle, root, env) as port:
            assert bridge(port, "setup:get") == state(renamed, show=True)
            custom = {**renamed, "personality": "Ask questions.\nBe direct."}
            updated = bridge(port, "setup:assistant", {"personality": " Ask questions.\r\nBe direct. "})
            assert updated == state(custom, show=True)
            assert_saved(path, custom)
            custom_identity = (
                'Your name is "Nova \\"B\\"". You are the user\'s main assistant in Antimatter.\n'
                "The user has chosen this personality and working style for you:\nAsk questions.\nBe direct.\n" + BOUNDARY
            )
            check_prompt(port, source, seen, "custom", custom_identity)
            done = bridge(port, "setup:complete")
            assert done["completedAt"] > 0 and done == state(custom, completed=done["completedAt"])
            assert bridge(port, "setup:complete") == done
            completed_record = fingerprint(path)

        with packaged_server(bundle, root, env) as port:
            assert bridge(port, "setup:get") == done
            check_prompt(port, source, seen, "restarted", custom_identity)
            # Interactive workbench requests can arrive before a thread is saved.
            check_prompt(port, source, seen, "threadless", custom_identity, threadless=True)
            assert fingerprint(path) == completed_record
            plain = {"name": "Atoma", "personality": ""}
            assert bridge(port, "setup:assistant", plain) == state(plain, completed=done["completedAt"])
            check_prompt(port, source, seen, "plain", (
                'Your name is "Atoma". You are the user\'s main assistant in Antimatter.\n' + BOUNDARY
            ))
            use_legacy_assistant(port)
            check_prompt(port, source, seen, "generic", "")


def sessionless(bundle, root, profile, env):
    path = profile / "setup.json"
    with packaged_server(bundle, root, env, sessionless=True, startup_timeout=120) as port:
        # Readiness itself already requested /healthz.
        assert not path.exists()
        assert request(port, "GET", "/healthz")[0] == 200
        assert not path.exists()
        assert request(port, "GET", "/")[0] == 200
        assert_saved(path, DEFAULT)
        saved = fingerprint(path)
        assert bridge(port, "setup:get") == state(DEFAULT, show=True)
        assert fingerprint(path) == saved


def existing(bundle, root, profile, env):
    path = profile / "setup.json"
    private_record(profile / "user.json", {"name": "Existing"})
    with packaged_server(bundle, root, env) as port:
        assert bridge(port, "setup:get") == state(LEGACY)
        assert not path.exists() and not path.is_symlink()
        changed = {**LEGACY, "name": "Ada"}
        assert bridge(port, "setup:assistant", {"name": "Ada"}) == state(changed)
        assert bridge(port, "setup:get") == state(changed)
        assert_saved(path, changed)
        path.unlink()

        custom = {"name": "Nova", "personality": "Ask good questions.\nBe direct."}
        interrupted = {"version": 1, "assistant": custom, "completedAt": None}
        records = [
            (state(LEGACY, completed=1234), state(LEGACY, completed=1234)),
            (state(custom, show=True), state(custom, show=True)),
            (state(custom), state(custom)),
            (interrupted, state(custom, show=True)),
            ({"version": 1, "assistant": custom}, state(custom)),
            ({**interrupted, "completedAt": 0}, state(custom)),
            ({**interrupted, "existingInstallation": True}, state(custom)),
        ]
        for assistant in (LEGACY, custom, {"name": "Atoma", "personality": ""}, {"name": "Ada"},
                          {"personality": "Ask first."}, {}):
            records.append(({"version": 1, "assistant": assistant, "completedAt": 1234},
                            state({**LEGACY, **assistant}, completed=1234)))
        for record, expected in records:
            private_record(path, record)
            before = fingerprint(path)
            assert bridge(port, "setup:get") == expected, record
            assert fingerprint(path) == before, record
            path.unlink()


def invalid(bundle, root, profile, env):
    path = profile / "setup.json"
    private_record(path, "not json")
    before = fingerprint(path)
    with packaged_server(bundle, root, env) as port:
        assert bridge(port, "setup:get") == state(LEGACY)
        assert fingerprint(path) == before
        path.unlink()
        valid = {"version": 1, "assistant": {"name": "Never imported"}, "completedAt": None}
        # Valid JSON plus whitespace distinguishes an oversize file from a parse error.
        for record in ("[]", {"version": 1}, {**valid, "version": 99}, {**valid, "assistant": {"name": ""}},
                       {**valid, "assistant": {"name": "Ada", "enabled": True}}, json.dumps(valid) + " " * 40000):
            private_record(path, record)
            before = fingerprint(path)
            assert bridge(port, "setup:get") == state(LEGACY), type(record)
            assert fingerprint(path) == before
            path.unlink()

        outside = root / "outside.json"
        private_record(outside, valid)
        before = fingerprint(outside)
        path.symlink_to(outside)
        assert bridge(port, "setup:get") == state(LEGACY)
        bridge(port, "setup:assistant", {"name": "Ada"}, status=422)
        bridge(port, "setup:complete", status=422)
        assert bridge(port, "setup:get") == state(LEGACY)
        assert path.is_symlink() and fingerprint(outside) == before
        outside.unlink()
        assert bridge(port, "setup:get") == state(LEGACY)
        assert path.is_symlink() and not outside.exists()


def main():
    groups = {"fresh": fresh, "existing": existing, "invalid": invalid, "sessionless": sessionless}
    parser = ArgumentParser(description=__doc__)
    parser.add_argument("--package", type=Path, default=DEFAULT_PACKAGE)
    parser.add_argument("--group", choices=groups)
    args = parser.parse_args()
    for name, check in groups.items():
        if args.group and args.group != name:
            continue
        with TemporaryDirectory(prefix="antimatter-assistant-" + name + "-") as temp:
            root = Path(temp)
            profile = root / "profile"
            profile.mkdir(mode=0o700)
            env = private_env(root / "runtime") | {"ANTIMATTER_STATE_DIR": str(profile)}
            check(args.package.resolve(), root, profile, env)
            print(f"Assistant setup {name} passed", flush=True)


if __name__ == "__main__":
    main()
