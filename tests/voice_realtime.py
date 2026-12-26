#!/usr/bin/env python3
"""Check main-owned realtime Voice against disposable loopback WebSocket peers."""

import argparse
from base64 import b64decode, b64encode
from contextlib import contextmanager
from hashlib import sha1
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
import json
from pathlib import Path
from ssl import SSLEOFError
from tempfile import TemporaryDirectory
from threading import Event, Thread
from time import monotonic, monotonic_ns, sleep
from urllib.parse import quote

from desktop_window_actions import until
from elf_package import DEFAULT_PACKAGE, bridge, packaged_server, private_env, request as package_request
from hosted_chat import tls_server

SOURCE = "fixture-streaming"
MODEL = "fixture voice/stream"
THREAD = "live-voice"
OWNER = "a" * 48
NOT_OWNED = "b" * 48
FIRST = "The first live phrase."
SECOND = "The phrase finalized on commit."
RESUMED = "Fresh speech after unmuting."
PARTIAL = "Current live hypothesis."
UNSOLICITED = "Unsolicited transcript must stay out of the draft."
SESSION_UPDATE = {"type": "session.update", "session": {
    "model": MODEL, "input_audio_format": "pcm16", "input_audio_transcription": {"model": MODEL},
    "turn_detection": {"type": "server_vad", "threshold": 0.01,
                       "silence_duration_ms": 500, "prefix_padding_ms": 250},
}}


def final(item, text):
    return {"type": "conversation.item.input_audio_transcription.completed", "item_id": item, "transcript": text}


