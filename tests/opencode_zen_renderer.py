#!/usr/bin/env python3
"""Add and use an OpenCode Zen model through the packaged renderer and private TLS."""

from argparse import ArgumentParser
from http.server import BaseHTTPRequestHandler
import json
from pathlib import Path
import socket
import subprocess
from tempfile import TemporaryDirectory

from elf_package import HOST, bridge, packaged_server, private_env
from hosted_chat import KEY, ZEN_LISTED_MODELS, ZEN_MODEL, tls_server
from movie_media import private_dir, put_private
from movie_workbench import OWNER
from remote_desktop_view import chromium


PROMPT = "Check the synthetic Zen connection."
REPLY = "The custom Zen model answered through Responses."
SERVED_MODEL = "fixture-unrelated-checkpoint"
PRESET = "OpenCode Zen (Responses)"
BASELINE = "fixture-baseline"


def verify(package, browser, root):
    assert [name for _index, name in socket.if_nameindex()] == ["lo"], (
        "Run the Zen renderer fixture in a loopback-only network namespace."
    )
    responses = []
    catalog_queries = []

    class Zen(BaseHTTPRequestHandler):
        def log_message(self, _format, *_args):
            pass

        def send_body(self, content_type, body):
            self.send_response(200)
            self.send_header("Content-Type", content_type)
            self.send_header("Content-Length", str(len(body)))
            self.end_headers()
            self.wfile.write(body)

        def do_GET(self):
            catalog_queries.append((self.path, self.headers.get("Authorization")))
            catalogs = {"/zen/v1/models": ZEN_LISTED_MODELS, "/baseline/v1/models": (BASELINE,)}
            if self.path not in catalogs or self.headers.get("Authorization") != f"Bearer {KEY}":
                self.send_error(400)
                return
            models = {"data": [{"id": model} for model in catalogs[self.path]]}
            self.send_body("application/json", json.dumps(models).encode())

        def do_POST(self):
            payload = json.loads(self.rfile.read(int(self.headers["Content-Length"])))
            responses.append((self.path, self.headers.get("Authorization"), payload))
            if self.path != "/zen/v1/responses" or self.headers.get("Authorization") != f"Bearer {KEY}":
                self.send_error(400)
                return
            events = (
                {"type": "response.output_text.delta", "delta": REPLY},
                {"type": "response.completed", "response": {"status": "completed", "model": SERVED_MODEL, "output": [
                    {"type": "message", "content": [{"type": "output_text", "text": REPLY}]},
                ]}},
            )
            self.send_body("text/event-stream", b"".join(b"data: " + json.dumps(item).encode() + b"\n\n" for item in events))

    profile = private_dir(root / "profile")
    exchange = private_dir(root / "window")
    put_private(exchange / "window-authority", OWNER.encode())
    env = private_env(root / "runtime") | {
        "ANTIMATTER_STATE_DIR": str(profile), "ANTIMATTER_FOLDER_EXCHANGE": str(exchange),
        "ANTIMATTER_CA_FILE": str(root / "root.pem"),
    }
    with tls_server(root, Zen) as (endpoint, server_names), \
            packaged_server(package, root, env, use_fixture_exchange=True) as port, chromium(root, browser) as debugger:
        bridge(port, "setup:complete")
        # Start with a different model so the UI must explicitly select the new Zen profile.
        bridge(port, "providers:add", {
            "id": BASELINE, "kind": "openai", "protocol": "openai-responses", "apiKey": KEY,
            "name": "Fixture baseline", "baseUrl": f"https://localhost:{endpoint}/baseline/v1",
            "models": [{"id": BASELINE, "name": "Fixture baseline"}],
        })
        bridge(port, "model:set", BASELINE, BASELINE)
        loopback = f"https://localhost:{endpoint}/zen/v1"
        subprocess.run([
            package / "vendor/nodejs/bin/node", Path(__file__).with_suffix(".mjs"),
            debugger, f"http://{HOST}:{port}/",
            json.dumps({"owner": OWNER, "endpoint": loopback, "preset": PRESET, "key": KEY, "model": ZEN_MODEL,
                        "listed": ZEN_LISTED_MODELS, "prompt": PROMPT, "reply": REPLY, "served": SERVED_MODEL}),
        ], check=True, env=env, timeout=85)
        source, = [entry for entry in bridge(port, "providers:list") if entry["kind"] == "opencode-zen"]
        assert (source["kind"], source["protocol"], source["name"], source["baseUrl"]) == (
            "opencode-zen", "openai-responses", PRESET, loopback,
        )
        model, = source["models"]
        assert model["id"] == ZEN_MODEL and model["manuallyDeclared"] is True
        assert bridge(port, "model:get") == {"providerId": source["id"], "modelId": ZEN_MODEL}
        assert ("/zen/v1/models", f"Bearer {KEY}") in catalog_queries
        assert set(catalog_queries) <= {(f"/{name}/v1/models", f"Bearer {KEY}") for name in ("zen", "baseline")}
        (route, key, body), = responses
        assert (route, key) == ("/zen/v1/responses", f"Bearer {KEY}")
        assert body["model"] == ZEN_MODEL and body["stream"] is True and body["store"] is False
        assert "messages" not in body and body["input"][-1] == {"role": "user", "content": PROMPT}
        assert server_names and set(server_names) == {"localhost"}
        assert KEY.encode() not in (profile / "local-providers.json").read_bytes()
    print("Packaged Zen preset selected a custom model and rendered its Responses reply and model substitution warning.")


if __name__ == "__main__":
    parser = ArgumentParser(
        description=__doc__,
        epilog="Run in a private network namespace with unshare -Urn and enable its lo interface.",
    )
    parser.add_argument("--package", type=Path, required=True)
    parser.add_argument("--browser", default="/usr/bin/google-chrome")
    args = parser.parse_args()
    with TemporaryDirectory(prefix="antimatter-zen-renderer-") as room:
        verify(args.package.resolve(strict=True), args.browser, Path(room))
