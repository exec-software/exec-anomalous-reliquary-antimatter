#!/usr/bin/env python3
"""Dictate Auto detect speech with the native WebKit mock input on a private X11 desktop."""

from argparse import ArgumentParser
from contextlib import nullcontext
import json
import os
from pathlib import Path
import subprocess
from tempfile import TemporaryDirectory
from time import monotonic_ns

from chat_steering import Reply, contents, fixture
from desktop_about_window import windows_named, xprop
from desktop_client_chrome import geometry
from desktop_dictation import MODEL, THREAD, TRANSCRIPT, setup_profile, transcription_server
from desktop_snitch_records import activate, click, copy_contains
from desktop_window_actions import authority, until
from elf_package import bridge, launch, packaged_server, private_env, unused_port
from local_chat import MODEL as CHAT_MODEL, add_source
from movie_media import put_private

FIRST = f"{TRANSCRIPT} Utterance #1."
SECOND = f"{TRANSCRIPT} Utterance #2."
FIRST_REPLY = "First automatic Voice answer."
SECOND_REPLY = "Second automatic Voice answer."


def verify(bundle, manager_path, root, conversation, lease_renewal):
    symbols = subprocess.check_output(["readelf", "--dyn-syms", "-W", bundle / "lib/libnilwebview.so"], text=True)
    assert "nilwebview_fixture_uses_mock_capture" in symbols
    display = {key: os.environ[key] for key in ("DISPLAY", "XAUTHORITY", "DBUS_SESSION_BUS_ADDRESS",
                                               "LD_LIBRARY_PATH", "XDG_DATA_DIRS") if key in os.environ}
    assert {"DISPLAY", "XAUTHORITY", "DBUS_SESSION_BUS_ADDRESS"} <= display.keys()
    env = private_env(root / "native") | display | {
        "ANTIMATTER_STATE_DIR": str(root / "profile"), "GDK_BACKEND": "x11",
        "GIO_USE_VFS": "local", "GSETTINGS_BACKEND": "memory",
    }
    chat_fixture = fixture({FIRST: [Reply.ready(FIRST_REPLY), Reply.ready(SECOND_REPLY)]}) if conversation else nullcontext((None, {}))
    with transcription_server() as (input_url, recordings, release_transcript), chat_fixture as (chat_url, requests):
        if lease_renewal:
            release_transcript.set()
        setup_profile(bundle, root, env, input_url)
        if conversation:
            with packaged_server(bundle, root, env) as port:
                provider = add_source(port, chat_url, CHAT_MODEL)
                bridge(port, "model:set", provider["id"], CHAT_MODEL)
                bridge(port, "conversations:save", {"version": 1, "activeThreadId": THREAD, "threads": [{
                    "id": THREAD, "title": "Local dictation fixture", "createdAt": 1, "messages": [],
                    "providerId": provider["id"], "modelId": CHAT_MODEL,
                }], "drafts": {THREAD: {"text": "Existing draft", "attachments": []}}})
        manager = subprocess.Popen([manager_path], env=private_env(root / "manager") | display,
                                   stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
        try:
            until(lambda: "window id" in xprop("-root", "_NET_SUPPORTING_WM_CHECK"), "private window manager")
            port = unused_port()
            with launch([bundle / "antimatter"], root, env | {"ANTIMATTER_PORT": str(port)}) as (app, _):
                owner = until(lambda: authority(Path(env["TMPDIR"])), "native main window authority")
                main = until(lambda: windows_named("Antimatter"), "native Chat window")[0]
                until(lambda: bridge(port, "desktop:window-state", owner).get("windowActions"), "native window ready")
                activate(main)
                until(lambda: copy_contains("Local dictation fixture"), "saved conversation visible")
                bridge(port, "dictation:configure", owner, {"sourceId": MODEL, "model": MODEL, "inputMode": "transcriptions"})
                x, y, width, height = geometry(main)
                click(x + width - 163, y + height - 61)
                until(lambda: copy_contains("Start microphone"), "Voice panel rendered")
                if conversation:
                    click(x + 443, y + height - 238)
                else:
                    click(x + width - 154, y + height - 202)
                child = until(lambda: windows_named("Auto detect Voice"), "owned Auto detect child")[0]
                assert main in xprop("-id", child, "WM_TRANSIENT_FOR")
                activate(child)
                until(lambda: copy_contains("Start listening"), "native Start listening gesture available")
                assert not recordings
                cx, cy, _, _ = geometry(child)
                click(cx + 78, cy + 132)
                until(lambda: copy_contains("Listening for speech") or copy_contains("Speech detected"), "mock microphone started")
                if lease_renewal:
                    exchange = next(Path(env["TMPDIR"]).glob("antimatter-elf.*/window-authority")).parent

                    def recorder_status():
                        return json.loads((exchange / "dictation-status").read_text())

                    initial = until(lambda: recorder_status().get("renewableUntil"), "provider armed a renewable lease")
                    receipt = recorder_status()["id"]

                    def renewed():
                        row = recorder_status()
                        return row["id"] == receipt and row.get("renewedRequest", 0) > 0 and row.get("renewableUntil", 0) > initial

                    until(renewed, "native host acknowledged a same-recording extension", timeout=300)
                    until(lambda: monotonic_ns() // 1_000_000 > initial,
                          "original unrenewed deadline passed", timeout=45)
                    before = len(recordings)
                    until(lambda: len(recordings) > before, "fresh mock audio after the first deadline", timeout=45)
                    assert windows_named("Auto detect Voice") == [child]
                    assert recorder_status()["id"] == receipt
                    put_private(root / "profile" / "voice-local.json", json.dumps({
                        "sourceId": MODEL, "model": "changed-private-model", "inputMode": "transcriptions",
                    }).encode())
                    until(lambda: not windows_named("Auto detect Voice"), "changing the saved model revoked the renewed recorder")
                    assert app.poll() is None
                    return

                def snapshot():
                    return bridge(port, "conversations:load")

                def delivered(words, reply):
                    state = snapshot()
                    if conversation:
                        messages = state["threads"][0]["messages"]
                        return any(message["content"] == reply for message in messages)
                    return words in state["drafts"][THREAD]["text"]

                until(lambda: delivered(FIRST, FIRST_REPLY), "first native segment reached the selected destination", timeout=45)
                assert windows_named("Auto detect Voice") == [child]
                until(lambda: delivered(SECOND, SECOND_REPLY), "same recorder resumed for the second native segment", timeout=45)
                assert len(recordings) == 2
                assert windows_named("Auto detect Voice") == [child]
                activate(child)
                click(cx + 205, cy + 132)
                until(lambda: not windows_named("Auto detect Voice"), "Stop listening closed the native recorder")
                assert len(recordings) == 2
                state = snapshot()
                if conversation:
                    messages = state["threads"][0]["messages"]
                    assert [message["content"] for message in messages if message["role"] == "user"] == [FIRST, SECOND]
                    assert all(message["meta"]["inputSource"] == "voice" for message in messages if message["role"] == "user")
                    assert len(requests[FIRST]) == 2 and contents(requests[FIRST][-1]["messages"][-1]) == SECOND
                    assert state["drafts"][THREAD]["text"] == "Existing draft"
                else:
                    assert not state["threads"][0]["messages"]
                activate(main)
                click(x + 430, y + 54)
                until(lambda: copy_contains("Listening ended."), "the main Voice panel acknowledged Stop listening")
                assert app.poll() is None
        finally:
            manager.terminate()
            manager.wait(timeout=5)


if __name__ == "__main__":
    parser = ArgumentParser(description=__doc__)
    parser.add_argument("--package", type=Path, required=True)
    parser.add_argument("--window-manager", type=Path, required=True)
    scenario = parser.add_mutually_exclusive_group()
    scenario.add_argument("--conversation", action="store_true")
    scenario.add_argument("--lease-renewal", action="store_true", help="Exercise the full native microphone deadline")
    args = parser.parse_args()
    assert os.environ.get("DISPLAY", "").startswith(":") and os.environ.get("DBUS_SESSION_BUS_ADDRESS")
    with TemporaryDirectory(prefix="antimatter-voice-batch-auto-native-") as temporary:
        verify(args.package.resolve(strict=True), args.window_manager.resolve(strict=True), Path(temporary),
               args.conversation, args.lease_renewal)
    if args.lease_renewal:
        print("Native Auto detect captured beyond its first lease and revoked the original recorder on source change.")
    else:
        print("Native Auto detect opened after an explicit gesture and delivered two bounded clips in the same recorder.")