@contextmanager
def realtime_fixture(clear_gate=None, *, late_phrase=False, certificates=None, api_key="", attempts=None, redirect=None, on_event=None):
    peers = []
    allow_ready = Event()
    allow_final = Event()
    failures = []
    api_prefix = "/private/v1" if certificates else "/v1"

    class Peer(BaseHTTPRequestHandler):
        def log_message(self, *_args):
            pass

        def model_list(self):
            data = json.dumps({"data": [{"id": MODEL, "modalities": {"audio": True}}]}).encode()
            self.send_response(200)
            self.send_header("Content-Type", "application/json")
            self.send_header("Content-Length", str(len(data)))
            self.end_headers()
            self.wfile.write(data)

        def send_event(self, value):
            data = json.dumps(value).encode()
            size = len(data)
            head = bytes((0x81, size)) if size < 126 else bytes((0x81, 126)) + size.to_bytes(2, "big")
            self.connection.sendall(head + data)

        def read_event(self):
            header = self.rfile.read(2)
            if not header:
                return None
            flags, marker = header
            assert flags == 0x81 and marker & 0x80
            size = marker & 0x7f
            if size in (126, 127):
                size = int.from_bytes(self.rfile.read(2 if size == 126 else 8), "big")
            assert 0 < size <= 65536
            mask = self.rfile.read(4)
            data = self.rfile.read(size)
            assert len(data) == size and len(mask) == 4
            return json.loads(bytes(byte ^ mask[index % 4] for index, byte in enumerate(data)))

        def serve_peer(self, stats):
            try:
                assert self.read_event() == SESSION_UPDATE
                stats["configured"].set()
                self.send_event(final("before-ready", UNSOLICITED))
                assert allow_ready.wait(30)
                self.send_event({"type": "session.updated"})
                self.send_event(final("before-audio", UNSOLICITED))
                while event := self.read_event():
                    if on_event is not None:
                        on_event(self, stats, event)
                        continue
                    if event["type"] == "input_audio_buffer.commit":
                        stats["commits"] += 1
                        self.send_event({"type": "input_audio_buffer.committed"})
                        assert allow_final.wait(8)
                        self.send_event(final("line-2", SECOND))
                        continue
                    if event["type"] == "input_audio_buffer.clear":
                        assert event == {"type": "input_audio_buffer.clear"}
                        stats["clears"] += 1
                        stats["chunks_at_clear"] = stats["chunks"]
                        self.send_event(final("line-2", UNSOLICITED))
                        if clear_gate is not None:
                            assert clear_gate.wait(8)
                        self.send_event({"type": "input_audio_buffer.cleared"})
                        continue
                    assert event["type"] == "input_audio_buffer.append"
                    pcm = b64decode(event["audio"], validate=True)
                    assert 0 < len(pcm) <= 32000 and len(pcm) % 2 == 0
                    assert b64encode(pcm).decode() == event["audio"]
                    stats["bytes"] += len(pcm)
                    stats["chunks"] += 1
                    stats["largest_append"] = max(stats.get("largest_append", 0), len(pcm))
                    if stats["chunks"] <= 3:
                        stats.setdefault("first_samples", []).append(int.from_bytes(pcm[:2], "little", signed=True))
                    observed = monotonic()
                    stats.setdefault("first_pcm", observed)
                    stats["last_pcm"] = observed
                    assert stats["bytes"] <= 300 * 32000
                    if stats.get("credential_echo"):
                        self.send_event({"type": "input_audio_buffer.speech_started", "item_id": "echo"})
                        self.send_event(final("echo", quote(api_key, safe="")))
                    elif stats.get("rolling"):
                        item = f"rolling-{stats['chunks']}"
                        self.send_event({"type": "input_audio_buffer.speech_started", "item_id": item})
                        self.send_event(final(item, item))
                        self.send_event(final(item, UNSOLICITED))
                        stats["emitted"] = stats["chunks"]
                    elif stats["clears"]:
                        if stats["chunks"] == stats["chunks_at_clear"] + 1:
                            self.send_event({"type": "input_audio_buffer.speech_started", "item_id": "line-2"})
                            self.send_event(final("line-2", UNSOLICITED))
                            self.send_event({"type": "input_audio_buffer.speech_started", "item_id": "resumed"})
                            self.send_event(final("resumed", RESUMED))
                    elif stats["chunks"] == 1:
                        self.send_event({"type": "input_audio_buffer.speech_started", "item_id": "*"})
                        self.send_event(final("unrelated-to-current-item", UNSOLICITED))
                        self.send_event({"type": "conversation.item.input_audio_transcription.delta",
                                         "item_id": "*", "delta": "First hypothesis."})
                    elif stats["chunks"] == 2:
                        self.send_event(final("*", FIRST))
                        self.send_event(final("*", UNSOLICITED))
                    elif stats["chunks"] == 3:
                        self.send_event(final("no-speech-start", UNSOLICITED))
                        self.send_event({"type": "input_audio_buffer.speech_started", "item_id": "line-2"})
                        self.send_event({"type": "conversation.item.input_audio_transcription.delta",
                                         "item_id": "line-2", "delta": PARTIAL})
                    elif late_phrase and observed - stats["first_pcm"] > 23 and not stats.get("sent_late"):
                        self.send_event({"type": "input_audio_buffer.speech_stopped", "item_id": "line-2"})
                        self.send_event(final("line-2", SECOND))
                        stats["sent_late"] = True
            except (BrokenPipeError, ConnectionResetError, SSLEOFError):
                pass
            except Exception as failure:
                failures.append(failure)
            finally:
                stats["closed_at"] = monotonic()
                stats["closed"].set()

        def do_GET(self):
            if self.path == api_prefix + "/models":
                self.model_list()
                return
            if attempts is not None:
                attempts.append(self.path.split("?", 1)[0])
            target = api_prefix + "/realtime?model=fixture%20voice%2Fstream"
            assert self.path == target + ("&api_key=" + quote(api_key, safe="") if api_key else "")
            assert self.headers.get("Authorization") == ("Bearer " + api_key if api_key else None)
            if redirect is not None and redirect.is_set():
                self.send_response(302)
                self.send_header("Location", "/unexpected-redirect")
                self.send_header("Content-Length", "0")
                self.end_headers()
                return
            assert self.headers.get("Upgrade", "").lower() == "websocket"
            nonce = self.headers["Sec-WebSocket-Key"]
            assert len(b64decode(nonce, validate=True)) == 16
            accept = b64encode(sha1((nonce + "258EAFA5-E914-47DA-95CA-C5AB0DC85B11").encode()).digest())
            self.connection.sendall(b"HTTP/1.1 101 Switching Protocols\r\nUpgrade: websocket\r\n"
                                    b"Connection: Upgrade\r\nSec-WebSocket-Accept: " + accept + b"\r\n\r\n")
            stats = {"configured": Event(), "closed": Event(), "bytes": 0, "chunks": 0, "commits": 0, "clears": 0}
            peers.append(stats)
            self.connection.settimeout(32)
            self.serve_peer(stats)

    if certificates is not None:
        with tls_server(certificates, Peer) as (port, _):
            try:
                yield f"https://localhost:{port}{api_prefix}", peers, allow_ready, allow_final
                assert not failures, failures
            finally:
                allow_ready.set()
                allow_final.set()
        return
    with ThreadingHTTPServer(("127.0.0.1", 0), Peer) as server:
        thread = Thread(target=server.serve_forever, daemon=True)
        thread.start()
        try:
            yield f"http://127.0.0.1:{server.server_port}/v1", peers, allow_ready, allow_final
            assert not failures, failures
        finally:
            allow_ready.set()
            allow_final.set()
            if clear_gate is not None:
                clear_gate.set()
            server.shutdown()
            thread.join(5)


def add_realtime_source(port, endpoint, api_key=""):
    bridge(port, "providers:add", {"id": SOURCE, "name": "Synthetic Voice", "kind": "openai-compatible",
                                  "protocol": "openai-chat", "baseUrl": endpoint, "apiKey": api_key,
                                  "models": [{"id": MODEL, "name": "Synthetic streaming model"}]})


