"""Verify model-specific Beholdd profiles with disposable HTTP and HTTPS engines."""

from argparse import ArgumentParser
from contextlib import contextmanager
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
import json
from pathlib import Path
from tempfile import TemporaryDirectory
from threading import Thread
from urllib.parse import quote

from elf_package import bridge, packaged_server, private_env, request
from hosted_chat import KEY, ROTATED, tls_server
from movie_media import private_dir, put_private
from movie_workbench import OWNER


SOURCE = "runtime-beholdd-fixture"
MODEL = "fixtures/long-window"
MODEL_PATH = f"/v1/models/{quote(MODEL, safe='')}/runtime"
BASELINE = {"context": 1_048_576, "slots": 4}
PREFIX = "model-runtime-profiles:"


@contextmanager
def engine():
    calls = []
    live = dict(BASELINE)
    configuration = {"baseline": dict(BASELINE), "overridden": False, "wrong": False}

    class Handler(BaseHTTPRequestHandler):
        def log_message(self, *_):
            pass

        def respond(self, body, status=200):
            raw = json.dumps(body).encode()
            self.send_response(status)
            self.send_header("Content-Type", "application/json")
            self.send_header("Content-Length", str(len(raw)))
            self.end_headers()
            self.wfile.write(raw)

        def do_GET(self):
            if self.path == "/v1/models/old-api-model/runtime":
                return self.respond({"ok": False}, 404)
            assert self.path == MODEL_PATH, self.path
            calls.append(("GET", self.path))
            return self.respond({"ok": True, "id": MODEL, **live, "baseline": configuration["baseline"],
                                 "loaded": True, "overridden": configuration["overridden"]})

        def do_PUT(self):
            assert self.path == MODEL_PATH and self.headers["Content-Type"] == "application/json"
            wanted = json.loads(self.rfile.read(int(self.headers["Content-Length"])))
            calls.append(("PUT", wanted))
            if configuration["wrong"]:
                return self.respond({"ok": True, "id": MODEL, **live, "overridden": True})
            overridden = wanted != {"restore": True}
            live.update(wanted if overridden else configuration["baseline"])
            configuration["overridden"] = overridden
            return self.respond({"ok": True, "id": MODEL, **live, "overridden": overridden, "verified": "llama.cpp /slots"})

    with ThreadingHTTPServer(("127.0.0.1", 0), Handler) as server:
        worker = Thread(target=server.serve_forever, daemon=True)
        worker.start()
        try:
            yield f"http://127.0.0.1:{server.server_port}/v1", calls, configuration, live
        finally:
            server.shutdown()
            worker.join(timeout=3)


