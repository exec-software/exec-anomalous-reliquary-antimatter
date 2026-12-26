#!/usr/bin/env python3
"""Start Voice Conversation with the native mock microphone in an isolated desktop."""

from argparse import ArgumentParser
import os
from pathlib import Path
import subprocess
from tempfile import TemporaryDirectory

from chat_steering import Reply, contents, fixture
from desktop_about_window import windows_named, xprop
from desktop_client_chrome import geometry
from desktop_dictation import MODEL as INPUT, TRANSCRIPT, capture, transcription_server, xdo
from desktop_snitch_records import activate, click, copy_contains
from desktop_speech_output import MODEL as SPEECH, OLD, local_voice
from desktop_window_actions import authority, until
from elf_package import bridge, launch, packaged_server, private_env, require_port_closed, unused_port
from local_chat import MODEL, add_source


THREAD = "native-voice-conversation"
TITLE = "Native Voice Conversation fixture"
DRAFT = "An unfinished typed draft stays here."
FIRST = f"{TRANSCRIPT} Utterance #1."
SECOND = f"{TRANSCRIPT} Utterance #2."
THIRD = f"{TRANSCRIPT} Utterance #3."
OPENING = "The first Voice answer is ready."
ANSWER = "The reply incorporated the spoken guidance."
RETRIED_ANSWER = "The recovered words were sent once."