def create_conversation(port):
    bridge(port, "setup:complete")
    bridge(port, "conversations:save", {"version": 1, "activeThreadId": THREAD,
                                      "drafts": {THREAD: {"text": "Existing live draft", "attachments": []}},
                                      "threads": [{"id": THREAD, "title": "Live Voice fixture",
                                                   "messages": [], "createdAt": 1}]})


def put_private(path, data, mode=0o600):
    pending = path.with_suffix(".pending")
    pending.write_text(data, encoding="utf8")
    pending.chmod(mode)
    pending.replace(path)


def progress(port, session, cursor=0):
    return bridge(port, "dictation:live-progress", OWNER, session["sessionId"], cursor)


def report_in_phase(port, session, phase):
    state = progress(port, session)
    return state if state and state["phase"] == phase else None


def record_phase(exchange, session, phase):
    put_private(exchange / "dictation-status", json.dumps({"id": session["recordingId"], "phase": phase, "error": ""}))


def verify(bundle, root):
    exchange = root / "exchange"
    exchange.mkdir(mode=0o700)
    put_private(exchange / "window-authority", OWNER)
    put_private(exchange / "voice-window", OWNER + ":" + "c" * 48)
    env = private_env(root / "private") | {"ANTIMATTER_FOLDER_EXCHANGE": str(exchange),
                                          "ANTIMATTER_STATE_DIR": str(root / "profile")}
    clear_gate = Event()
    with realtime_fixture(clear_gate) as (endpoint, peers, allow_ready, allow_final):
        with packaged_server(bundle, root, env, use_fixture_exchange=True) as port:
            create_conversation(port)
            add_realtime_source(port, endpoint)
            bridge(port, "dictation:configure", OWNER, {"sourceId": SOURCE, "model": MODEL})
            bridge(port, "dictation:live-begin", NOT_OWNED, THREAD, status=403)
            assert not peers
            session = bridge(port, "dictation:live-begin", OWNER, THREAD)
            assert "playbackChannel" not in session
            request = json.loads((exchange / "dictation-request").read_text())
            token = request["token"]
            assert request["id"] == session["recordingId"] and request["action"] == "open-live-voice"
            record_phase(exchange, session, "ready")
            peer = until(lambda: peers and peers[0], "synthetic realtime connection")
            assert peer["configured"].wait(3)
            bridge(port, "dictation:arm", token, status=422)
            bridge(port, "dictation:live-audio", OWNER, 0, "YQ==", status=403)
            bridge(port, "dictation:live-audio", token, 0, "YQ==", status=422)
            bridge(port, "dictation:live-mute", token, 0, status=422)
            assert json.loads((exchange / "dictation-request").read_text())["action"] == "open-live-voice"
            assert peer["bytes"] == 0
            allow_ready.set()
            until(lambda: report_in_phase(port, session, "ready"), "ready only after session.updated")
            bridge(port, "dictation:arm", token)
            record_phase(exchange, session, "recording")
            bridge(port, "dictation:live-audio", token, 0, "YQ==", status=422)
            bridge(port, "dictation:live-audio", token, 0, "SAB=", status=422)
            bridge(port, "dictation:live-audio", token, "0", "YQ==", status=400)
            pcm = b64encode(b"\x2a\x00" * 1600).decode()
            packets = [{"audio": b64encode(bytes((sample, 0)) * 1600).decode(), "audible": True}
                       for sample in (42, 43, 44)]
            bridge(port, "dictation:live-audio-batch", OWNER, 0, packets, status=403)
            bridge(port, "dictation:live-audio-batch", token, 1, packets, status=422)
            bridge(port, "dictation:live-audio-batch", token, 0, packets + packets, status=422)
            bridge(port, "dictation:live-audio-batch", token, 0,
                   [packets[0], {"audio": "YQ==", "audible": True}], status=422)
            assert peer["chunks"] == 0
            until(lambda: bridge(port, "dictation:live-audio-batch", token, 0, packets), "PCM queued atomically under backpressure")
            state = until(lambda: (
                result if (result := progress(port, session)) and result["partial"] == PARTIAL else None
            ), "partial result replaces the prior hypothesis")
            assert state["finals"] == [FIRST] and state["cursor"] == 1, state
            assert peer["first_samples"] == [42, 43, 44] and peer["bytes"] == 3 * 3200
            snapshot = root / "profile" / "conversations.json"
            contents = snapshot.read_text()
            inode = snapshot.stat().st_ino
            put_private(snapshot, contents)
            assert snapshot.stat().st_ino != inode and snapshot.read_text() == contents
            assert progress(port, session)["finals"] == [FIRST]
            bridge(port, "dictation:live-progress", NOT_OWNED, session["sessionId"], 0, status=403)
            bridge(port, "dictation:live-finish", token)
            until(lambda: peer["commits"] == 1, "final audio buffer committed")
            assert progress(port, session)["phase"] == "finishing"
            allow_final.set()
            completed = until(lambda: report_in_phase(port, session, "finished"), "commit acknowledgement and final transcript")
            assert completed["finals"] == [FIRST, SECOND], completed
            assert progress(port, session, 1)["finals"] == [SECOND]
            bridge(port, "dictation:live-progress", OWNER, session["sessionId"], 32, status=422)
            assert progress(port, session, 2)["finals"] == []
            assert progress(port, session, 0)["finals"] == []
            assert bridge(port, "dictation:voice-end", OWNER, session["sessionId"])
            assert peer["closed"].wait(3)

            allow_final.clear()
            replacement = bridge(port, "dictation:live-begin", OWNER, THREAD)
            replacement_child = json.loads((exchange / "dictation-request").read_text())["token"]
            assert not bridge(port, "dictation:voice-end", OWNER, session["sessionId"])
            bridge(port, "dictation:live-audio", token, 0, pcm, status=403)
            assert progress(port, session) is None
            until(lambda: report_in_phase(port, replacement, "ready"), "replacement ready")
            record_phase(exchange, replacement, "ready")
            bridge(port, "dictation:arm", replacement_child)
            record_phase(exchange, replacement, "recording")
            for _ in range(3):
                until(lambda: bridge(port, "dictation:live-audio", replacement_child, 0, pcm), "replacement PCM queued")
            until(lambda: (result := progress(port, replacement)) and result["partial"] == PARTIAL, "replacement has a pending utterance")
            bridge(port, "dictation:live-finish", replacement_child)
            until(lambda: peers[1]["commits"] == 1, "replacement waits for a final")
            assert bridge(port, "dictation:voice-end", OWNER, replacement["sessionId"])
            allow_final.set()
            assert peers[1]["closed"].wait(3)
            assert progress(port, replacement) is None

            restored = bridge(port, "dictation:live-begin", OWNER, THREAD)
            ready = until(lambda: report_in_phase(port, restored, "ready"), "fresh session ready")
            assert ready["finals"] == []
            put_private(exchange / "voice-window", OWNER + ":" + "d" * 48)
            until(lambda: progress(port, restored) is None, "hidden and restored window requires explicit Start")
            assert peers[2]["closed"].wait(3)

            paused = bridge(port, "dictation:live-begin", OWNER, THREAD)
            child = json.loads((exchange / "dictation-request").read_text())["token"]
            record_phase(exchange, paused, "ready")
            until(lambda: report_in_phase(port, paused, "ready"), "fresh scoped recording")
            assert bridge(port, "dictation:live-ready", child) == {"phase": "ready", "generation": 0}
            bridge(port, "dictation:arm", child)
            record_phase(exchange, paused, "recording")
            peer = peers[3]
            for _ in range(3):
                until(lambda: bridge(port, "dictation:live-audio", child, 0, pcm), "PCM before muting")
            until(lambda: progress(port, paused)["partial"] == PARTIAL, "old utterance is in progress")
            bridge(port, "dictation:live-mute", OWNER, 0, status=403)
            assert bridge(port, "dictation:live-mute", child, 0) == {"phase": "clear-pending", "generation": 1}
            until(lambda: peer["clears"] == 1, "v55 buffer clear over WebSocket")
            state = progress(port, paused)
            assert state["partial"] == "" and state["finals"] == [FIRST], state
            bridge(port, "dictation:live-resume", child, 1, status=422)
            bridge(port, "dictation:live-audio", child, 0, pcm, status=422)
            bridge(port, "dictation:live-audio", child, 1, pcm, status=422)
            assert peer["chunks"] == 3
            clear_gate.set()
            until(lambda: report_in_phase(port, paused, "muted"), "clear acknowledgement settles mute")
            bridge(port, "dictation:live-resume", child, 0, status=422)
            assert bridge(port, "dictation:live-resume", child, 1) == {"phase": "streaming", "generation": 1}
            bridge(port, "dictation:live-mute", child, 0, status=422)
            bridge(port, "dictation:live-audio", child, 0, pcm, status=422)
            until(lambda: bridge(port, "dictation:live-audio", child, 1, pcm), "PCM after explicit resume")
            until(lambda: (report := progress(port, paused)) and report["finals"] == [FIRST, RESUMED],
                  "only fresh utterances after resuming")
            assert bridge(port, "dictation:live-mute", child, 1)["generation"] == 2
            until(lambda: report_in_phase(port, paused, "muted"), "muted twice")
            bridge(port, "dictation:live-finish", child)
            done = until(lambda: report_in_phase(port, paused, "finished"), "finish while muted")
            assert done["finals"] == [FIRST, RESUMED] and peer["commits"] == 0
            assert peer["closed"].wait(3)
            assert bridge(port, "dictation:voice-end", OWNER, paused["sessionId"])

            clear_gate.clear()
            stalled = bridge(port, "dictation:live-begin", OWNER, THREAD)
            child = json.loads((exchange / "dictation-request").read_text())["token"]
            record_phase(exchange, stalled, "ready")
            until(lambda: report_in_phase(port, stalled, "ready"), "recording with delayed clear acknowledgement")
            bridge(port, "dictation:arm", child)
            record_phase(exchange, stalled, "recording")
            bridge(port, "dictation:live-mute", child, 0)
            until(lambda: peers[4]["clears"] == 1, "can mute before the first frame")
            failed = until(lambda: report_in_phase(port, stalled, "failed"), "clear timeout ends the recording", timeout=8)
            assert "did not clear" in failed["error"] and failed["finals"] == []
            assert peers[4]["bytes"] == 0 and peers[4]["commits"] == 0
            bridge(port, "dictation:live-resume", child, 1, status=403)
            clear_gate.set()
            assert peers[4]["closed"].wait(3)
            assert bridge(port, "dictation:voice-end", OWNER, stalled["sessionId"])

            rolling = bridge(port, "dictation:live-begin", OWNER, THREAD)
            child = json.loads((exchange / "dictation-request").read_text())["token"]
            record_phase(exchange, rolling, "ready")
            until(lambda: report_in_phase(port, rolling, "ready"), "new sustained Voice session")
            bridge(port, "dictation:arm", child)
            record_phase(exchange, rolling, "recording")
            peer = peers[5]
            peer["rolling"] = True
            cursor = 0
            for batch in range(4):
                for _ in range(10):
                    until(lambda: bridge(port, "dictation:live-audio", child, 0, pcm), "sustained bounded PCM")
                until(lambda: peer.get("emitted") == (batch + 1) * 10, "fixture emitted the burst")
                first = until(lambda: (result := progress(port, rolling, cursor)) and result["more"] and result,
                              "lagging owner receives a bounded first batch")
                assert first["cursor"] == cursor + 8
                assert first["finals"] == [f"rolling-{row}" for row in range(cursor + 1, cursor + 9)]
                assert progress(port, rolling, cursor)["finals"] == first["finals"]
                bridge(port, "dictation:live-progress", OWNER, rolling["sessionId"], cursor + 10, status=422)
                bridge(port, "dictation:live-progress", NOT_OWNED, rolling["sessionId"], cursor + 8, status=403)
                tail = until(lambda: (result := progress(port, rolling, cursor + 8))
                             and result["cursor"] == cursor + 10 and result, "remaining finals reach the owner")
                assert tail["finals"] == [f"rolling-{cursor + 9}", f"rolling-{cursor + 10}"], tail
                assert not tail["more"] and tail["cursor"] == cursor + 10
                cursor = tail["cursor"]
                assert progress(port, rolling, cursor)["finals"] == []
                assert progress(port, rolling, 0)["finals"] == []
            assert cursor == 40 and progress(port, rolling, cursor)["phase"] == "streaming"
            assert bridge(port, "dictation:live-mute", child, 0)["generation"] == 1
            until(lambda: progress(port, rolling, cursor)["phase"] == "muted", "scope check also covers muted capture")
            bridge(port, "conversations:save", {"version": 1, "activeThreadId": "", "drafts": {}, "threads": []})
            assert peer["closed"].wait(3), "periodic scope revocation without polling"
            assert "conversation changed" in progress(port, rolling, cursor)["error"]
            bridge(port, "dictation:live-resume", child, 1, status=403)
            assert bridge(port, "dictation:voice-end", OWNER, rolling["sessionId"])

            create_conversation(port)
            idle = bridge(port, "dictation:live-begin", OWNER, THREAD)
            child = json.loads((exchange / "dictation-request").read_text())["token"]
            record_phase(exchange, idle, "ready")
            until(lambda: report_in_phase(port, idle, "ready"), "source ready for idle scenario")
            bridge(port, "dictation:arm", child)
            record_phase(exchange, idle, "recording")
            assert peers[6]["closed"].wait(18), "idle capture rolls closed with no PCM"
            report = progress(port, idle)
            assert report["phase"] == "failed" and "No live microphone audio arrived" in report["error"], report
            assert bridge(port, "dictation:voice-end", OWNER, idle["sessionId"])

            private = bridge(port, "dictation:live-begin", OWNER, THREAD)
            child = json.loads((exchange / "dictation-request").read_text())["token"]
            record_phase(exchange, private, "ready")
            until(lambda: report_in_phase(port, private, "ready"), "private scope is warm")
            bridge(port, "dictation:arm", child)
            record_phase(exchange, private, "recording")
            contents = snapshot.read_text()
            put_private(snapshot, contents, 0o644)
            actual, raw = package_request(port, "POST", "/api/bridge", body=json.dumps({
                "channel": "dictation:live-audio", "args": [child, 0, pcm],
            }), headers={"Origin": f"http://127.0.0.1:{port}", "Content-Type": "application/json"})
            assert actual in (403, 422), raw
            assert peers[7]["closed"].wait(3)
            assert peers[7]["bytes"] == 0
            assert "conversation changed" in progress(port, private)["error"]


