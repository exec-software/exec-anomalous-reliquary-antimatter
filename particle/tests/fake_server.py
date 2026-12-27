"""A model server that answers the way the real ones do, and the ways they fail.

Particle's wire handling cannot be checked against a real model: the answer is
different every time, the timing depends on what else the machine is doing, and
a model has to be loaded before any of it happens. What can be checked is that
Particle reads each shape of answer correctly, and these are the shapes:
declared length, chunked, a server-sent-event stream, and an error with a
message in it.
"""
import json
import secrets
import sys
import threading
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from queue import Queue

TOKENS = ["A ", "particle ", "is ", "small", "."]
INTERRUPTED_QUESTION = "Start the slow answer."
PARTIAL_REPLY = "Particle kept this partial answer."
CONTINUE_QUESTION = "Continue from where your previous response stopped. Avoid repeating text already given."
CONTINUED_REPLY = "Particle resumed the interrupted answer."
EMPTY_QUESTION = "Wait before the first token."
RETRIED_REPLY = "Particle retried the original question."
DROPPED_QUESTION = "The connection drops before this reply finishes."
DROPPED_REPLY = "This partial answer arrived before disconnection."
FINISHED_QUESTION = "The server sends a final reason before closing."
FINISHED_REPLY = "This reply finished normally."
DISPLAY_QUESTION = "Show how plain reply text is displayed."
DISPLAY_REPLY = "Café 日\u0007 then text."
DESKTOP_CHAT_ID = "desktop-fixture-chat"
DESKTOP_TITLE = "Desktop fixture conversation"
DESKTOP_QUESTION = "This question came from the desktop."
DESKTOP_REPLY = "This reply was already saved on the desktop."
ARCHIVE_CHAT_ID = "desktop-archive-chat"
ARCHIVE_TITLE = "Earlier fixture conversation"
ARCHIVE_MESSAGE = "Question in the archive."


class ModelServer(ThreadingHTTPServer):
    def __init__(self):
        super().__init__(("127.0.0.1", 0), Handler)
        self.requests: list[dict] = []
        self.saw_authorization = False
        self.release = threading.Event()
        self.waiting_for_headers = threading.Event()


class Handler(BaseHTTPRequestHandler):
    protocol_version = "HTTP/1.1"

    def log_message(self, *args):
        pass

    def do_GET(self):
        self.server.saw_authorization |= "Authorization" in self.headers
        if self.path == "/v1/models":
            body = json.dumps({"data": [{"id": "fake-small"}, {"id": "fake-large"}]}).encode()
            self.send_response(200)
            self.send_header("Content-Type", "application/json")
            self.send_header("Content-Length", str(len(body)))
            self.end_headers()
            self.wfile.write(body)
            return
        self.send_error(404)

    def do_POST(self):
        self.server.saw_authorization |= "Authorization" in self.headers
        length = int(self.headers.get("Content-Length", "0"))
        asked = json.loads(self.rfile.read(length) or b"{}")
        self.server.requests.append(asked)

        if asked.get("model") == "no-such-model":
            body = json.dumps({"error": {"message": "that model is not loaded"}}).encode()
            self.send_response(400)
            self.send_header("Content-Type", "application/json")
            self.send_header("Content-Length", str(len(body)))
            self.end_headers()
            self.wfile.write(body)
            return

        if asked.get("stream"):
            prompts = [message["content"] for message in asked["messages"] if message["role"] == "user"]
            prompt = prompts[-1] if prompts else ""
            first_empty_attempt = prompt == EMPTY_QUESTION and sum(
                any(message["content"] == EMPTY_QUESTION for message in request.get("messages", [])[-1:])
                for request in self.server.requests
            ) == 1
            if first_empty_attempt:
                self.server.waiting_for_headers.set()
                self.server.release.wait(timeout=30)
                self.close_connection = True
                return

            # Chunked server-sent events, one token per frame, with a frame
            # carrying only a role and a comment line in the middle -- both of
            # which a client must step over rather than show.
            self.send_response(200)
            self.send_header("Content-Type", "text/event-stream")
            self.send_header("Transfer-Encoding", "chunked")
            self.end_headers()
            interrupted = prompt == INTERRUPTED_QUESTION
            tokens = TOKENS
            if interrupted:
                tokens = [PARTIAL_REPLY]
            if prompt == CONTINUE_QUESTION:
                tokens = [CONTINUED_REPLY]
            if prompt == EMPTY_QUESTION:
                tokens = [RETRIED_REPLY]
            if prompt == DROPPED_QUESTION:
                tokens = [DROPPED_REPLY]
            if prompt == FINISHED_QUESTION:
                tokens = [FINISHED_REPLY[:-1]]
            if prompt == DISPLAY_QUESTION:
                tokens = [DISPLAY_REPLY]
            frames = [{"choices": [{"delta": {"role": "assistant"}}]}]
            for token in tokens:
                frames.append({"choices": [{"delta": {"content": token}}]})
            for index, frame in enumerate(frames):
                piece = f"data: {json.dumps(frame)}\n\n"
                if index == 2:
                    piece = ": keep-alive\n\n" + piece
                self._chunk(piece.encode())
            if interrupted:
                # Leave the original connection waiting while the client sends a new request.
                self.server.release.wait(timeout=30)
                self.close_connection = True
            elif prompt == DROPPED_QUESTION:
                self._chunk(b'data: {"choices":[{"delta":{},"finish_reason":null}]}\n\n')
                self.close_connection = True
            elif prompt == FINISHED_QUESTION:
                # Preserve the final delta and stop before any subsequent data in the same read.
                last = {"delta": {"content": FINISHED_REPLY[-1:]}, "finish_reason": "stop"}
                self._chunk(("data: " + json.dumps({"choices": [last]}) + "\n\n"
                             'data: {"choices":[{"delta":{"content":"Unexpected trailing data"}}]}\n\n').encode())
                self.close_connection = True
            else:
                self._chunk(b"data: [DONE]\n\n")
                self._chunk(b"")
            return

        # A whole answer, with its length declared.
        prompt = asked["messages"][-1]["content"]
        content = DISPLAY_REPLY if prompt == DISPLAY_QUESTION else "".join(TOKENS)
        body = json.dumps({
            "choices": [{"message": {"role": "assistant", "content": content}}]
        }).encode()
        self.send_response(200)
        self.send_header("Content-Type", "application/json")
        self.send_header("Content-Length", str(len(body)))
        self.end_headers()
        self.wfile.write(body)

    def _chunk(self, payload: bytes) -> None:
        self.wfile.write(f"{len(payload):X}\r\n".encode() + payload + b"\r\n")
        self.wfile.flush()


