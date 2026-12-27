"""Check the live renderer bridge against a controlled OpenAI-compatible server."""

import argparse
import contextlib
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
import json
import os
from pathlib import Path
import select
import socket
import tempfile
from threading import Event, Thread
import time

from assistant_setup import DEFAULT_IDENTITY
from smoke import bridge, request, serve
from elf_package import packaged_server, private_env

MODEL = "test-model"
LLAMA_OPTIONS = {"stream_options": {"include_usage": True}, "cache_prompt": True}
PROGRESS = {"return_progress": True}


def data_packet(event):
    return ("data: " + json.dumps(event, ensure_ascii=False) + "\r\n\r\n").encode()


def packet(**delta):
    return data_packet({"choices": [{"delta": delta, "finish_reason": None}]})


def progress_packet(frame):
    # b11223 emits a role-only chat delta alongside its prefill counters.
    return data_packet({"choices": [{"delta": {"role": "assistant", "content": None}, "finish_reason": None}],
                        "prompt_progress": frame})


def prefill_frames():
    first = {"total": 64, "cache": 16, "processed": 16, "time_ms": 0}
    second = first | {"processed": 40, "time_ms": 42.5}
    yield data_packet({"prompt_progress": {"total": 64}})
    for frame in (None, [], {}, first | {"processed": 15}, first | {"processed": 65},
                  first | {"total": 0, "cache": 0, "processed": 0}, first | {"total": 2**53},
                  first | {"processed": 32.5}, first | {"cache": "16"}, first | {"time_ms": -1}):
        yield progress_packet(frame)
    yield data_packet({"prompt_progress": first})
    yield progress_packet(first)
    yield data_packet({"choices": [], "prompt_progress": first | {"processed": 24, "time_ms": 11}})
    for frame in (second, second, second | {"processed": 39}, second | {"time_ms": 42},
                  second | {"total": 65}, second | {"cache": 15}):
        yield progress_packet(frame)


