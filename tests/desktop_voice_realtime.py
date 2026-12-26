#!/usr/bin/env python3
"""Exercise live Voice using WebKit's mock microphone and a loopback ASR peer."""

import argparse
import json
import os
from pathlib import Path
import shutil
import subprocess
from tempfile import TemporaryDirectory
from threading import Event
from time import sleep

from desktop_about_window import windows_named, xprop
from desktop_client_chrome import geometry
from desktop_dictation import xdo
from desktop_snitch_records import activate, click, copy_contains
from desktop_window_actions import authority, until
from elf_package import DEFAULT_PACKAGE, bridge, launch, packaged_server, private_env, require_port_closed, unused_port
from voice_realtime import FIRST, MODEL, RESUMED, SECOND, SOURCE, THREAD, UNSOLICITED, add_realtime_source, create_conversation, realtime_fixture


def visible_text(text):
    try:
        return copy_contains(text)
    except subprocess.TimeoutExpired:
        return False


def delay_live_audio_reply(bundle, destination):
    # Real PCM still goes through the native bridge. Hold its successful reply like a slow response.
    delayed = Path(shutil.copytree(bundle, destination, symlinks=True))
    asset, = (delayed / "share/antimatter/renderer/assets").glob("dictation-*.js")
    prelude = '''
const realFetch = window.fetch.bind(window);
let delayedAcks = 0;
window.fetch = async (url, options) => {
  const reply = await realFetch(url, options);
  if (url === '/api/bridge' && typeof options?.body === 'string' && reply.ok) {
    const channel = JSON.parse(options.body).channel;
    if (channel !== 'dictation:live-audio' && channel !== 'dictation:live-audio-batch') return reply;
    const append = delayedAcks++;
    if (append < 4) return reply;
    await new Promise(resolve => setTimeout(resolve, 1250));
  }
  return reply;
};
'''
    asset.write_text(prelude + asset.read_text(encoding="utf-8"), encoding="utf-8")
    return delayed


