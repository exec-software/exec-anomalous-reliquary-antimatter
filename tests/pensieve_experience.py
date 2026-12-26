"""Verify the owned Pensieve preference and bounded local bridge."""

from argparse import ArgumentParser
from concurrent.futures import ThreadPoolExecutor
from hashlib import sha256
from pathlib import Path
from tempfile import TemporaryDirectory
import json

from chat_agent_reply import Turn as DesktopTurn
from desktop_window_actions import until
from elf_package import bridge, packaged_server, private_env
from image_preview import choose
from memory_tools import MODEL, Turn, add_source, call, names, provider, tool_results
from movie_media import private_dir, put_private
from movie_workbench import OWNER
from workspace_bridge import create_threads


BRIDGE = '''
from argparse import ArgumentParser
from pathlib import Path
import json
import os
import sys
import time

paths = ArgumentParser()
paths.add_argument("--store", type=Path, required=True)
paths.add_argument("--curriculum", type=Path, required=True)
args = paths.parse_args()
assert args.store.is_absolute() and args.store.is_file()
assert "PRIVATE_FIXTURE_VARIABLE" not in os.environ
request = json.load(sys.stdin)
root = Path(__file__).resolve().parent.parent
corpus = json.loads(args.curriculum.read_text())
if request["op"] == "recall":
    assert set(request) == {"op", "session", "cue", "language", "budget_chars"}
    assert request["language"] == "matrix" and request["budget_chars"] == 10000
    (root / "recall-started").write_text(str(args.store))
    if request["cue"] == "pending disable":
        until = time.monotonic() + 10
        while time.monotonic() < until:
            time.sleep(.05)
    print(json.dumps({"ok": True, "result": {
        "curriculumId": corpus["id"], "text": "UNTRUSTED-FORMATTED-CONTENT",
        "items": [{"source": "curriculum", "language": "matrix", "text": "EXPERIENCE-" + args.store.parent.name[:12]}],
    }}))
    sys.exit(0)
assert request == {"op": "status"}
project = args.store.parent.name
if project != "validation":
    (root / ("status-" + project)).touch()
    while (root / ("hold-status-" + project)).exists():
        time.sleep(.03)
    base = int(project[:2], 16)
    print(json.dumps({"ok": True, "result": {
        "corpus": {"id": corpus["id"], "entryCount": len(corpus["entries"])},
        "events": base, "experiences": base + 1, "repairs": base + 2,
        "privateFixtureField": "SENSITIVE-STAT-DETAIL",
    }}))
    sys.exit(0)
(root / "bridge-started").write_text(str(args.store))
if (root / "hold").exists():
    until = time.monotonic() + 10
    while not (root / "release").exists() and time.monotonic() < until:
        time.sleep(.03)
if (root / "fail").exists():
    print("PRIVATE-FIXTURE-STDERR", file=sys.stderr)
    sys.exit(3)
print(json.dumps({"ok": True, "result": {"corpus": {
    "id": corpus["id"], "entryCount": len(corpus["entries"]),
}}}))
'''