@contextlib.contextmanager
def inference_fixture(*, metadata_sent=None, release_measured=None, workspace_tools=False, extensions=None):
    finish = Event()
    cancelled = Event()
    started = Event()

    class Inference(BaseHTTPRequestHandler):
        protocol_version = "HTTP/1.1"

        def log_message(self, _format, *_arguments):
            pass

        def document(self, value):
            body = json.dumps(value).encode()
            self.send_response(200)
            self.send_header("Content-Type", "application/json")
            self.send_header("Content-Length", str(len(body)))
            self.end_headers()
            self.wfile.write(body)

        def do_GET(self):
            if self.path != "/v1/models":
                self.send_error(404)
                return
            self.document({"data": [{"id": MODEL, "name": "Test model"}]})

        def chunk(self, fragment):
            self.wfile.write(f"{len(fragment):x}\r\n".encode() + fragment + b"\r\n")
            self.wfile.flush()

        def do_POST(self):
            assert self.path == "/v1/chat/completions"
            received = json.loads(self.rfile.read(int(self.headers["Content-Length"])))
            assert received["model"] == MODEL and received["stream"] is True
            if workspace_tools:
                tools = {entry["function"]["name"] for entry in received.pop("tools")}
                assert {"read_file", "list_directory"} <= tools
                assert not tools & {"write_file", "ask_user", "run_command"}
            for key, expected in (extensions or {}).items():
                assert received.pop(key, None) == expected, (key, received.keys())
            assert set(received) <= {"model", "messages", "max_tokens", "stream", "temperature"}, received.keys()
            prompt = received["messages"][-1]["content"]
            assert set(received["messages"][-1]) == {"role", "content"}
            if prompt == "JSON completion":
                assert received["messages"][:-1] == [
                    {"role": "system", "content": DEFAULT_IDENTITY + "\n\nSystem instruction"},
                    {"role": "user", "content": "First question\n\nAnother question"},
                    {"role": "assistant", "content": "Earlier answer"},
                ]
                self.document({
                    "choices": [{"message": {"content": "Whole answer"}, "finish_reason": "stop"}],
                    "prompt_progress": {"total": 64, "cache": 16, "processed": 32, "time_ms": 100},
                    "usage": {"prompt_tokens": -1, "completion_tokens": "12"},
                    "timings": {"prompt_n": 9, "prompt_ms": "invalid"},
                })
                return
            self.send_response(200)
            self.send_header("Content-Type", "text/event-stream")
            self.send_header("Transfer-Encoding", "chunked")
            self.end_headers()
            if prompt == "Prefill":
                frames = b"".join(prefill_frames())
                split = frames.index(b'"time_ms"') + 3
                self.chunk(frames[:split])
                self.chunk(frames[split:])
                if release_measured is not None:
                    assert release_measured.wait(timeout=8), "Missing live prefill update"
            if prompt == "Measured":
                self.chunk(b": provider keepalive\r\n\r\n")
                self.chunk(packet(role="assistant"))
                self.chunk(data_packet({"choices": [], "usage": {
                    "prompt_tokens": 64, "completion_tokens": 0,
                    "prompt_tokens_details": {"cached_tokens": 16},
                }}))
                if metadata_sent is not None:
                    metadata_sent.set()
                if release_measured is not None:
                    assert release_measured.wait(timeout=5)
            self.chunk(packet(reasoning_content="Private thought"))
            if prompt == "Prefill":
                self.chunk(progress_packet({"total": 64, "cache": 16, "processed": 64, "time_ms": 60}))
            if prompt == "Truncated":
                self.close_connection = True
                return
            body = packet(content="Hello ☀")
            split = body.index("☀".encode()) + 1
            self.chunk(body[:split])
            self.chunk(body[split:])
            if prompt == "Cancel":
                started.set()
                readable, _, _ = select.select([self.connection], [], [], 5)
                if readable and self.connection.recv(1) == b"":
                    cancelled.set()
                return
            assert finish.wait(timeout=5), "Client did not observe incremental response"
            self.chunk(packet(content=" from NIL"))
            if prompt == "Measured":
                self.chunk(data_packet({"choices": [{"delta": {}, "finish_reason": "stop"}]}))
                stats = data_packet({
                    "choices": [],
                    "usage": {"prompt_tokens": 64, "completion_tokens": 9,
                              "prompt_tokens_details": {"cached_tokens": 16},
                              "completion_tokens_details": {"reasoning_tokens": 3}},
                    "timings": {"prompt_n": 48, "cache_n": 16, "predicted_n": 9,
                                "prompt_ms": 420.5, "predicted_ms": 600,
                                "prompt_per_second": 114.15, "predicted_per_second": 15},
                })
                middle = len(stats) // 2
                self.chunk(stats[:middle])
                self.chunk(stats[middle:])
            self.chunk(b"data: [DONE]\n\n")
            try:
                self.wfile.write(b"0\r\n\r\n")
                self.wfile.flush()
            except (BrokenPipeError, ConnectionResetError):
                pass

    with ThreadingHTTPServer(("127.0.0.1", 0), Inference) as server:
        worker = Thread(target=server.serve_forever, daemon=True)
        worker.start()
        try:
            yield server.server_port, finish, started, cancelled
        finally:
            finish.set()
            if release_measured is not None:
                release_measured.set()
            server.shutdown()
            worker.join(timeout=5)


def wait_for_update(port, turn, cursor, predicate):
    end = time.monotonic() + 5
    while time.monotonic() < end:
        update = bridge(port, "chat:drain", turn["id"], turn["receipt"], cursor)
        if predicate(update):
            return update
        time.sleep(0.03)
    raise AssertionError(f"Timed out waiting for {turn['id']}")


def add_source(port, provider_url, expected_model, *, kind="llama-cpp"):
    probed = bridge(port, "providers:probe", {
        "baseUrl": provider_url, "apiKey": "", "protocol": "openai-chat",
    })
    assert probed["ok"], probed
    model = next(entry for entry in probed["models"] if entry["id"] == expected_model)
    source = bridge(port, "providers:add", {
        "id": "smoke-local",
        "name": "Local inference",
        "baseUrl": provider_url,
        "apiKey": "",
        "protocol": "openai-chat",
        "kind": kind,
        "models": [model],
        "supportsStreaming": True,
    })
    assert source["credentialConfigured"] is False and "apiKey" not in source
    assert bridge(port, "providers:readiness", source["id"])["state"] == "ready"
    assert bridge(port, "model:set", source["id"], expected_model) == {
        "providerId": source["id"], "modelId": expected_model,
    }
    return source


