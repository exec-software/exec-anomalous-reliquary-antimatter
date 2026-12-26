"""Check the Model Library bridge against a parent-owned loopback model endpoint."""

import contextlib
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
import json
import stat
import tempfile
import threading

from smoke import bridge, serve


class ModelEndpoint(BaseHTTPRequestHandler):
    def do_GET(self):
        self.server.paths.append((self.path, self.headers.get("Authorization")))
        body = json.dumps({"object": "list", "data": self.server.models}).encode()
        if self.server.response_status != 200:
            body = self.server.response_body
        self.send_response(self.server.response_status)
        if self.server.response_status == 302:
            self.send_header("Location", "/v1/should-not-follow")
        self.send_header("Content-Type", "application/json")
        self.send_header("Content-Length", str(len(body)))
        self.end_headers()
        self.wfile.write(body)

    def log_message(self, *_args):
        pass


@contextlib.contextmanager
def model_endpoint():
    with ThreadingHTTPServer(("127.0.0.1", 0), ModelEndpoint) as server:
        server.paths = []
        server.models = []
        server.response_status = 200
        server.response_body = b""
        worker = threading.Thread(target=server.serve_forever, daemon=True)
        worker.start()
        try:
            yield server
        finally:
            server.shutdown()
            worker.join(timeout=5)


def main():
    with tempfile.TemporaryDirectory(prefix="antimatter-provider-") as folder:
        profile = Path(folder) / "profile"
        with model_endpoint() as endpoint, serve(profile) as port:
            address = f"http://127.0.0.1:{endpoint.server_port}"
            options = {"baseUrl": address + "/", "protocol": "openai-chat"}
            endpoint.models = [
                {"id": "mini", "display_name": "Mini", "loaded": True,
                 "capabilities": ["completion", "vision"], "meta": {"n_ctx": 8192},
                 "execution_limits": {"max_evaluated_tokens": None}},
                {"id": "small", "context_window": "4096"},
            ]

            assert bridge(port, "providers:list") == []
            assert bridge(port, "model:get") is None
            store = bridge(port, "providers:storeInfo")
            state_file = Path(store["path"])
            assert store["credentialsSupported"] is True
            assert store["credentialStorage"] == "session"
            assert store["encrypted"] is False
            assert state_file.parent == profile
            assert not state_file.exists()

            for forbidden in [
                {**options, "baseUrl": address.replace("127.0.0.1", "localhost")},
                {**options, "baseUrl": "http://127.0.0.1/v1"},
                {**options, "baseUrl": address.replace("127.0.0.1", "user@127.0.0.1")},
                {**options, "baseUrl": address + "/v1?ignored=1"},
                {**options, "baseUrl": address + "/v1/../models"},
                {**options, "apiKey": "fixture credential"},
                {**options, "protocol": "openai-responses"},
            ]:
                bridge(port, "providers:probe", forbidden, status=422)
            assert endpoint.paths == []

            discovered = bridge(port, "providers:probe", options)
            assert discovered["ok"] is True
            assert discovered["latencyMs"] >= 0
            assert discovered["models"] == [
                {"id": "mini", "name": "Mini", "loaded": True, "vision": True,
                 "contextWindow": 8192, "maxEvaluatedTokens": None},
                {"id": "small", "name": "small", "contextWindow": 4096},
            ]
            source_id = "local-provider-fixture"
            config = {
                **options, "id": source_id, "name": "Local fixture", "apiKey": "",
                "kind": "llama-cpp", "models": discovered["models"], "supportsStreaming": True,
            }
            saved = bridge(port, "providers:add", config)
            assert saved["baseUrl"] == address + "/v1"
            assert saved["credentialConfigured"] is False
            assert "apiKey" not in saved
            assert "loaded" not in saved["models"][0]
            assert saved["models"][0]["deployment"] == "local"
            assert bridge(port, "providers:list") == [saved]
            assert stat.S_IMODE(state_file.stat().st_mode) == 0o600
            bridge(port, "providers:add", config, status=422)

            first_choice = {"providerId": source_id, "modelId": "mini"}
            assert bridge(port, "model:set", source_id, "mini", None) == first_choice
            assert bridge(port, "model:get") == first_choice
            bridge(port, "model:set", source_id, "unknown", status=422)
            assert bridge(port, "providers:readiness", source_id)["state"] == "ready"

            endpoint.response_status = 302
            assert bridge(port, "providers:test", source_id)["ok"] is False
            endpoint.response_status = 503
            endpoint.response_body = b'{"message":"Loading model"}'
            assert bridge(port, "providers:readiness", source_id)["state"] == "loading"
            assert bridge(port, "providers:refresh", source_id)["ok"] is False
            assert bridge(port, "model:get") == first_choice
            assert bridge(port, "providers:list") == [saved]
            endpoint.response_status = 200

            endpoint.models = []
            assert bridge(port, "providers:refresh", source_id)["ok"] is True
            assert bridge(port, "providers:list") == [saved]
            endpoint.models = [{"id": "small", "n_ctx": 6144}, {"id": "new"}]
            tested = bridge(port, "providers:test", source_id)
            assert [item["id"] for item in tested["models"]] == ["small", "new"]
            assert bridge(port, "providers:list") == [saved]
            assert bridge(port, "providers:refresh", source_id)["ok"] is True
            refreshed = bridge(port, "providers:list")[0]
            assert [item["id"] for item in refreshed["models"]] == ["small", "new"]
            assert refreshed["models"][0]["contextWindow"] == 6144
            assert bridge(port, "model:get") == {"providerId": source_id, "modelId": ""}
            second_choice = {"providerId": source_id, "modelId": "small"}
            assert bridge(port, "model:set", source_id, "small", None) == second_choice
            assert endpoint.paths and set(endpoint.paths) == {("/v1/models", None)}

        with serve(profile) as port:
            assert bridge(port, "providers:list") == [refreshed]
            assert bridge(port, "model:get") == second_choice
            assert bridge(port, "providers:delete", source_id) is True
            assert bridge(port, "providers:list") == []
            assert bridge(port, "model:get") is None
            assert bridge(port, "providers:readiness", source_id)["state"] == "unreachable"
        assert json.loads(state_file.read_bytes()) == {"version": 1, "sources": [], "choice": None}
    print("Local Model Library connection, refresh, readiness, selection, and restart passed.")


if __name__ == "__main__":
    main()