def verify(package, room):
    profile = private_dir(room / "profile")
    exchange = private_dir(room / "exchange")
    put_private(exchange / "window-authority", OWNER.encode())
    env = private_env(room / "env") | {
        "ANTIMATTER_STATE_DIR": str(profile), "ANTIMATTER_FOLDER_EXCHANGE": str(exchange),
    }
    with engine() as (url, calls, configuration, live):
        def call(port, action, *args, status=200, owner=OWNER):
            raw = json.dumps({"channel": PREFIX + action, "args": [SOURCE, MODEL, *args, owner]})
            status_code, result = request(port, "POST", "/api/bridge", body=raw, headers={
                "Origin": f"http://127.0.0.1:{port}", "Content-Type": "application/json",
            }, timeout=10)
            assert status_code == status, (action, status_code, result)
            return json.loads(result)

        with packaged_server(package, room, env, use_fixture_exchange=True) as port:
            bridge(port, "providers:add", {
                "id": SOURCE, "name": "Runtime Beholdd", "kind": "beholdd", "protocol": "openai-chat",
                "baseUrl": url, "apiKey": "", "models": [{"id": model, "name": model} for model in (MODEL, "old-api-model")],
            })
            assert call(port, "capture", status=403, owner="f" * 48)["ok"] is False and not calls
            state = call(port, "state")["result"]
            assert state["supported"] and not state["captured"], state
            old = bridge(port, PREFIX + "state", SOURCE, "old-api-model", OWNER)
            assert not old["supported"] and "Beholdd" in old["reason"]

            state = call(port, "capture")["result"]
            assert state["captured"] and state["quantizations"] == []
            baseline = next(row for row in state["profiles"] if row["baseline"])
            alternative = next(row for row in state["profiles"] if row["parallel"] == 2)
            assert baseline["contextTokens"] == alternative["contextTokens"] == BASELINE["context"]
            assert [row["parallel"] for row in state["profiles"]] == [4, 2, 1]
            assert state["activeProfileId"] == baseline["id"]
            preview = call(port, "preview-apply", alternative["id"])["result"]
            assert preview["bindingKind"] == "beholdd" and preview["mode"] == "apply" and preview["changeRequired"]
            assert "unit" not in preview and "dropIn" not in preview and preview["endpoint"] == url.removesuffix("/v1")
            assert all(method == "GET" for method, _ in calls)

            call(port, "confirm-apply", alternative["id"], "f" * 48, status=422)
            live.update(context=262144)
            assert "changed" in call(port, "confirm-apply", alternative["id"], preview["confirmation"], status=422)["error"]
            assert all(method == "GET" for method, _ in calls)
            live.update(BASELINE)
            preview = call(port, "preview-apply", alternative["id"])["result"]
            configuration["wrong"] = True
            failed = call(port, "confirm-apply", alternative["id"], preview["confirmation"], status=422)
            after_failure = call(port, "state")["result"]
            assert "did not verify" in failed["error"] and after_failure["activeProfileId"] == baseline["id"], (failed, after_failure, calls)
            configuration["wrong"] = False

            preview = call(port, "preview-apply", alternative["id"])["result"]
            selected = call(port, "confirm-apply", alternative["id"], preview["confirmation"])["result"]
            assert selected["activeProfileId"] == alternative["id"] and selected["actual"]["parallel"] == 2
            assert [message for method, message in calls if method == "PUT"] == [
                {"context": BASELINE["context"], "slots": 2}, {"context": BASELINE["context"], "slots": 2},
            ]
            assert not call(port, "preview-apply", alternative["id"])["result"]["changeRequired"]

        with packaged_server(package, room, env, use_fixture_exchange=True) as port:
            retained = call(port, "state")["result"]
            assert retained["activeProfileId"] == alternative["id"]
            configuration["baseline"] = {"context": 524288, "slots": 1}
            preview = call(port, "preview-apply", baseline["id"])["result"]
            assert preview["mode"] == "restore" and preview["expected"] == {"contextTokens": 524288, "parallel": 1}
            restored = call(port, "confirm-apply", baseline["id"], preview["confirmation"])["result"]
            assert restored["activeProfileId"] == baseline["id"] and restored["actual"] == preview["expected"]
            assert calls[-1] == ("PUT", {"restore": True})

            configuration["overridden"] = True
            live.update(context=32768, slots=4)
            assert call(port, "state")["result"]["activeProfileId"] is None