def verify_input_modes(bundle, root):
    exchange = root / "exchange"
    exchange.mkdir(mode=0o700)
    put_private(exchange / "window-authority", OWNER)
    put_private(exchange / "voice-window", OWNER + ":" + "e" * 48)
    env = private_env(root / "private") | {
        "ANTIMATTER_FOLDER_EXCHANGE": str(exchange), "ANTIMATTER_STATE_DIR": str(root / "profile"),
    }
    pcm = b64encode(b"\x2a\x00" * 1600).decode()
    allow_clear = Event()
    allow_completion = Event()
    stale = ["auto-before-switch", "held-before-switch"]
    manual = ["The first clause.", "The second clause.", "The final clause."]
    automatic = "Auto detect resumed in the same session."

    def hypothesis(peer, item, text):
        peer.send_event({"type": "input_audio_buffer.speech_started", "item_id": item})
        peer.send_event({"type": "conversation.item.input_audio_transcription.delta", "item_id": item, "delta": text})

    def events(peer, stats, event):
        kind = event["type"]
        if kind == "input_audio_buffer.clear":
            stats["clears"] += 1
            peer.send_event(final(stale[stats["clears"] - 1], UNSOLICITED))
            assert allow_clear.wait(8)
            peer.send_event({"type": "input_audio_buffer.cleared"})
        elif kind == "input_audio_buffer.commit":
            stats["commits"] += 1
            assert stats["chunks"] == 3 and stats["commits"] == 1
            peer.send_event({"type": "input_audio_buffer.committed", "item_id": "last-held-item"})
            assert allow_completion.wait(7)
            peer.send_event(final("last-held-item", manual[2]))
        else:
            assert event == {"type": "input_audio_buffer.append", "audio": pcm}
            stats["chunks"] += 1
            count = stats["chunks"]
            if count == 1:
                hypothesis(peer, stale[0], "Auto draft before switching")
            elif count in (2, 3):
                item = f"manually-held-line-{count}"
                hypothesis(peer, item, manual[count - 2])
                peer.send_event(final(item, manual[count - 2]))
            elif count == 4:
                hypothesis(peer, stale[1], "Manual draft before switching back")
            elif count == 5:
                hypothesis(peer, "auto-resumed", automatic)
                peer.send_event(final("auto-resumed", automatic))
            else:
                raise AssertionError(f"Unexpected append {count}")

    with realtime_fixture(on_event=events) as (endpoint, peers, allow_ready, _):
        with packaged_server(bundle, root, env, use_fixture_exchange=True) as port:
            create_conversation(port)
            add_realtime_source(port, endpoint)
            bridge(port, "dictation:configure", OWNER, {"sourceId": SOURCE, "model": MODEL, "inputMode": "realtime"})
            session = bridge(port, "dictation:live-begin", OWNER, THREAD)
            child = json.loads((exchange / "dictation-request").read_bytes())["token"]
            record_phase(exchange, session, "ready")
            allow_ready.set()
            until(lambda: report_in_phase(port, session, "ready"), "live source ready")
            bridge(port, "dictation:live-input-mode", OWNER, 0, "push-to-talk", status=403)
            bridge(port, "dictation:live-input-mode", child, 0, "push-to-talk", status=422)
            bridge(port, "dictation:arm", child)
            record_phase(exchange, session, "recording")
            peer = peers[0]

            def send(generation):
                until(lambda: bridge(port, "dictation:live-audio", child, generation, pcm), "PCM reached the live source")

            def caption(words):
                return until(lambda: (state if (state := progress(port, session))["partial"] == words else None),
                             f"expected pending caption {words}")

            send(0)
            caption("Auto draft before switching")
            assert bridge(port, "dictation:live-input-mode", child, 0, "push-to-talk") == {
                "phase": "clear-pending", "generation": 1,
            }
            until(lambda: peer["clears"] == 1, "old automatic PCM was cleared")
            bridge(port, "dictation:live-hold-start", child, 1, status=422)
            bridge(port, "dictation:live-audio", child, 0, pcm, status=422)
            cleared = progress(port, session)
            assert cleared["partial"] == "" and cleared["finals"] == []
            allow_clear.set()
            assert until(lambda: report_in_phase(port, session, "manual-idle"), "Hold to Talk is idle")["captureMode"] == "push-to-talk"
            bridge(port, "dictation:live-audio", child, 1, pcm, status=422)
            assert peer["chunks"] == 1

            assert bridge(port, "dictation:live-hold-start", child, 1) == {"phase": "manual-holding", "generation": 2}
            send(2)
            send(2)
            assert caption(" ".join(manual[:2]))["finals"] == []
            assert bridge(port, "dictation:live-hold-end", child, 2)["phase"] == "manual-commit-pending"
            bridge(port, "dictation:live-hold-end", child, 2, status=422)
            until(lambda: report_in_phase(port, session, "manual-finishing"), "release committed the held audio")
            assert progress(port, session)["finals"] == []
            allow_completion.set()
            delivered = until(lambda: report_in_phase(port, session, "manual-idle"), "held audio finalized once")
            assert delivered["finals"] == [" ".join(manual)] and delivered["partial"] == "" and delivered["cursor"] == 1

            assert progress(port, session, 1)["finals"] == []
            assert bridge(port, "dictation:live-hold-start", child, 2)["generation"] == 3
            bridge(port, "dictation:live-audio", child, 2, pcm, status=422)
            send(3)
            caption("Manual draft before switching back")
            assert bridge(port, "dictation:live-input-mode", child, 3, "auto")["generation"] == 4
            assert until(lambda: report_in_phase(port, session, "streaming"), "Auto detect switched back in place")["captureMode"] == "auto"
            bridge(port, "dictation:live-audio", child, 3, pcm, status=422)
            send(4)
            resumed = until(lambda: (state if (state := progress(port, session, 1))["finals"] else None),
                            "fresh automatic PCM produced a transcript")
            assert resumed["finals"] == [automatic] and resumed["partial"] == "" and len(peers) == 1
            (exchange / "voice-window").unlink()
            until(lambda: progress(port, session) is None, "revocation ended the switched session")
            assert peer["closed"].wait(3) and peer["commits"] == 1 and peer["clears"] == 2


