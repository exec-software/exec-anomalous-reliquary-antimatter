"""Exercise packaged Chat image editing with a private Chromium and loopback hosted model."""

from argparse import ArgumentParser
from base64 import b64encode
from http.server import BaseHTTPRequestHandler
import json
from pathlib import Path
import subprocess
from tempfile import TemporaryDirectory

from agent_tasks import application
from elf_package import HOST, bridge, request
from hosted_chat import KEY, tls_server
from image_preview import choose, image, request as workspace_image
from movie_media import private_dir
from movie_workbench import OWNER
from remote_desktop_view import chromium
from workspace_bridge import create_threads


MODEL = "image-editor-hosted-fixture"
PRIMARY = "image-editor-conversation"
OTHER = "unrelated-image-editor-conversation"
OTHER_DRAFT = "Unrelated private draft."
TITLE = "sealed-raster.png"
PROMPT = "Keep this draft."
COMMENT = "The cyan marks identify the area to review."
FINAL = "Fixture image-edit reply."
PRIVATE_TOOL = "Private saved workspace tool record."
RASTER = image(64, 40)


def verify(package, room, chrome):
    seen = []
    trust = private_dir(room / "trust")
    profile = private_dir(room / "profile")
    workspace = private_dir(room / "confirmed")
    outside = private_dir(room / "unconfirmed")
    (workspace / "workspace-chart.png").write_bytes(RASTER)
    (outside / "outside-chart.png").write_bytes(RASTER)

    class Hosted(BaseHTTPRequestHandler):
        def log_message(self, *_):
            pass

        def payload(self, mime, body):
            self.send_response(200)
            self.send_header("Content-Type", mime)
            self.send_header("Content-Length", str(len(body)))
            self.end_headers()
            self.wfile.write(body)

        def do_GET(self):
            assert self.path == "/v1/models"
            self.payload("application/json", json.dumps({"data": [{"id": MODEL}]}).encode())

        def do_POST(self):
            assert self.path == "/v1/chat/completions"
            assert self.headers["Authorization"] == f"Bearer {KEY}"
            seen.append(json.loads(self.rfile.read(int(self.headers["Content-Length"]))))
            chunks = [
                {"choices": [{"delta": {"content": FINAL}, "finish_reason": None}]},
                {"choices": [{"delta": {}, "finish_reason": "stop"}]},
            ]
            self.payload("text/event-stream", b"".join(
                b"data: " + json.dumps(chunk).encode() + b"\n\n" for chunk in chunks) + b"data: [DONE]\n\n")

    with tls_server(trust, Hosted, "DNS:localhost.localdomain") as (upstream_port, server_names):
        with application(package, room / "server", profile,
                         extra_env={"ANTIMATTER_CA_FILE": str(trust / "root.pem")}) as (port, _):
            bridge(port, "setup:complete")
            create_threads(port, PRIMARY, OTHER)
            choose(port, room / "server/exchange", PRIMARY, workspace)
            provider = bridge(port, "providers:add", {
                "id": "hosted-image-editor", "kind": "openai-compatible", "protocol": "openai-chat",
                "name": "Private hosted fixture", "baseUrl": f"https://localhost.localdomain:{upstream_port}/v1",
                "apiKey": KEY, "models": [{"id": MODEL, "name": MODEL, "vision": False}],
                "supportsStreaming": True,
            })

            upload_headers = {
                "Origin": f"http://{HOST}:{port}", "Content-Type": "application/octet-stream",
                "X-Antimatter-Window": OWNER, "X-Antimatter-Operation": "save",
            }
            status, raw = request(port, "POST", "/api/chat-image", body=RASTER, headers=upload_headers)
            assert status == 200, raw
            attachment = json.loads(raw)["result"] | {"name": TITLE}
            asset_id = attachment["imageAssetId"]

            stored = bridge(port, "conversations:load")
            primary = next(thread for thread in stored["threads"] if thread["id"] == PRIMARY)
            unrelated = next(thread for thread in stored["threads"] if thread["id"] == OTHER)
            primary.update(title="Image editor fixture", providerId=provider["id"], modelId=MODEL, messages=[
                {"id": "sent-fixture-image", "role": "user", "content": "Review this private attachment.",
                 "attachments": [attachment]},
                {"id": "fixture-workspace-image", "role": "assistant", "content": "", "meta": {
                    "createdAt": 1, "finishedAt": 2, "tools": [{
                        "callId": "workspace-figure", "serverId": "antimatter.workspace",
                        "toolName": "preview_image", "args": json.dumps({"path": "workspace-chart.png"}),
                        "result": PRIVATE_TOOL, "status": "done", "tier": "read",
                        "preview": {"kind": "image", "target": "workspace-chart.png",
                                    "title": "Workspace figure", "workspace": str(workspace)},
                    }],
                }},
            ])
            unrelated["title"] = "Unrelated image editor fixture"
            stored["drafts"][OTHER] = {"text": OTHER_DRAFT, "attachments": []}
            bridge(port, "conversations:save", stored)

            wrong_owner, _ = request(port, "POST", "/api/bridge", body=json.dumps({
                "channel": "chat-attachments:image-preview", "args": [asset_id, "f" * 48],
            }), headers={"Origin": f"http://{HOST}:{port}", "Content-Type": "application/json"})
            assert wrong_owner == 403
            assert workspace_image(port, OWNER, "outside-chart.png", str(outside))[0] == 422

            expected = {"asset": asset_id, "thread": PRIMARY, "other": OTHER, "title": TITLE,
                        "prompt": PROMPT, "comment": COMMENT, "final": FINAL}
            node = package / "vendor/nodejs/bin/node"
            with chromium(room, chrome) as debugger:
                subprocess.run([
                    node, Path(__file__).with_suffix(".mjs"), debugger, f"http://{HOST}:{port}/",
                    OWNER, json.dumps(expected),
                ], check=True, timeout=90)

            assert len(seen) == 1 and server_names and set(server_names) == {"localhost.localdomain"}
            assert all(isinstance(message["content"], str) for message in seen[0]["messages"])
            forwarded = json.dumps(seen[0])
            assert "data:image" not in forwarded and b64encode(RASTER).decode() not in forwarded
            assert "image_url" not in forwarded and OTHER_DRAFT not in forwarded and PRIVATE_TOOL not in forwarded
            assert PROMPT in forwarded and COMMENT in forwarded
            persisted = bridge(port, "conversations:load")
            unrelated = next(thread for thread in persisted["threads"] if thread["id"] == OTHER)
            assert not unrelated["messages"] and persisted["drafts"][OTHER] == {"text": OTHER_DRAFT, "attachments": []}
            main = next(thread for thread in persisted["threads"] if thread["id"] == PRIMARY)
            edited = next(message for message in main["messages"] if message["content"] == PROMPT + "\n\n" + COMMENT)
            assert sorted(item["name"] for item in edited["attachments"]) == [
                "sealed-raster-marked.png", "sealed-raster-resized.png", "sealed-raster.png"]


if __name__ == "__main__":
    parser = ArgumentParser(description=__doc__)
    parser.add_argument("--package", required=True, type=lambda path: Path(path).resolve(strict=True))
    parser.add_argument("--chrome", default="/usr/bin/google-chrome")
    args = parser.parse_args()
    with TemporaryDirectory(prefix="am-chat-image-editor-") as temporary:
        verify(args.package, Path(temporary), args.chrome)
    print("Packaged Chat verified original preview, markup, comment, resize, draft recovery, and private hosted payload.")