def verify_hosted(package, room):
    profile = private_dir(room / "profile")
    exchange = private_dir(room / "exchange")
    trust = private_dir(room / "trust")
    put_private(exchange / "window-authority", OWNER.encode())
    env = private_env(room / "env") | {
        "ANTIMATTER_STATE_DIR": str(profile), "ANTIMATTER_FOLDER_EXCHANGE": str(exchange),
        "ANTIMATTER_CA_FILE": str(trust / "root.pem"),
    }
    model_path = "/engines/team" + MODEL_PATH
    calls = []
    live = dict(BASELINE)

    class Hosted(BaseHTTPRequestHandler):
        def log_message(self, *_):
            pass

        def do_GET(self):
            self.handle_profile(None)

        def do_PUT(self):
            assert self.headers["Content-Type"] == "application/json"
            self.handle_profile(json.loads(self.rfile.read(int(self.headers["Content-Length"]))))

        def handle_profile(self, intent):
            authorization = self.headers.get_all("Authorization")
            calls.append((self.command, self.path, authorization, intent))
            if self.path == "/redirect" + MODEL_PATH:
                self.send_response(307)
                self.send_header("Location", "/unexpected" + MODEL_PATH)
                self.send_header("Content-Length", "0")
                self.end_headers()
                return
            assert self.path == model_path
            assert authorization in ([f"Bearer {KEY}"], [f"Bearer {ROTATED}"])
            if intent is not None:
                live.update(BASELINE if intent == {"restore": True} else intent)
            raw = json.dumps({"ok": True, "id": MODEL, **live, "baseline": BASELINE, "overridden": live != BASELINE}).encode()
            self.send_response(200)
            self.send_header("Content-Type", "application/json")
            self.send_header("Content-Length", str(len(raw)))
            self.end_headers()
            self.wfile.write(raw)

    with tls_server(trust, Hosted, "DNS:localhost.localdomain") as (upstream, names):
        host = f"https://localhost.localdomain:{upstream}"
        with packaged_server(package, room, env, use_fixture_exchange=True) as port:
            def save_source(source, url, key, kind="beholdd", status=200):
                bridge(port, "providers:add", {
                    "id": source, "name": source, "kind": kind, "protocol": "openai-chat",
                    "baseUrl": url, "apiKey": key, "models": [{"id": MODEL, "name": MODEL}],
                }, status=status)

            def call(action, *args, source=SOURCE, model=MODEL, owner=OWNER, status=200):
                raw = json.dumps({"channel": PREFIX + action, "args": [source, model, *args, owner]})
                code, body = request(port, "POST", "/api/bridge", body=raw, headers={
                    "Origin": f"http://127.0.0.1:{port}", "Content-Type": "application/json",
                }, timeout=10)
                assert code == status and KEY.encode() not in body and ROTATED.encode() not in body, (action, code)
                return json.loads(body)

            save_source(SOURCE, host + "/engines/team/v1", KEY)
            save_source("profile-unrelated", host + "/unrelated", ROTATED)
            save_source("profile-generic", host + "/generic", KEY, kind="openai-compatible")
            save_source("profile-no-key", host + "/no-key", "", status=422)
            save_source("profile-wrong-tls-name", f"https://localhost:{upstream}/engines/team/v1", KEY)
            save_source("profile-redirect", host + "/redirect", KEY)
            call("capture", owner="f" * 48, status=403)
            call("capture", model="unknown-model", status=422)
            for source in ("profile-generic", "profile-wrong-tls-name"):
                assert not call("state", source=source)["result"]["supported"]
            assert not calls
            assert not call("state", source="profile-redirect")["result"]["supported"]
            assert calls == [("GET", "/redirect" + MODEL_PATH, [f"Bearer {KEY}"], None)]
            calls.clear()

            state = call("capture")["result"]
            assert state["captured"] and state["actual"]["parallel"] == 4
            alternative = next(row for row in state["profiles"] if row["parallel"] == 2)
            preview = call("preview-apply", alternative["id"])["result"]
            assert preview["endpoint"] == host + "/engines/team" and preview["changeRequired"]
            assert calls == [("GET", model_path, [f"Bearer {KEY}"], None)] * 2
            call("confirm-apply", alternative["id"], preview["confirmation"], source="profile-unrelated", status=422)
            bridge(port, "providers:credential-replace", {"id": SOURCE, "apiKey": ROTATED})
            call("confirm-apply", alternative["id"], preview["confirmation"], status=422)
            assert len(calls) == 2

            preview = call("preview-apply", alternative["id"])["result"]
            applied = call("confirm-apply", alternative["id"], preview["confirmation"])["result"]
            assert applied["activeProfileId"] == alternative["id"] and applied["actual"]["parallel"] == 2
            assert calls[2:] == [
                ("GET", model_path, [f"Bearer {ROTATED}"], None),
                ("GET", model_path, [f"Bearer {ROTATED}"], None),
                ("PUT", model_path, [f"Bearer {ROTATED}"], {"context": BASELINE["context"], "slots": 2}),
            ]
            assert "localhost.localdomain" in names
            stored = Path(bridge(port, "providers:storeInfo")["path"]).read_text(encoding="utf-8")
            assert KEY not in stored and ROTATED not in stored


if __name__ == "__main__":
    parser = ArgumentParser(description=__doc__)
    parser.add_argument("--package", type=Path, required=True)
    args = parser.parse_args()
    with TemporaryDirectory(prefix="antimatter-beholdd-profiles-") as directory:
        package = args.package.resolve(strict=True)
        room = Path(directory)
        verify(package, private_dir(room / "local"))
        verify_hosted(package, private_dir(room / "hosted"))
    print("Beholdd runtime profiles passed loopback and HTTPS capture, reviewed changes, key rotation, redirect refusal, and verified restore.")