def verify_remote(bundle, root):
    exchange = root / "exchange"
    exchange.mkdir(mode=0o700)
    certificates = root / "certificates"
    certificates.mkdir(mode=0o700)
    profile = root / "profile"
    put_private(exchange / "window-authority", OWNER)
    put_private(exchange / "voice-window", OWNER + ":" + "c" * 48)
    env = private_env(root / "private") | {
        "ANTIMATTER_FOLDER_EXCHANGE": str(exchange),
        "ANTIMATTER_STATE_DIR": str(profile),
    }
    selected = {"sourceId": SOURCE, "model": MODEL, "inputMode": "realtime"}
    api_key = "private-live-voice+/%fixture"
    attempts = []
    redirect = Event()
    pcm = b64encode(b"\x2a\x00" * 800).decode()

    def run(trusted):
        return packaged_server(bundle, root, env | {"ANTIMATTER_CA_FILE": str(certificates / "root.pem") if trusted else ""},
                               use_fixture_exchange=True)

    def ready(port, peers):
        session = bridge(port, "dictation:live-begin", OWNER, THREAD)
        record_phase(exchange, session, "ready")
        until(lambda: report_in_phase(port, session, "ready"), "verified WSS source ready")
        request = json.loads((exchange / "dictation-request").read_bytes())
        assert request["action"] == "open-live-voice"
        child = request["token"]
        bridge(port, "dictation:arm", child)
        record_phase(exchange, session, "recording")
        assert api_key not in json.dumps(session) and api_key not in json.dumps(request)
        return session, child, peers[-1]

    with realtime_fixture(certificates=certificates, api_key=api_key, attempts=attempts, redirect=redirect) as fixture:
        endpoint, peers, allow_ready, _ = fixture
        with run(True) as port:
            create_conversation(port)
            add_realtime_source(port, endpoint, api_key)
            bridge(port, "dictation:configure", OWNER, selected, status=422)
            bridge(port, "dictation:live-begin", OWNER, THREAD, status=422)
            assert not attempts
            saved = bridge(port, "dictation:configure", OWNER, selected | {"allowRemote": True})
            assert saved["allowRemote"] and saved["inputMode"] == "realtime" and api_key not in json.dumps(saved)
            voice_state = json.loads((profile / "voice-local.json").read_bytes())
            assert voice_state == selected | {"allowRemote": True, "remoteBaseUrl": endpoint}

            allow_ready.set()
            session, child, peer = ready(port, peers)
            for _ in range(2):
                bridge(port, "dictation:live-audio", child, 0, pcm)
                progress(port, session)
            report = until(lambda: (state if (state := progress(port, session))["finals"] == [FIRST] else None),
                           "authorized remote PCM received its final transcript")
            assert report["cursor"] == 1 and peer["bytes"] == 3200
            put_private(profile / "voice-local.json", json.dumps(voice_state | {"allowRemote": False}))
            assert peer["closed"].wait(4), "revoked remote consent did not close WSS"
            stale = progress(port, session)
            assert stale["phase"] == "failed" and stale["finals"] == [] and stale["partial"] == ""
            assert "conversation changed" in stale["error"]
            bridge(port, "dictation:live-audio", child, 0, pcm, status=403)
            bridge(port, "dictation:voice-end", OWNER, session["sessionId"])
            bridge(port, "dictation:live-begin", OWNER, THREAD, status=422)

            bridge(port, "dictation:configure", OWNER, selected | {"allowRemote": True})
            session, child, peer = ready(port, peers)
            peer["credential_echo"] = True
            bridge(port, "dictation:live-audio", child, 0, pcm)
            report = until(lambda: report_in_phase(port, session, "failed"), "credential echo was discarded")
            assert report["finals"] == [] and report["partial"] == "" and "invalid response" in report["error"]
            assert api_key not in json.dumps(report) and quote(api_key, safe="") not in json.dumps(report)
            bridge(port, "dictation:voice-end", OWNER, session["sessionId"])

            redirect.set()
            session = bridge(port, "dictation:live-begin", OWNER, THREAD)
            until(lambda: report_in_phase(port, session, "failed"), "remote redirect was refused")
            assert len(peers) == 2 and attempts == ["/private/v1/realtime"] * 3
            redirect.clear()

        with run(False) as port:
            bridge(port, "providers:credential-replace", {"id": SOURCE, "apiKey": api_key})
            session = bridge(port, "dictation:live-begin", OWNER, THREAD)
            report = until(lambda: report_in_phase(port, session, "failed"), "untrusted WSS certificate was refused")
            assert api_key not in json.dumps(report) and attempts == ["/private/v1/realtime"] * 3