def serve() -> tuple[ModelServer, int]:
    server = ModelServer()
    thread = threading.Thread(target=server.serve_forever, daemon=True)
    thread.start()
    return server, server.server_address[1]


class HistoryServer(ThreadingHTTPServer):
    def __init__(self):
        super().__init__(("127.0.0.1", 0), HistoryHandler)
        self.credential = secrets.token_hex(32)
        self.requests = 0
        self.busy = False
        self.active = DESKTOP_CHAT_ID
        self.chats = {
            DESKTOP_CHAT_ID: {
                "id": DESKTOP_CHAT_ID, "title": DESKTOP_TITLE, "revision": 7,
                "updatedAt": 1_700_000_000_000, "interrupted": False,
                "messages": [
                    {"role": "system", "content": "Excluded desktop instructions"},
                    {"role": "user", "content": DESKTOP_QUESTION, "attachments": ["Excluded attachment"]},
                    {"role": "tool", "content": "Excluded tool result"},
                    {"role": "assistant", "content": DESKTOP_REPLY, "meta": {"tools": ["Excluded arguments"]}},
                    {"role": "assistant", "content": ""},
                ],
            },
            ARCHIVE_CHAT_ID: {
                "id": ARCHIVE_CHAT_ID, "title": ARCHIVE_TITLE, "revision": 2,
                "updatedAt": 1_699_000_000_000, "interrupted": False,
                "messages": [{"role": "user", "content": ARCHIVE_MESSAGE}],
            },
        }
        self.writes: Queue[tuple[str, dict]] = Queue()

    def descriptor(self, port: int | None = None) -> str:
        return json.dumps({"version": 1, "port": self.server_port if port is None else port,
                           "token": self.credential})


class HistoryHandler(BaseHTTPRequestHandler):
    def log_message(self, *args):
        pass

    def _send(self, body: dict, status: int = 200):
        payload = json.dumps(body).encode()
        self.send_response(status)
        self.send_header("Content-Type", "application/json")
        self.send_header("Content-Length", str(len(payload)))
        self.end_headers()
        self.wfile.write(payload)

    def _authorize(self) -> bool:
        self.server.requests += 1
        if (self.headers.get("Host") == f"127.0.0.1:{self.server.server_port}"
                and "Origin" not in self.headers
                and self.headers.get("Authorization") == f"Bearer {self.server.credential}"):
            return True
        self._send({"error": {"message": "invalid fixture history token"}}, 401)
        return False

    @staticmethod
    def _summary(chat):
        return {key: value for key, value in chat.items() if key != "messages"}

    def do_GET(self):
        if not self._authorize():
            return
        if self.path == "/v1/chats":
            newest_first = sorted(self.server.chats.values(), key=lambda chat: chat["updatedAt"], reverse=True)
            self._send({"activeThreadId": self.server.active,
                        "chats": [self._summary(chat) for chat in newest_first]})
            return
        chat = self.server.chats.get(self.path.removeprefix("/v1/chats/"))
        if chat:
            self._send(chat)
        else:
            self._send({"error": {"message": "fixture chat not found"}}, 404)

    def do_POST(self):
        if not self._authorize():
            return
        length = int(self.headers.get("Content-Length", "0"))
        exchange = json.loads(self.rfile.read(length) or b"{}")
        if self.server.busy:
            self._send({"error": {"message": "fixture chat is busy"}}, 409)
            return
        creating = self.path == "/v1/chats"
        if creating:
            identifier = f"particle-fixture-chat-{len(self.server.chats)}"
            chat = {
                "id": identifier, "title": exchange.get("title") or exchange["user"], "revision": 0,
                "updatedAt": 1_701_000_000_000, "messages": [],
            }
            self.server.chats[identifier] = chat
        else:
            identifier = self.path.removeprefix("/v1/chats/").removesuffix("/turn")
            chat = self.server.chats.get(identifier)
            if not chat:
                self._send({"error": {"message": "fixture chat not found"}}, 404)
                return
            if exchange["revision"] != chat["revision"]:
                self._send({"error": {"message": "fixture chat changed on another client"}}, 409)
                return
        chat["messages"].append({"role": "user", "content": exchange["user"]})
        if exchange["assistant"]:
            chat["messages"].append({"role": "assistant", "content": exchange["assistant"]})
        chat["revision"] += 1
        chat["updatedAt"] += 1
        chat["interrupted"] = exchange.get("interrupted", False)
        self.server.active = identifier
        self._send(self._summary(chat), 201 if creating else 200)
        self.server.writes.put((identifier, exchange))


def serve_history() -> HistoryServer:
    server = HistoryServer()
    threading.Thread(target=server.serve_forever, daemon=True).start()
    return server


if __name__ == "__main__":
    server, port = serve()
    print(port, flush=True)
    try:
        threading.Event().wait()
    except KeyboardInterrupt:
        server.shutdown()