def start_payload(provider, run_id, prompt, max_tokens=16):
    return {
        "requestId": run_id,
        "threadId": "thread",
        "providerId": provider["id"],
        "model": provider["models"][0]["id"],
        "messages": [{"id": "user", "role": "user", "content": prompt}],
        "maxTokens": max_tokens,
        "useTools": True,
    }


def test_measured_turn(port, provider, metadata_sent, release_measured):
    turn = bridge(port, "chat:stream", start_payload(provider, "measured-turn", "Measured"))
    assert metadata_sent.wait(timeout=5)
    first = wait_for_update(port, turn, 0, lambda item: bool(item.get("inferenceMetrics")))
    assert first["events"] == [] and first["phase"] == "running", first
    assert len(first["inferenceMetrics"]) == 1
    started = first["inferenceMetrics"][0]["metrics"]
    assert set(started) == {"phase", "requestStartedAt", "requestDurationMs"}, started
    assert started["phase"] == "started" and started["requestDurationMs"] >= 0
    assert abs(started["requestStartedAt"] - time.time() * 1000) < 20000, started
    time.sleep(0.08)
    release_measured.set()
    final = wait_for_update(port, turn, first["cursor"], lambda item: item["phase"] != "running")
    assert final["phase"] == "complete", final
    assert [(entry["kind"], entry["content"]) for entry in final["events"]] == [
        ("reasoning", "Private thought"), ("content", "Hello ☀"), ("content", " from NIL"),
    ], final
    progress, completed = [item["metrics"] for item in final["inferenceMetrics"]]
    assert progress["phase"] == "streaming" and progress["firstTokenKind"] == "reasoning", progress
    assert progress["completionTokens"] == 0 and progress["cachedPromptTokens"] == 16, progress
    assert progress["firstTokenMs"] >= 60, progress
    assert completed["phase"] == "complete" and completed["firstTokenMs"] == progress["firstTokenMs"]
    assert completed["requestDurationMs"] >= progress["requestDurationMs"] >= progress["firstTokenMs"]
    assert completed["requestStartedAt"] == progress["requestStartedAt"] == started["requestStartedAt"]
    assert {key: completed[key] for key in (
        "promptTokens", "prefillTokens", "completionTokens", "reasoningTokens", "cachedPromptTokens",
        "promptMs", "decodeMs", "promptTokensPerSecond", "decodeTokensPerSecond",
    )} == {
        "promptTokens": 64, "prefillTokens": 48, "completionTokens": 9, "reasoningTokens": 3,
        "cachedPromptTokens": 16, "promptMs": 420.5, "decodeMs": 600,
        "promptTokensPerSecond": 114.15, "decodeTokensPerSecond": 15,
    }, completed
    for entry in [*first["inferenceMetrics"], *final["inferenceMetrics"]]:
        assert entry["id"] == turn["id"] and entry["round"] == 1
        assert entry["providerId"] == provider["id"] and entry["model"] == MODEL