def verify_idle_lease(bundle, root):
    exchange = root / "exchange"
    exchange.mkdir(mode=0o700)
    put_private(exchange / "window-authority", OWNER)
    put_private(exchange / "voice-window", OWNER + ":" + "e" * 48)
    env = private_env(root / "private") | {
        "ANTIMATTER_FOLDER_EXCHANGE": str(exchange), "ANTIMATTER_STATE_DIR": str(root / "profile"),
    }
    sound = b64encode(b"\x00\x05" * 1600).decode()
    silence = b64encode(bytes(3200)).decode()

    def events(peer, stats, event):
        if event["type"] == "input_audio_buffer.append":
            assert event["audio"] in (sound, silence)
            stats["chunks"] += 1
        else:
            assert event == {"type": "input_audio_buffer.commit"}
            peer.send_event({"type": "input_audio_buffer.committed"})

    with realtime_fixture(on_event=events) as (endpoint, peers, ready, _):
        with packaged_server(bundle, root, env, use_fixture_exchange=True) as port:
            create_conversation(port)
            add_realtime_source(port, endpoint)
            bridge(port, "dictation:configure", OWNER, {"sourceId": SOURCE, "model": MODEL, "inputMode": "realtime"})
            session = bridge(port, "dictation:live-begin", OWNER, THREAD)
            child = json.loads((exchange / "dictation-request").read_bytes())["token"]
            record_phase(exchange, session, "ready")
            ready.set()
            until(lambda: report_in_phase(port, session, "ready"), "live source ready")
            bridge(port, "dictation:arm", child)
            initial = monotonic_ns() // 1000000 + 300000
            put_private(exchange / "dictation-status", json.dumps({
                "id": session["recordingId"], "phase": "recording", "renewableUntil": initial, "renewedRequest": 0,
            }))
            bridge(port, "dictation:live-audio", child, 0, sound, "audible", status=400)
            assert bridge(port, "dictation:live-audio", child, 0, sound, True)
            while initial - monotonic_ns() // 1000000 > 2000:
                assert json.loads((exchange / "dictation-request").read_bytes())["action"] == "arm"
                assert bridge(port, "dictation:live-audio", child, 0, silence, False)
                sleep(min(5, max(0, (initial - monotonic_ns() // 1000000 - 1900) / 1000)))
            assert peers[0]["closed"].wait(6)
            report = progress(port, session)
            assert report["phase"] == "finished" and "microphone lease ended" in report["notice"]
            assert peers[0]["chunks"] > 40 and len(peers) == 1


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--package", type=Path, default=DEFAULT_PACKAGE)
    scenario = parser.add_mutually_exclusive_group()
    scenario.add_argument("--remote", action="store_true", help="Qualify the authenticated WSS route.")
    scenario.add_argument("--input-modes", action="store_true", help="Qualify both microphone modes on one live session.")
    scenario.add_argument("--idle-lease", action="store_true", help="Qualify expiry with live but silent PCM.")
    options = parser.parse_args()
    with TemporaryDirectory(prefix="antimatter-live-voice-") as directory:
        bundle = options.package.resolve(strict=True)
        if options.remote:
            verify_remote(bundle, Path(directory))
            print("Remote realtime Voice verified consent, WSS authentication, PCM, redirect refusal, and revocation.")
        elif options.idle_lease:
            verify_idle_lease(bundle, Path(directory))
            print("Realtime microphone lease expired after the original deadline with valid silent PCM and stale speech.")
        elif options.input_modes:
            verify_input_modes(bundle, Path(directory))
            print("Realtime Voice switched between Auto detect and Hold to Talk in one session, discarded stale PCM, and committed one held utterance.")
        else:
            verify(bundle, Path(directory))
            print("Realtime Voice bounds PCM and pending transcripts, clears on mute, and revokes idle or stale capture.")
