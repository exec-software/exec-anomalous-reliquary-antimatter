#!/usr/bin/env python3
"""Exercise the packaged, revision-checked Audio model tools with owned WAV fixtures."""

import argparse
from functools import partial
import json
from pathlib import Path
import tempfile

from desktop_audio_portable import v55_fixture
from desktop_audio_timeline_limit import large_project
from desktop_audio_workbench import session
from elf_package import DEFAULT_PACKAGE, bridge, packaged_server, private_env
from local_chat import MODEL, add_source
from memory_tools import TOOLS, Turn, call, names, provider, tool_results
from movie_media import private_dir, put_private
from movie_workbench import OWNER
from workspace_bridge import create_threads


AUDIO_TOOLS = {"audio_editor_read", "audio_editor_edit", "audio_editor_history"}


def seed_audio(directory, document, audio):
    identity = document["id"]
    source_folder = private_dir(directory / ("assets-" + identity))
    for name, wav in audio.items():
        put_private(source_folder / name, wav)
    manifest = directory / (identity + ".json")
    packed = {"version": 1, "document": document, "undo": [], "redo": []}
    put_private(manifest, json.dumps(packed, separators=(",", ":")).encode())
    return manifest, source_folder


def run(bundle, room):
    profile = private_dir(room / "profile")
    directory = private_dir(profile / "audio-documents")
    _, portable, wavs = v55_fixture(room)
    initial = portable["document"]
    identity = initial["id"]
    asset, unused = [row["id"] for row in initial["assets"]]
    initial["privatePath"] = "/synthetic/profile/source-should-stay-private"
    initial["assets"][0]["extraPath"] = initial["privatePath"]
    original = initial["clips"][0]
    manifest, source_folder = seed_audio(directory, initial, wavs)

    large_room = room / "large-fixture"
    large_room.mkdir()
    large_document = json.loads(large_project(large_room).read_text())["document"]
    large_id = "large-audio-model-fixture"
    large_document["id"] = large_id
    large_manifest, _ = seed_audio(directory, large_document, wavs)
    assert large_manifest.stat().st_size > 1048576

    exchange = private_dir(room / "exchange")
    put_private(exchange / "window-authority", OWNER.encode())
    env = private_env(room / "runtime") | {
        "ANTIMATTER_STATE_DIR": str(profile), "ANTIMATTER_FOLDER_EXCHANGE": str(exchange),
    }
    alternate = "another-audio-session"
    scenarios = {
        "unselected": [],
        "without-authority": [[call("unauthorized", "audio_editor_read")]],
        "read": [[call("read", "audio_editor_read"), call("forced", "audio_editor_edit", expectedDocumentId=identity,
                                                      revision=7, edits=[{"op": "set-document", "tempo": 245}])]],
        "invalid-page": [[call("bad", "audio_editor_read", limit=33)]],
        "invalid-batch": [[call("bad", "audio_editor_edit", expectedDocumentId=identity, revision=7, edits=[
            {"op": "set-document", "title": "Must never be stored"},
            {"op": "split-clip", "clipId": original["id"], "at": .26, "newClipId": "new"},
        ])]],
        "no-document": [[call("bad", "audio_editor_history", revision=7, direction="undo")]],
        "unknown-tool": [[call("other", "audio_editor_generation_status")]],
    }

    def service():
        return packaged_server(bundle, room, env, use_fixture_exchange=True)

    def audio(port, name, *arguments):
        return bridge(port, "audio-editor:" + name, OWNER, *arguments, timeout=40)

    with provider(scenarios) as (url, requests), service() as port:
        source = add_source(port, url, MODEL)
        create_threads(port, "primary", "full")
        stored = bridge(port, "conversations:load")
        next(thread for thread in stored["threads"] if thread["id"] == "full")["accessMode"] = "full"
        bridge(port, "conversations:save", stored)
        audio(port, "create", alternate, session(alternate))
        unrelated = audio(port, "read", alternate)

        def perform(name, tool=None, *, thread="primary", mode="ask", approved=True):
            turn = Turn(port, source, name, owner=OWNER, thread=thread, mode=mode,
                        invoke_bridge=partial(bridge, timeout=40), wait_seconds=45)
            if tool:
                activity = turn.approval(tool)
                assert activity["serverName"] == "Audio" and activity["tier"] == "write"
                assert turn.invoke("tools:approve", activity["approvalId"], approved)
            turn.finish()
            return turn

        def mutate(name, revision, edits, doc_id=identity, **options):
            scenarios[name] = [[call(name, "audio_editor_edit", expectedDocumentId=doc_id, revision=revision, edits=edits)]]
            return perform(name, "audio_editor_edit" if options.get("mode") != "full" else None, **options)

        perform("unselected")
        assert names(requests["unselected"][0]) == TOOLS
        audio(port, "layout", {"documentId": identity})
        assistant = {"open": True, "width": 480, "height": 520, "x": 70, "y": 80}
        panels = audio(port, "layout", {"atoma": assistant, "open": {"audio-timeline": True}, "sizes": {"left": 280}})
        assert panels["documentId"] == identity and panels["atoma"] == assistant
        updated_panels = audio(port, "layout", {"sizes": {"right": 350}})
        assert updated_panels["sizes"] == {"left": 280, "right": 350}
        turn = Turn(port, source, "without-authority")
        turn.finish()
        assert names(requests["without-authority"][0]) == TOOLS
        assert turn.activities()[-1]["status"] == "denied"
        turn = perform("read", mode="read")
        assert names(requests["read"][0]) == {"recall", "audio_editor_read"}
        assert [row["status"] for row in turn.activities()] == ["running", "done", "denied"]
        report = json.loads(tool_results(requests["read"][-1])[0]["content"])
        assert report["document"]["id"] == identity and report["document"]["revision"] == 7
        assert report["document"]["clips"] == [original] and report["totalClipCount"] == 1 and report["nextOffset"] is None
        assert [row["id"] for row in report["document"]["assets"]] == [asset]
        assert "synthetic/profile" not in json.dumps(report)
        for rejected in ("invalid-page", "no-document", "unknown-tool"):
            assert perform(rejected).activities()[-1]["status"] == "failed"
        before = manifest.read_bytes()
        assert perform("invalid-batch", "audio_editor_edit").activities()[-1]["status"] == "failed"
        assert manifest.read_bytes() == before

        track = {"id": "voice", "name": "Voice", "color": "#AABBCC", "gain": 1, "pan": 0, "mute": False, "solo": False}
        edits = [{"op": "set-document", "title": "A joint edit", "tempo": 98},
                 {"op": "add-track", "track": track, "beforeId": "track-1"},
                 {"op": "reorder-track", "trackId": "voice", "beforeId": None},
                 {"op": "update-track", "trackId": "voice", "patch": {"gain": 1.5}},
                 {"op": "split-clip", "clipId": original["id"], "at": 1.25, "newClipId": "right"},
                 {"op": "duplicate-clip", "clipId": "right", "newClipId": "copy", "trackId": "voice"},
                 {"op": "update-clip", "clipId": "right", "patch": {"gain": .5}},
                 {"op": "add-clip", "clip": {**original, "id": "other", "start": 8, "trackId": "voice"}}]
        turn = mutate("batch", 7, edits)
        assert names(requests["batch"][0]) == TOOLS | AUDIO_TOOLS
        assert {event["content"] for event in turn.events if event["kind"] == "audio-changed"} == {identity}
        edited = audio(port, "read", identity)
        doc = edited["document"]
        assert doc["title"] == "A joint edit" and doc["tempo"] == 98 and doc["revision"] == 8 and edited["canUndo"]
        assert doc["tracks"][1] == track | {"color": "#aabbcc", "gain": 1.5}
        left, right, copied, extra = doc["clips"]
        assert left == original | {"duration": 1, "fadeOut": 0}
        assert right == original | {"id": "right", "start": 1.25, "duration": 2.5, "offset": 1.125, "fadeIn": 0, "gain": .5}
        assert copied["start"] == 3.75 and copied["trackId"] == "voice" and copied["name"].endswith(" copy") and extra["start"] == 8
        assert copied["gain"] == original["gain"]  # Duplicated before the later edit.
        assert mutate("stale", 7, [{"op": "set-document", "tempo": 252}]).activities()[-1]["status"] == "failed"
        assert audio(port, "read", identity) == edited
        assert mutate("declined", 8, [{"op": "remove-clip", "clipId": "right"}], approved=False).activities()[-1]["status"] == "denied"

        scenarios["undo"] = [[call("undo", "audio_editor_history", expectedDocumentId=identity, revision=8, direction="undo")]]
        perform("undo", "audio_editor_history")
        undo = audio(port, "read", identity)
        assert undo["document"]["clips"] == [original] and undo["document"]["revision"] == 9 and undo["canRedo"]
        scenarios["redo"] = [[call("redo", "audio_editor_history", expectedDocumentId=identity, revision=9, direction="redo")]]
        perform("redo", "audio_editor_history")
        assert audio(port, "read", identity)["document"]["clips"] == doc["clips"]
        disallowed = [{"op": "remove-asset", "assetId": asset}]
        assert mutate("remove-used", 10, disallowed).activities()[-1]["status"] == "failed"
        turn = mutate("cleanup", 10, [{"op": "remove-clip", "clipId": "right"}, {"op": "remove-track", "trackId": "voice"},
                                      {"op": "remove-asset", "assetId": unused}], thread="full", mode="full")
        assert [row["status"] for row in turn.activities()] == ["running", "done"]
        retained = audio(port, "read", identity)
        assert retained["document"]["clips"] == [left] and [row["id"] for row in retained["document"]["assets"]] == [asset]
        assert all((source_folder / name).read_bytes() == wav for name, wav in wavs.items())

        scenarios["switch"] = [[call("switch", "audio_editor_edit", expectedDocumentId=identity, revision=11,
                                     edits=[{"op": "set-document", "title": "Must never be stored"}])]]
        turn = Turn(port, source, "switch", owner=OWNER)
        approval = turn.approval("audio_editor_edit")
        audio(port, "layout", {"documentId": alternate})
        assert turn.invoke("tools:approve", approval["approvalId"], True)
        turn.finish()
        assert turn.activities()[-1]["status"] == "failed"
        assert "changed" in turn.activities()[-1]["result"]
        assert audio(port, "read", identity) == retained and audio(port, "read", alternate) == unrelated

        audio(port, "layout", {"documentId": large_id})
        scenarios["large-page"] = [[call("page", "audio_editor_read", offset=1000, limit=16)]]
        perform("large-page")
        page = json.loads(tool_results(requests["large-page"][-1])[-1]["content"])
        assert page["totalClipCount"] == 1024 and page["nextOffset"] == 1016 and len(page["document"]["clips"]) == 16
        turn = mutate("large-edit", 7, [{"op": "set-document", "tempo": 100}], doc_id=large_id)
        assert turn.activities()[-1]["status"] == "done"
        assert audio(port, "read", large_id)["document"]["tempo"] == 100

    with service() as port:
        assert audio(port, "read", identity) == retained and audio(port, "read", alternate) == unrelated
        restored = audio(port, "layout")
        assert restored["atoma"] == assistant and restored["documentId"] == large_id
        assert restored["open"] == {"audio-timeline": True} and restored["sizes"] == {"left": 280, "right": 350}


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--package", type=Path, default=DEFAULT_PACKAGE)
    options = parser.parse_args()
    with tempfile.TemporaryDirectory(prefix="antimatter-audio-model-tools-") as temporary:
        run(options.package.resolve(), Path(temporary))
    print("Audio model edits verified approval, all timeline operations, source bytes, shared undo, pagination, and large sessions.")