def check_progress(port, state, kind, extensions, *, native=False):
    reports = bool(extensions.get("return_progress"))
    release = Event() if reports else None
    with inference_fixture(extensions=extensions, release_measured=release) as (upstream, finish, _, _):
        finish.set()
        provider = add_source(port, f"http://127.0.0.1:{upstream}/v1", MODEL, kind=kind)
        if native:
            # Native runtime metadata is discovered by the host, never supplied by a chat request.
            path = state / "local-providers.json"
            catalog = json.loads(path.read_text())
            only, = catalog["sources"]
            assert only["id"] == provider["id"]
            only["nativeBeholdd"] = {"architectures": ["llama"]}
            path.write_text(json.dumps(catalog))
        name = "native-beholdd" if native else kind
        turn = bridge(port, "chat:stream", start_payload(provider, "prefill-" + name, "Prefill"))
        cursor = 0
        if reports:
            update = wait_for_update(port, turn, 0, lambda item: item["phase"] != "running" or
                                     len(item.get("inferenceMetrics", [])) >= 4)
            assert update["phase"] == "running" and not update["events"], update
            readings = [item["metrics"] for item in update["inferenceMetrics"]]
            assert [row["phase"] for row in readings] == ["started", "prefill", "prefill", "prefill"], readings
            assert all("firstTokenMs" not in row and "firstTokenKind" not in row for row in readings)
            for row, processed, elapsed in zip(readings[1:], (16, 24, 40), (0, 11, 42.5)):
                assert row["promptProgress"] == {"total": 64, "cached": 16, "processed": processed, "elapsedMs": elapsed}, row
                assert (row["promptTokens"], row["cachedPromptTokens"], row["prefillTokens"], row["promptMs"]) == (
                    64, 16, processed - 16, elapsed), row
            cursor = update["cursor"]
            release.set()
        done = wait_for_update(port, turn, cursor, lambda item: item["phase"] != "running")
        assert done["phase"] == "complete", done
        assert done["events"] == [{"kind": "reasoning", "content": "Private thought"},
                                  {"kind": "content", "content": "Hello ☀"},
                                  {"kind": "content", "content": " from NIL"}], done
        tail = [item["metrics"] for item in done["inferenceMetrics"]]
        assert [row["phase"] for row in tail] == (["streaming", "complete"] if reports else
                                                  ["started", "streaming", "complete"]), tail
        assert tail[-1]["firstTokenKind"] == "reasoning"
        if reports:
            assert all(row["promptProgress"] == readings[-1]["promptProgress"] for row in tail), tail
        else:
            assert all("promptProgress" not in row and "promptMs" not in row for row in tail), tail
        assert bridge(port, "providers:delete", provider["id"]) is True


