#!/usr/bin/env python3
"""Replay v66's generated HAG history through the packaged Beholdd Chat transport."""

from argparse import ArgumentParser
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
import json
from pathlib import Path
from tempfile import TemporaryDirectory
from threading import Thread

from elf_package import bridge, packaged_server, private_env
from local_chat import add_source, data_packet, start_payload, wait_for_update
from movie_media import private_dir


ORIGINAL = Path(__file__).resolve().parents[2] / "exec-antimatter"
REASONING = "Separate synthetic reasoning must never enter the next request."


def check(bundle, recording, root):
    turns = json.loads(recording.read_bytes())["turns"]
    assert len(turns) == 2
    model = turns[0]["request"]["model"]
    requests = []

    class Provider(BaseHTTPRequestHandler):
        def log_message(self, *_):
            pass

        def do_GET(self):
            assert self.path == "/v1/models"
            self.send_response(200)
            self.send_header("Content-Type", "application/json")
            self.end_headers()
            self.wfile.write(json.dumps({"data": [{"id": model}]}).encode())

        def do_POST(self):
            assert self.path == "/v1/chat/completions"
            request = json.loads(self.rfile.read(int(self.headers["Content-Length"])))
            requests.append(request)
            if len(requests) > len(turns):
                self.send_error(409)
                return
            self.send_response(200)
            self.send_header("Content-Type", "text/event-stream")
            self.end_headers()

            def emit(delta, reason=None):
                self.wfile.write(data_packet({"choices": [{"delta": delta, "finish_reason": reason}]}))

            emit({"reasoning_content": REASONING})
            answer = turns[len(requests) - 1]["response"]["choices"][0]["message"]["content"]
            for part in (answer[:3], answer[3:14], answer[14:]):
                emit({"content": part})
            emit({}, "stop")
            self.wfile.write(b"data: [DONE]\n\n")
            self.wfile.flush()

    with ThreadingHTTPServer(("127.0.0.1", 0), Provider) as server:
        worker = Thread(target=server.serve_forever, daemon=True)
        worker.start()
        try:
            env = private_env(root) | {"ANTIMATTER_STATE_DIR": str(private_dir(root / "state"))}
            with packaged_server(bundle, root, env) as port:
                source = add_source(port, f"http://127.0.0.1:{server.server_port}/v1", model, kind="beholdd")
                history = [turns[0]["request"]["messages"][0]]
                for index, turn in enumerate(turns):
                    captured = turn["request"]
                    history.append(captured["messages"][-1])
                    assert history == captured["messages"]
                    # Use the response from the actual previous drain as the next turn's history.
                    payload = start_payload(source, f"captured-{index}", "", captured["max_tokens"])
                    payload.update(messages=[row | {"id": f"m-{i}"} for i, row in enumerate(history)], useTools=False)
                    token = bridge(port, "chat:stream", payload)
                    update = wait_for_update(port, token, 0, lambda item: item["phase"] != "running")
                    assert update["phase"] == "complete", update["phase"]
                    assert len(requests) == index + 1
                    # The recording used a non-streaming request and an explicit temperature.
                    expected = {k: v for k, v in captured.items() if k != "temperature"}
                    assert requests[-1] == expected | {"stream": True, "return_progress": True}
                    assert REASONING not in json.dumps(requests[-1])
                    answer = "".join(row["content"] for row in update["events"] if row["kind"] == "content")
                    assert answer == turn["response"]["choices"][0]["message"]["content"]
                    history.append({"role": "assistant", "content": answer})
        finally:
            server.shutdown()
            worker.join(timeout=5)


if __name__ == "__main__":
    parser = ArgumentParser(description=__doc__)
    parser.add_argument("--package", type=Path, required=True)
    parser.add_argument("--recording", type=Path, default=ORIGINAL / "test/fixtures/hag-generated-history.json")
    args = parser.parse_args()
    with TemporaryDirectory(prefix="antimatter-captured-") as temp:
        check(args.package.resolve(strict=True), args.recording.resolve(strict=True), Path(temp))
    print("Both Beholdd requests matched v66. Fragmented answers stayed exact and separate reasoning stayed private.")