def verify(bundle, manager_path, root, recover_unsent=False):
    symbols = subprocess.check_output(["readelf", "--dyn-syms", "-W", bundle / "lib/libnilwebview.so"], text=True)
    assert "nilwebview_fixture_uses_mock_capture" in symbols
    display = {key: os.environ[key] for key in ("DISPLAY", "XAUTHORITY", "DBUS_SESSION_BUS_ADDRESS",
                                               "LD_LIBRARY_PATH", "XDG_DATA_DIRS") if key in os.environ}
    assert {"DISPLAY", "XAUTHORITY", "DBUS_SESSION_BUS_ADDRESS"} <= display.keys()
    alsa = root / "silent-alsa.conf"
    alsa.write_text("pcm.!default { type null }\n")
    env = private_env(root / "native") | display | {
        "ANTIMATTER_STATE_DIR": str(root / "profile"), "GDK_BACKEND": "x11",
        "ALSA_CONFIG_PATH": str(alsa), "PULSE_SERVER": f"unix:{root / 'unused-pulse'}",
        "GST_PLUGIN_FEATURE_RANK": "pulsesink:0,pipewiresink:0,alsasink:400",
        "GIO_USE_VFS": "local", "GSETTINGS_BACKEND": "memory",
    }
    partial = Reply(OPENING)
    replies = [partial, Reply.ready(ANSWER)]
    if recover_unsent:
        replies.append(Reply.ready(RETRIED_ANSWER))
    with (fixture({FIRST: replies}, hold_timeout=50 if recover_unsent else 20) as (chat, requests),
          transcription_server() as (input_url, recordings, release_transcript),
          local_voice() as (speech_url, _, spoken, _, _, unexpected)):
        with packaged_server(bundle, root, env) as port:
            bridge(port, "setup:complete")
            provider = add_source(port, chat, MODEL)
            for model, endpoint in ((INPUT, input_url), (SPEECH, speech_url)):
                bridge(port, "providers:add", {"id": model, "name": model, "kind": "openai-compatible",
                       "protocol": "openai-chat", "baseUrl": endpoint, "apiKey": "",
                       "models": [{"id": model, "name": model}]})
            bridge(port, "model:set", provider["id"], MODEL)
            bridge(port, "conversations:save", {
                "version": 1, "activeThreadId": THREAD, "threads": [{
                    "id": THREAD, "title": TITLE, "createdAt": 1, "providerId": provider["id"], "modelId": MODEL,
                    "messages": [{"id": "previous-reply", "role": "assistant", "content": OLD}],
                }], "drafts": {THREAD: {"text": DRAFT, "attachments": []}},
            })
        manager = subprocess.Popen([manager_path], env=private_env(root / "manager") | display,
                                   stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
        try:
            until(lambda: "window id" in xprop("-root", "_NET_SUPPORTING_WM_CHECK"), "private window manager")
            port = unused_port()
            with launch([bundle / "antimatter"], root, env | {"ANTIMATTER_PORT": str(port)}) as (app, _):
                owner = until(lambda: authority(Path(env["TMPDIR"])), "native main window authority")
                window = until(lambda: windows_named("Antimatter"), "native Chat window")[0]
                until(lambda: bridge(port, "desktop:window-state", owner).get("windowActions"), "native window ready")
                activate(window)
                until(lambda: copy_contains(TITLE), "saved Voice conversation visible")
                bridge(port, "dictation:conversation-begin", "f" * 48, THREAD, False, False, status=403)
                bridge(port, "dictation:configure", owner, {"sourceId": INPUT, "model": INPUT})
                bridge(port, "speech:configure", owner, {"sourceId": SPEECH, "model": SPEECH, "voice": "fixture-voice"})
                assert not recordings and not recorded_windows()
                bridge(port, "avatar:update", {"enabled": True}, owner)
                until(lambda: bridge(port, "avatar:get", owner)["visible"], "desktop Avatar is visible")
                avatar = until(lambda: windows_named("Antimatter avatar"), "native Avatar window")[0]
                bridge(port, "desktop:window-action", "minimize", owner)
                until(lambda: bridge(port, "desktop:window-state", owner)["minimized"], "main window minimized")
                ax, ay, _, _ = geometry(avatar)
                click(ax + 62, ay + 173)
                until(lambda: not bridge(port, "desktop:window-state", owner)["minimized"], "Avatar Voice restored Chat")
                activate(window)
                until(lambda: copy_contains("Start microphone"), "Avatar opened the Voice setup")
                assert copy_contains("Dictate a draft") and not recordings and not recorded_windows()
                x, y, _, height = geometry(window)
                click(x + 443, y + height - 233)
                child = until(recorded_windows, "native Conversation recording child")[0]
                assert window in xprop("-id", child, "WM_TRANSIENT_FOR")
                assert not recordings and not requests
                activate(child)
                until(lambda: copy_contains("Release to send your speech to this chat."), "recorder describes the chosen Voice destination")
                capture(child)
                until(lambda: len(requests.get(FIRST, [])) == 1, "one spoken turn reached the model")
                until(lambda: not recorded_windows(), "first recording retired")
                activate(window)
                until(lambda: copy_contains("Voice message sent.") and copy_contains(OPENING), "Voice session and reply are live")
                assert not partial.release.is_set() and len(recordings) == 1
                saved = bridge(port, "conversations:load")
                messages = saved["threads"][0]["messages"]
                assert messages[1]["content"] == FIRST and messages[1]["meta"]["inputSource"] == "voice"
                assert saved["drafts"][THREAD]["text"] == DRAFT
                run = messages[2]["id"]

                click(x + 450, y + height - 102)
                xdo("key", "shift+Tab", "shift+Tab", "shift+Tab", "shift+Tab", "shift+Tab", "space")
                child = until(recorded_windows, "same Voice session opened a second recording")[0]
                capture(child)
                until(lambda: len(recordings) == 2, "one guidance WAV received")
                until(lambda: not recorded_windows(), "second recording retired")
                activate(window)
                until(lambda: copy_contains("Voice guidance queued for this reply."), "native guidance queued")
                assert len(requests[FIRST]) == 1
                if recover_unsent:
                    click(x + 450, y + height - 102)
                    xdo("key", "shift+Tab", "shift+Tab", "shift+Tab", "shift+Tab", "shift+Tab", "space")
                    child = until(recorded_windows, "same Voice session opened a third recording")[0]
                    capture(child)
                    until(lambda: len(recordings) == 3 and not recorded_windows(), "third utterance transcribed")
                    release_transcript.set()
                    activate(window)
                    click(x + 700, y + 180)
                    until(lambda: copy_contains("Unsent transcript") and copy_contains("Retry sending") and
                          copy_contains("Keep as draft"), "unsent words and explicit recovery actions are visible")
                    assert bridge(port, "conversations:load")["drafts"][THREAD]["text"] == DRAFT
                partial.release.set()
                until(lambda: len(requests[FIRST]) == 2, "existing response continued with voice guidance")
                followup = requests[FIRST][1]["messages"]
                assert followup[-1]["role"] == "user" and contents(followup[-1]) == SECOND
                until(lambda: copy_contains(ANSWER), "same reply displays its continuation")
                until(lambda: any(ANSWER in sentence for sentence in spoken), "existing speech output spoke the reply")
                assert all(OLD not in sentence for sentence in spoken) and not unexpected
                def saved_guidance():
                    state = bridge(port, "conversations:load")
                    messages = state["threads"][0]["messages"]
                    assert [message["id"] for message in messages][2:] == [run]
                    guidance = messages[2].get("meta", {}).get("voiceGuidance", [])
                    return state if len(guidance) == 1 and guidance[0]["status"] == "delivered" and messages[2]["meta"].get("finishedAt") else None

                saved = until(saved_guidance, "one delivered voice guidance receipt in the saved reply")
                receipt, = saved["threads"][0]["messages"][2]["meta"]["voiceGuidance"]
                assert receipt["text"] == SECOND and receipt["contentOffset"] == len(OPENING)
                assert saved["drafts"][THREAD]["text"] == DRAFT
                if recover_unsent:
                    assert len(requests[FIRST]) == 2 and all(THIRD not in contents(row) for row in followup)
                    click(x + 430, y + height - 217)
                    until(lambda: len(requests[FIRST]) == 3, "Retry sending submitted the held words once")
                    retried = requests[FIRST][2]["messages"]
                    assert retried[-1]["role"] == "user" and contents(retried[-1]) == THIRD
                    until(lambda: copy_contains(RETRIED_ANSWER), "retry receives its own reply")
                    assert bridge(port, "conversations:load")["drafts"][THREAD]["text"] == DRAFT
                    assert not copy_contains("Unsent transcript")
                click(ax + 90, ay + 184)
                activate(window)
                click(x + 700, y + 180)
                until(lambda: copy_contains("Voice stopped."), "Avatar stopped the current Voice session")
                assert not recorded_windows()
                bridge(port, "avatar:update", {"enabled": False}, owner)
                until(lambda: not windows_named("Antimatter avatar"), "Avatar closed for normal application exit")
                assert bridge(port, "desktop:window-action", "close", owner)["platform"] == "linux"
                assert app.wait(timeout=12) == 0
            require_port_closed(port)
        finally:
            manager.terminate()
            manager.wait(timeout=5)


def recorded_windows():
    return windows_named("Hold to Talk")


if __name__ == "__main__":
    parser = ArgumentParser(description=__doc__)
    parser.add_argument("--package", required=True, type=Path)
    parser.add_argument("--window-manager", required=True, type=Path)
    parser.add_argument("--recover-unsent", action="store_true")
    args = parser.parse_args()
    with TemporaryDirectory(prefix="am-voice-conversation-") as folder:
        verify(args.package.resolve(strict=True), args.window_manager.resolve(strict=True), Path(folder), args.recover_unsent)
    print("Native Voice Conversation sent a spoken turn, guided the same reply, played speech and preserved the typed draft.")