def verify(bundle, manager_path, root, *, check_mute, titlebar_observer=None, avatar_controls=False,
           delayed_acks=False):
    display_keys = ("DISPLAY", "XAUTHORITY", "DBUS_SESSION_BUS_ADDRESS", "LD_LIBRARY_PATH", "XDG_DATA_DIRS")
    display = {key: os.environ[key] for key in display_keys if key in os.environ}
    env = private_env(root / "native") | display | {"ANTIMATTER_STATE_DIR": str(root / "profile"), "GDK_BACKEND": "x11",
                                                  "GIO_USE_VFS": "local", "GSETTINGS_BACKEND": "memory"}
    trigger = root / "request-titlebar-click"
    if titlebar_observer:
        trigger.write_text("")
        env |= {"LD_PRELOAD": str(titlebar_observer), "ANTIMATTER_TEST_TITLEBAR_TRIGGER": str(trigger)}
    clear_gate = Event()
    with realtime_fixture(clear_gate, late_phrase=not check_mute) as (endpoint, peers, allow_ready, allow_final):
        with packaged_server(bundle, root, env) as port:
            create_conversation(port)
            add_realtime_source(port, endpoint)
        with subprocess.Popen([manager_path], env=private_env(root / "manager") | display,
                              stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL) as manager:
            try:
                until(lambda: "window id" in xprop("-root", "_NET_SUPPORTING_WM_CHECK"), "X11 window manager")
                port = unused_port()
                with launch([bundle / "antimatter"], root, env | {"ANTIMATTER_PORT": str(port)}) as (app, log):
                    token = until(lambda: authority(Path(env["TMPDIR"])), "native main authority")
                    window = until(lambda: windows_named("Antimatter"), "native main window")[0]
                    until(lambda: bridge(port, "desktop:window-state", token).get("windowActions"), "native window ready")
                    activate(window)
                    until(lambda: visible_text("Live Voice fixture") or visible_text("Existing live draft"),
                          "saved conversation rendered")
                    bridge(port, "dictation:configure", token, {"sourceId": SOURCE, "model": MODEL})
                    if avatar_controls:
                        bridge(port, "avatar:update", {"enabled": True}, token)
                        until(lambda: bridge(port, "avatar:get", token)["visible"], "Avatar shown for native Voice")
                        avatar = until(lambda: windows_named("Antimatter avatar"), "Avatar native toolbar")[0]
                    x, y, width, height = geometry(window)
                    click(x + width - 163, y + height - 61)
                    until(lambda: visible_text("Start microphone"), "opened Voice from Chat")
                    click(x + 730, y + height - 233)
                    xdo("sleep", "0.2", "key", "Home", "Return")
                    def open_recording():
                        matches = windows_named("Live transcription")
                        if matches:
                            return matches[0]
                        if not peers:
                            if avatar_controls:
                                click(x + 443, y + height - 233)
                            else:
                                click(x + width - 180, y + height - 209)
                            sleep(0.45)

                    child = until(open_recording, "opened live recording child")
                    assert window in xprop("-id", child, "WM_TRANSIENT_FOR")
                    peer = until(lambda: peers and peers[0], "socket started from native Voice controls")
                    assert peer["configured"].wait(4)
                    activate(child)
                    until(lambda: visible_text("Connecting to the saved speech source"), "child still waits for session.updated")
                    exchange = next(Path(env["TMPDIR"]).glob("antimatter-elf.*/window-authority")).parent
                    cx, cy, _, _ = geometry(child)
                    click(cx + 76, cy + 132)
                    assert json.loads((exchange / "dictation-request").read_text())["action"] == "open-live-voice"
                    assert peer["bytes"] == 0
                    allow_ready.set()
                    allow_final.set()
                    until(lambda: visible_text("Ready to listen."), "native start enabled after the session acknowledgement")

                    def start_recording():
                        if json.loads((exchange / "dictation-request").read_text())["action"] == "arm":
                            return True
                        click(cx + 76, cy + 132)
                        sleep(0.23)

                    until(start_recording, "the native Start listening button arms the lease")
                    until(lambda: peer["chunks"] >= 3, "trusted user click started real WebKit mock PCM")
                    recording = json.loads((exchange / "dictation-status").read_text())["id"]
                    if check_mute:
                        def first_phrase_saved():
                            saved = bridge(port, "conversations:load")
                            draft = saved.get("drafts", {}).get(THREAD, {})
                            return FIRST in draft.get("text", "")

                        until(first_phrase_saved, "first live phrase saved before muting", timeout=25)
                        if avatar_controls:
                            ax, ay, _, _ = geometry(avatar)
                            # The owner publishes its current recorder only after the provider ack.
                            def mute_from_avatar():
                                if peer["clears"]:
                                    return True
                                click(ax + 37, ay + 184)
                                sleep(0.25)
                            until(mute_from_avatar, "Avatar muted the current native recorder")
                        else:
                            click(cx + 177, cy + 132)
                        until(lambda: peer["clears"] == 1, "Mute mic clears the remote audio buffer")
                        if not avatar_controls:
                            click(cx + 177, cy + 132)
                        assert json.loads((exchange / "dictation-status").read_text())["id"] == recording
                        clear_gate.set()
                        if avatar_controls:
                            activate(child)
                        until(lambda: visible_text("Microphone muted."), "clear acknowledgement enables Unmute")
                        sleep(0.65)
                        assert peer["chunks"] == peer["chunks_at_clear"]
                        if avatar_controls:
                            def resume_from_avatar():
                                if peer["chunks"] > peer["chunks_at_clear"]:
                                    return True
                                click(ax + 37, ay + 184)
                                sleep(0.25)
                            until(resume_from_avatar, "Avatar resumed the same native audio stream")
                        else:
                            click(cx + 177, cy + 132)
                        until(lambda: peer["chunks"] > peer["chunks_at_clear"], "Unmute resumes PCM")
                        assert json.loads((exchange / "dictation-status").read_text())["id"] == recording
                        if avatar_controls:
                            activate(child)
                        until(lambda: visible_text("Listening for speech…"), "original recorder still listening")
                        sleep(0.6)
                        if titlebar_observer:
                            assert bridge(port, "desktop:window-state", token)["customChrome"]
                            trigger.write_text("minimize")
                        else:
                            bridge(port, "desktop:window-action", "minimize", token)
                        until(lambda: not windows_named("Live transcription"), "minimizing the owner revokes native capture")
                        assert peer["closed"].wait(3)
                        if titlebar_observer:
                            until(lambda: bridge(port, "desktop:window-state", token)["minimized"], "titlebar minimized the owner")
                            frames = peer["chunks"]
                            sleep(.25)
                            assert peer["chunks"] == frames
                            assert json.loads((exchange / "dictation-status").read_text())["phase"] == "closed"
                        activate(window)
                        until(lambda: visible_text(RESUMED), "fresh speech after resuming enters the draft")
                        assert visible_text(FIRST)
                        assert not visible_text(UNSOLICITED)
                        assert len(peers) == 1 and not windows_named("Live transcription")
                    else:
                        try:
                            until(lambda: peer.get("sent_late"), "same native capture remains active beyond 23 seconds", timeout=29)
                        except AssertionError:
                            print({key: peer.get(key) for key in ("chunks", "bytes", "commits", "first_pcm", "last_pcm", "closed_at")})
                            print((exchange / "dictation-status").read_text())
                            visible = windows_named("Live transcription") or [window]
                            activate(visible[0])
                            click(cx + 200, cy + 62) if visible[0] == child else click(x + 700, y + 180)
                            copy_contains("")
                            clipboard = subprocess.check_output(["xsel", "--clipboard", "--output"], text=True, timeout=5)
                            print(clipboard[-1800:])
                            raise
                        assert peer["bytes"] > 700000 and peer["commits"] == 0
                        if delayed_acks:
                            assert 8000 < peer["largest_append"] <= 32000
                        assert json.loads((exchange / "dictation-status").read_text())["id"] == recording
                        assert json.loads((exchange / "dictation-status").read_text())["phase"] == "recording"
                        sleep(0.6)
                        click(cx + 261, cy + 132)
                        until(lambda: not windows_named("Live transcription"), "Stop Voice closes the longer recording")
                        activate(window)
                        until(lambda: visible_text(FIRST) and visible_text(SECOND), "both live finals are in the editable chat draft")
                        assert not visible_text(UNSOLICITED)
                        saved = bridge(port, "conversations:load")
                        assert not next(row for row in saved["threads"] if row["id"] == THREAD)["messages"]
                        assert peer["closed"].wait(3)
                        assert len(peers) == 1
                    if avatar_controls:
                        bridge(port, "avatar:update", {"enabled": False}, token)
                        until(lambda: not windows_named("Antimatter avatar"), "Avatar retired for the normal exit")
                    bridge(port, "desktop:window-action", "close", token)
                    assert app.wait(timeout=12) == 0
                    log.seek(0)
                    diagnostics = log.read()
                    assert b"GObject-CRITICAL" not in diagnostics
                    if titlebar_observer:
                        click_at = diagnostics.index(b"fixture app titlebar click")
                        closed_at = diagnostics.index(b"fixture recorder finalized", click_at)
                        minimize_at = diagnostics.index(b"fixture GTK owner minimize", click_at)
                        assert click_at < closed_at < minimize_at, diagnostics
                        assert b"fixture recorder capture setter" not in diagnostics[click_at:minimize_at]
                        for entry in diagnostics[click_at:minimize_at].splitlines():
                            if entry.startswith(b"fixture "):
                                print(entry.decode())
                        print("fixture GTK owner minimize")
                require_port_closed(port)
            finally:
                manager.terminate()
                manager.wait(timeout=5)


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--package", type=Path, default=DEFAULT_PACKAGE)
    parser.add_argument("--window-manager", type=Path, required=True)
    parser.add_argument("--titlebar-observer", type=lambda value: Path(value).resolve(strict=True),
                        help="Use a built tests/fixtures/native_voice_titlebar.c shared library during capture.")
    parser.add_argument("--avatar-controls", action="store_true", help="Exercise mute and resume from the native Avatar")
    parser.add_argument("--delayed-acks", action="store_true", help="Hold successful PCM acknowledgements in a private bundle copy.")
    options = parser.parse_args()
    if not os.environ.get("DISPLAY") or not os.environ.get("DBUS_SESSION_BUS_ADDRESS"):
        parser.error("Run in a private X11 display and session bus.")
    bundle = options.package.resolve(strict=True)
    symbols = subprocess.check_output(["readelf", "--dyn-syms", "-W", bundle / "lib/libnilwebview.so"], text=True)
    assert "nilwebview_fixture_uses_mock_capture" in symbols, "Only the separate mock provider may record in this fixture."
    for check_mute in ((True,) if options.titlebar_observer or options.avatar_controls else (False, True)):
        with TemporaryDirectory(prefix="antimatter-native-live-voice-") as directory:
            root = Path(directory)
            test_bundle = delay_live_audio_reply(bundle, root / "delayed") if options.delayed_acks else bundle
            verify(test_bundle, options.window_manager, root, check_mute=check_mute, delayed_acks=options.delayed_acks,
                   titlebar_observer=options.titlebar_observer, avatar_controls=options.avatar_controls)
    if options.titlebar_observer:
        print("The actual app titlebar minimized its owner and closed the live mock microphone window.")
    elif options.avatar_controls:
        print("Native Avatar muted and resumed the same hosted Voice recording and minimizing the owner revoked it.")
    elif options.delayed_acks:
        print("Native Voice caught up under delayed bridge replies, preserving the same recording and mute revocation.")
    else:
        print("Native mock Voice remained active beyond 23 seconds, stopped explicitly, and revoked capture when minimized.")
