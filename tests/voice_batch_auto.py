#!/usr/bin/env python3
"""Exercise bounded Auto detect Voice batches through the packaged owner bridge."""

from argparse import ArgumentParser
from base64 import b64encode
from io import BytesIO
import json
from pathlib import Path
from tempfile import TemporaryDirectory
import wave

from desktop_window_actions import reject, until
from elf_package import bridge, packaged_server, private_env
from movie_media import private_dir, put_private
from voice_chat_audio import ENCODED, MODEL, OWNER, REPLACEMENT, THREAD, WAV, add, configure, outcome, service
from workspace_bridge import create_threads


def maximum_wav():
    with BytesIO() as data:
        with wave.open(data, "wb") as audio:
            audio.setnchannels(1)
            audio.setsampwidth(2)
            audio.setframerate(16000)
            audio.writeframes(b"\x10\x00\xf0\xff" * 160000)
        return data.getvalue()


def verify(bundle, root):
    exchange = private_dir(root / "exchange")
    profile = private_dir(root / "profile")
    put_private(exchange / "window-authority", OWNER.encode())
    lease = exchange / "voice-window"
    put_private(lease, (OWNER + ":" + "fe" * 24).encode())
    env = private_env(root / "runtime") | {
        "ANTIMATTER_STATE_DIR": str(profile), "ANTIMATTER_FOLDER_EXCHANGE": str(exchange),
    }

    def set_phase(receipt, phase):
        put_private(exchange / "dictation-status", json.dumps({
            "id": receipt, "phase": phase, "error": "",
        }).encode())

    def open_capture(port, conversation):
        if conversation:
            opened = bridge(port, "dictation:conversation-begin", OWNER, THREAD, False, False, True)
        else:
            opened = bridge(port, "dictation:voice-begin", OWNER, THREAD, True)
        receipt = opened["recordingId"]
        opening = json.loads((exchange / "dictation-request").read_text())
        assert opening["action"] == "open-auto-voice" and opening["id"] == receipt
        assert opening.get("conversation", False) == conversation
        child = opening["token"]
        set_phase(receipt, "ready")
        reject(port, "dictation:submit", 422, child, ENCODED)
        reject(port, "dictation:arm", 403, OWNER)
        assert bridge(port, "dictation:arm", child) == {"phase": "waiting"}
        set_phase(receipt, "recording")
        return opened["sessionId"], receipt, child

    longest_clip = maximum_wav()
    encoded_longest = b64encode(longest_clip).decode()

    def wait_phase(port, receipt, *phases):
        def observed():
            result = bridge(port, "dictation:poll", OWNER, receipt)
            return result if result["phase"] in phases else None
        return until(observed, "the owner received a bounded batch result")

    with service() as (base, requests, choices), packaged_server(bundle, root, env, use_fixture_exchange=True) as port:
        create_threads(port, THREAD, "other-fixture")
        add(port, "local", base)
        configure(port, "local")
        reject(port, "dictation:voice-begin", 422, OWNER, THREAD, True)
        reject(port, "dictation:voice-begin", 400, OWNER, THREAD, "auto")
        for mode, field, path, transcript in (
            ("transcriptions", "transcription_status", "/v1/audio/transcriptions", "Legacy transcript"),
            ("chat-audio", "code", "/v1/chat/completions", "Synthétique 🎙️"),
        ):
            configure(port, "local", inputMode=mode)
            reject(port, "dictation:voice-begin", 422, OWNER, "other-fixture", True)
            before = len(requests)
            session, receipt, child = open_capture(port, mode == "transcriptions")
            reject(port, "dictation:submit", 403, OWNER, ENCODED)
            reject(port, "dictation:batch-continue", 403, REPLACEMENT, receipt)
            reject(port, "dictation:batch-continue", 422, OWNER, receipt)
            assert len(requests) == before
            choices["wav"] = longest_clip
            assert bridge(port, "dictation:submit", child, encoded_longest) == {"phase": "transcribing"}
            assert wait_phase(port, receipt, "segment-done") == {"phase": "segment-done", "text": transcript}
            assert bridge(port, "dictation:status", child) == {"phase": "transcribing"}
            reject(port, "dictation:submit", 422, child, ENCODED)
            assert "text" not in bridge(port, "dictation:poll", OWNER, receipt)
            assert requests[before:] == [("POST", path, None)]
            assert bridge(port, "dictation:batch-continue", OWNER, receipt)
            assert bridge(port, "dictation:status", child) == {"phase": "recording"}
            reject(port, "dictation:arm", 422, child)

            choices["wav"] = WAV
            choices[field] = 503
            assert bridge(port, "dictation:submit", child, ENCODED) == {"phase": "transcribing"}
            failure = wait_phase(port, receipt, "retry-audio")
            assert failure["error"] == "The saved Voice source returned HTTP 503."
            assert json.loads((exchange / "dictation-request").read_text())["action"] == "close"
            reject(port, "dictation:submit", 403, child, ENCODED)
            reject(port, "dictation:batch-continue", 422, OWNER, receipt)
            choices[field] = 200
            assert bridge(port, "dictation:poll", OWNER, receipt) == failure
            assert requests[before:] == [("POST", path, None)] * 2
            assert bridge(port, "dictation:voice-retry", OWNER, session, receipt) == receipt
            reject(port, "dictation:voice-retry", 422, OWNER, session, receipt)
            assert outcome(port, receipt) == transcript
            assert requests[before:] == [("POST", path, None)] * 3
            assert json.loads((exchange / "dictation-request").read_text())["action"] == "close"
            assert bridge(port, "dictation:voice-end", OWNER, session)

        before = len(requests)
        session, receipt, child = open_capture(port, False)
        for _ in range(12):
            assert bridge(port, "dictation:submit", child, ENCODED) == {"phase": "transcribing"}
            assert wait_phase(port, receipt, "segment-done")["phase"] == "segment-done"
            assert bridge(port, "dictation:batch-continue", OWNER, receipt)
        assert len(requests) == before + 12
        assert bridge(port, "dictation:voice-end", OWNER, session)
        reject(port, "dictation:submit", 403, child, ENCODED)

        session, receipt, child = open_capture(port, False)
        assert bridge(port, "dictation:submit", child, ENCODED) == {"phase": "transcribing"}
        wait_phase(port, receipt, "segment-done")
        lease.unlink()
        reject(port, "dictation:batch-continue", 422, OWNER, receipt)
        reject(port, "dictation:submit", 403, child, ENCODED)
        assert not bridge(port, "dictation:voice-active", OWNER, session)
        assert len(requests) == before + 13

        put_private(lease, (OWNER + ":" + "fd" * 24).encode())
        session, receipt, child = open_capture(port, True)
        put_private(profile / "voice-local.json", json.dumps({
            "sourceId": "local", "model": MODEL, "inputMode": "transcriptions",
        }).encode())
        until(lambda: json.loads((exchange / "dictation-request").read_text())["action"] == "close",
              "changing source closes the recorder without a new client request")
        assert not bridge(port, "dictation:voice-active", OWNER, session)
        reject(port, "dictation:status", 403, child)
        assert len(requests) == before + 13
        session, receipt, child = open_capture(port, True)
        set_phase(receipt, "closing")
        until(lambda: json.loads((exchange / "dictation-request").read_text())["action"] == "close",
              "closing the native window revokes the capture")
        assert bridge(port, "dictation:poll", OWNER, receipt) == {"phase": "cancelled"}
        reject(port, "dictation:submit", 403, child, ENCODED)
        assert bridge(port, "dictation:voice-active", OWNER, session)
        assert bridge(port, "dictation:voice-end", OWNER, session)
        session, receipt, child = open_capture(port, True)
        assert bridge(port, "dictation:stop-voice", child)
        reject(port, "dictation:status", 403, child)
        assert not bridge(port, "dictation:voice-active", OWNER, session)

    for folder in (profile, exchange):
        for item in folder.rglob("*"):
            if item.is_file():
                contents = item.read_bytes()
                assert WAV not in contents and ENCODED.encode() not in contents, item
                assert longest_clip not in contents and encoded_longest.encode() not in contents, item


if __name__ == "__main__":
    parser = ArgumentParser(description=__doc__)
    parser.add_argument("--package", type=Path, required=True)
    args = parser.parse_args()
    with TemporaryDirectory(prefix="antimatter-voice-batch-auto-") as temporary:
        verify(args.package.resolve(strict=True), Path(temporary))
    print("Packaged Auto detect verified both batch routes, manual arming, sequential clips, explicit retry, limits and revocation.")