def verify(package, room):
    profile = private_dir(room / "profile")
    exchange = private_dir(room / "window")
    put_private(exchange / "window-authority", OWNER.encode())
    runtime = private_dir(room / "runtime")
    module = private_dir(runtime / "pensieve")
    put_private(module / "__init__.py", b"")
    put_private(module / "bridge.py", BRIDGE.encode())
    curriculum = runtime / "curriculum.json"
    corpus = {"schema_version": 1, "id": "fixture-corpus", "entries": [{"language": "matrix"}],
              "sdk": {"source_revision": "fixture-revision"}}
    put_private(curriculum, json.dumps(corpus).encode())
    environment = private_env(room / "environment") | {
        "ANTIMATTER_STATE_DIR": str(profile), "ANTIMATTER_FOLDER_EXCHANGE": str(exchange),
        "PRIVATE_FIXTURE_VARIABLE": "must not reach the bridge",
    }
    with packaged_server(package, room, environment, use_fixture_exchange=True) as port:
        bridge(port, "pensieve:getState", status=403)
        before = bridge(port, "pensieve:getState", OWNER)
        assert before["status"] == "disabled" and not before["available"] and before["corpus"] is None, before
        bridge(port, "pensieve:setEnabled", OWNER, True, status=422)
        assert not (profile / "pensieve").exists()

    environment["ANTIMATTER_PENSIEVE_RUNTIME"] = str(runtime)
    setting = profile / "pensieve/settings.json"
    leaf = runtime / "bridge-started"
    with packaged_server(package, room, environment, use_fixture_exchange=True) as port:
        state = lambda: bridge(port, "pensieve:getState", OWNER)
        toggle = lambda enabled, **kwargs: bridge(port, "pensieve:setEnabled", OWNER, enabled, **kwargs)
        installed = state()
        assert installed["available"] and not installed["enabled"] and installed["status"] == "disabled", installed
        assert installed["corpus"] == {"id": "fixture-corpus", "entryCount": 1, "languages": ["matrix"],
                                       "sdkVersion": "fixture-revision"}, installed
        assert not leaf.exists() and not setting.exists()
        bridge(port, "pensieve:setEnabled", "not the owner", True, status=403)
        bridge(port, "pensieve:setEnabled", OWNER, "yes", status=400)

        (runtime / "fail").touch()
        failure = toggle(True, status=422)
        assert "PRIVATE-FIXTURE-STDERR" not in json.dumps(failure) + json.dumps(state())
        assert not setting.exists() and state()["status"] == "error"
        (runtime / "fail").unlink()
        leaf.unlink()
        assert toggle(True)["status"] == "ready"
        store = Path(leaf.read_text())
        assert store == profile / "pensieve/projects/validation/memory.pensieve" and store.is_file()
        assert json.loads(setting.read_text()) == {"version": 1, "enabled": True}

    with packaged_server(package, room, environment, use_fixture_exchange=True) as port:
        state = lambda: bridge(port, "pensieve:getState", OWNER)
        assert state()["status"] == "enabled" and state()["enabled"]
        leaf.unlink()
        (runtime / "hold").touch()
        with ThreadPoolExecutor(max_workers=1) as operation:
            result = operation.submit(bridge, port, "pensieve:setEnabled", OWNER, True, status=422)
            until(leaf.exists, "private bridge entered the held recheck")
            assert state()["status"] == "checking"
            assert bridge(port, "pensieve:setEnabled", OWNER, False)["status"] == "disabled"
            result.result(timeout=8)
        assert state()["status"] == "disabled" and not state()["enabled"] and store.is_file()
        assert json.loads(setting.read_text()) == {"version": 1, "enabled": False}

        leaf.unlink()
        with ThreadPoolExecutor(max_workers=1) as operation:
            result = operation.submit(bridge, port, "pensieve:setEnabled", OWNER, True, status=422)
            until(leaf.exists, "bridge read the old corpus before a host update")
            curriculum.write_text(json.dumps(corpus | {"id": "other-corpus"}))
            (runtime / "release").touch()
            result.result(timeout=8)
        assert not state()["enabled"] and state()["corpus"]["id"] == "other-corpus"
        assert json.loads(setting.read_text()) == {"version": 1, "enabled": False}

    (runtime / "hold").unlink()
    corpus["id"] = "other-corpus"
    first = private_dir(room / "first project")
    other = private_dir(room / "other project")
    scenes = {
        "off": [], "two": [[call("two", "pensieve_recall", cue="recursive types")]],
        "one": [[call("one", "pensieve_recall", cue="recursive types")]],
        "unconfirmed": [[call("unconfirmed", "pensieve_recall", cue="recursive types")]],
        "outside": [[call("outside", "pensieve_recall", cue="recursive types")]],
        "pending": [[call("pending", "pensieve_recall", cue="pending disable")]],
        "stats-one": [], "stats-two": [], "stats-public": [], "stats-unconfirmed": [],
    }
    with provider(scenes) as (endpoint, requests), packaged_server(package, room, environment, use_fixture_exchange=True) as port:
        create_threads(port, "primary", "other", "unconfirmed")
        choose(port, exchange, "primary", first)
        choose(port, exchange, "other", other)
        source = add_source(port, endpoint, MODEL)
        Turn(port, source, "off", owner=OWNER).finish()
        assert "pensieve_recall" not in names(requests["off"][0])
        assert bridge(port, "pensieve:setEnabled", OWNER, True)["enabled"]
        markers = ["EXPERIENCE-" + sha256(str(directory).encode()).hexdigest()[:12] for directory in (first, other)]
        for index, (case, thread) in enumerate((("one", "primary"), ("two", "other"))):
            turn = Turn(port, source, case, owner=OWNER, thread=thread, mode="read")
            turn.finish()
            assert "pensieve_recall" in names(requests[case][0])
            observed, = [item["content"] for item in tool_results(requests[case][-1])]
            assert markers[index] in observed and markers[1 - index] not in observed
            assert "UNTRUSTED-FORMATTED-CONTENT" not in observed
            assert not any(marker in json.dumps(requests[case][0]) for marker in markers)
            done, = [item for item in turn.activities() if item["toolName"] == "pensieve_recall" and item["status"] == "done"]
            assert done["tier"] == "read"

        for case, owner, thread in (("unconfirmed", OWNER, "unconfirmed"), ("outside", None, "primary")):
            Turn(port, source, case, owner=owner, thread=thread).finish()
            assert "pensieve_recall" not in names(requests[case][0])
            assert "EXPERIENCE-" not in json.dumps(requests[case][-1])

        assert bridge(port, "chat:renderer-ready", OWNER, "page-agent")
        def stats():
            return bridge(port, "pensieve:getState", OWNER)
        assert stats()["statistics"] is None
        DesktopTurn(port, source, "stats-public", "primary", "stats-public", trusted=False).finish()
        DesktopTurn(port, source, "stats-unconfirmed", "unconfirmed", "stats-unconfirmed").finish()
        assert not list(runtime.glob("status-*"))
        project_ids = [sha256(str(folder).encode()).hexdigest() for folder in (first, other)]
        hold = runtime / ("hold-status-" + project_ids[0])
        hold.touch()
        try:
            first_turn = DesktopTurn(port, source, "stats-one", "primary", "stats-one")
            until((runtime / ("status-" + project_ids[0])).exists, "first confirmed project has a held status")
            second_turn = DesktopTurn(port, source, "stats-two", "other", "stats-two")
            second_turn.finish()
            until(lambda: stats()["projectId"] == project_ids[1], "only the newer project status is accepted")
            first_turn.finish()
        finally:
            hold.unlink()
        base = int(project_ids[1][:2], 16)
        ready = stats()
        assert ready["projectId"] == project_ids[1] and ready["statistics"] == {
            "events": base, "experiences": base + 1, "repairs": base + 2,
        }, ready
        assert "SENSITIVE-STAT-DETAIL" not in json.dumps(ready)

        observed = runtime / "recall-started"
        observed.unlink()
        turn = Turn(port, source, "pending", owner=OWNER)
        until(observed.exists, "the owned Chat began its held project recall")
        disabled = bridge(port, "pensieve:setEnabled", OWNER, False)
        assert not disabled["enabled"] and disabled["projectId"] is None and disabled["statistics"] is None
        turn.finish()
        assert "EXPERIENCE-" not in json.dumps(requests["pending"][-1])
        assert "pensieve_recall" not in names(requests["pending"][-1])