def fixture_check(package=None):
    with tempfile.TemporaryDirectory(prefix="antimatter-local-chat-") as temp:
        directory = Path(temp)
        state = directory / "profile"
        metadata_sent, release_measured = Event(), Event()

        def application():
            if package is None:
                return serve(state)
            return packaged_server(package, directory, private_env(directory) | {"ANTIMATTER_STATE_DIR": str(state)})

        with inference_fixture(metadata_sent=metadata_sent, release_measured=release_measured, extensions=PROGRESS) as (provider_port, finish, started, cancelled):
            with application() as port:
                for rejected in ("http://localhost:3333/v1", "http://127.0.0.2:3333/v1", "https://fixture@127.0.0.1:3333/v1"):
                    bridge(port, "providers:probe", {"baseUrl": rejected}, status=422)
                provider_url = f"http://127.0.0.1:{provider_port}/v1"
                bridge(port, "providers:probe", {"baseUrl": provider_url, "apiKey": "refused"}, status=422)
                provider = add_source(port, provider_url, MODEL, kind="beholdd")
                assert bridge(port, "providers:refresh", provider["id"])["ok"]
                assert bridge(port, "providers:test", provider["id"])["ok"]

                turn = bridge(port, "chat:stream", start_payload(provider, "turn-one", "Stream"))
                first = wait_for_update(port, turn, 0, lambda item: len(item["events"]) == 2)
                assert first["phase"] == "running" and first["events"] == [
                    {"kind": "reasoning", "content": "Private thought"},
                    {"kind": "content", "content": "Hello ☀"},
                ], first
                assert bridge(port, "chat:drain", turn["id"], turn["receipt"], 0) == first
                bridge(port, "chat:drain", turn["id"], "wrong receipt", 0, status=422)
                bridge(port, "chat:stream", start_payload(provider, "same-thread", "Stream"), status=422)
                assert request(port, "GET", "/healthz")[0] == 200
                finish.set()
                final = wait_for_update(port, turn, first["cursor"], lambda item: item["phase"] != "running")
                assert final["phase"] == "complete" and final["events"] == [{"kind": "content", "content": " from NIL"}], final
                observed = final["inferenceMetrics"][0]["metrics"]
                assert set(observed) == {"phase", "requestStartedAt", "requestDurationMs", "firstTokenMs", "firstTokenKind"}, observed
                test_measured_turn(port, provider, metadata_sent, release_measured)

                stop = bridge(port, "chat:stream", start_payload(provider, "stop-turn", "Cancel"))
                assert started.wait(timeout=5)
                assert bridge(port, "chat:cancel", stop["id"], "bad") is False
                assert bridge(port, "chat:cancel", stop["id"], stop["receipt"]) is True
                assert cancelled.wait(timeout=5), "Cancellation did not close the upstream socket"
                interrupted = bridge(port, "chat:drain", stop["id"], stop["receipt"], 0)
                assert interrupted["phase"] == "cancelled"
                assert [item["metrics"]["phase"] for item in interrupted["inferenceMetrics"]] == ["started", "streaming"]
                for name, completion, expected in (
                    ("truncated", "Truncated", "failed"),
                    ("json", "JSON completion", "complete"),
                ):
                    payload = start_payload(provider, name, completion)
                    if name == "json":
                        payload["messages"][:0] = [
                            {"id": "first", "role": "user", "content": "First question"},
                            {"id": "empty", "role": "assistant", "content": ""},
                            {"id": "system", "role": "system", "content": "System instruction"},
                            {"id": "second", "role": "user", "content": "Another question"},
                            {"id": "answer", "role": "assistant", "content": "Earlier answer"},
                        ]
                    another = bridge(port, "chat:stream", payload)
                    done = wait_for_update(port, another, 0, lambda item: item["phase"] != "running")
                    assert done["phase"] == expected, done
                    readings = [item["metrics"] for item in done["inferenceMetrics"]]
                    if name == "json":
                        assert [item["phase"] for item in readings] == ["started", "complete"], readings
                        assert all("firstTokenMs" not in item for item in readings), readings
                        assert readings[-1]["prefillTokens"] == 9
                        assert not {"promptTokens", "cachedPromptTokens", "completionTokens", "promptMs"} & readings[-1].keys()
                    else:
                        assert [item["phase"] for item in readings] == ["started", "streaming"], readings
            with application() as port:
                assert bridge(port, "providers:list") == [provider]
                assert bridge(port, "model:get")["modelId"] == MODEL
                assert bridge(port, "providers:delete", provider["id"]) is True
                assert bridge(port, "providers:list") == []
                assert bridge(port, "model:get") is None
                check_progress(port, state, "beholdd", PROGRESS)
                check_progress(port, state, "llama-cpp", LLAMA_OPTIONS | PROGRESS)
                check_progress(port, state, "openai-compatible", {})
                check_progress(port, state, "ollama", LLAMA_OPTIONS)
                check_progress(port, state, "beholdd", {}, native=True)
    print("Local model discovery, streamed deltas, inference metrics, cancellation and restart passed.")


def live_check(url, model):
    with tempfile.TemporaryDirectory(prefix="antimatter-live-model-") as temp:
        with serve(Path(temp) / "profile") as port:
            provider = add_source(port, url, model)
            turn = bridge(port, "chat:stream", start_payload(provider, "live-hello", "Reply with the single word Ready.", max_tokens=8))
            delivery = wait_for_update(port, turn, 0, lambda item: item["phase"] != "running")
            assert delivery["phase"] == "complete", delivery
            answer = "".join(event["content"] for event in delivery["events"] if event["kind"] == "content")
            assert answer.strip(), delivery
            print(f"Live local turn from {model}: {answer.strip()!r}")


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--package", type=Path)
    options = parser.parse_args()
    fixture_check(options.package.resolve(strict=True) if options.package else None)
    if not options.package and os.environ.get("ANTIMATTER_TEST_MODEL_URL"):
        live_check(os.environ["ANTIMATTER_TEST_MODEL_URL"], os.environ["ANTIMATTER_TEST_MODEL_ID"])