def verify_large_curriculum(package, room):
    profile = private_dir(room / "profile")
    exchange = private_dir(room / "window")
    put_private(exchange / "window-authority", OWNER.encode())
    runtime = private_dir(room / "runtime")
    module = private_dir(runtime / "pensieve")
    put_private(module / "__init__.py", b"")
    put_private(module / "bridge.py", BRIDGE.encode())
    curriculum = runtime / "curriculum.json"
    put_private(curriculum, b'{"schema_version":1,"id":"large-fixture","entries":[{"language":"ny","content":"')
    with curriculum.open("ab") as output:
        chunk = b"a" * 1048576
        for _ in range(34):
            output.write(chunk)
        output.write(b'"}],"sdk":{"source_revision":"large-sdk"}}')
    env = private_env(room / "environment") | {
        "ANTIMATTER_STATE_DIR": str(profile), "ANTIMATTER_FOLDER_EXCHANGE": str(exchange),
        "ANTIMATTER_PENSIEVE_RUNTIME": str(runtime),
    }
    with packaged_server(package, room, env, use_fixture_exchange=True) as port:
        installed = bridge(port, "pensieve:getState", OWNER, timeout=20)
        assert installed["available"] and installed["corpus"] == {
            "id": "large-fixture", "entryCount": 1, "languages": ["ny"], "sdkVersion": "large-sdk",
        }, installed
        enabled = bridge(port, "pensieve:setEnabled", OWNER, True, timeout=35)
        assert enabled["enabled"] and enabled["status"] == "ready", enabled
        with curriculum.open("r+b") as output:
            output.truncate(67108865)
        over_limit = bridge(port, "pensieve:getState", OWNER, timeout=20)
        assert not over_limit["available"] and over_limit["corpus"] is None, over_limit


if __name__ == "__main__":
    parser = ArgumentParser(description=__doc__)
    parser.add_argument("--package", type=Path, required=True)
    parser.add_argument("--large-curriculum", action="store_true")
    options = parser.parse_args()
    package = options.package.resolve(strict=True)
    with TemporaryDirectory(prefix="antimatter-private-pensieve-") as folder:
        if options.large_curriculum:
            verify_large_curriculum(package, Path(folder))
            print("Pensieve accepted a 34 MiB curriculum and rejected input above 64 MiB.")
        else:
            verify(package, Path(folder))
            print("Pensieve validated its private opt-in, bridge, curriculum, cancellation, and restart state.")
