"""Exercise approved chat image looks over pinned-test HTTPS without public network traffic."""

from argparse import ArgumentParser
from hashlib import sha256
from http.server import BaseHTTPRequestHandler
import json
from pathlib import Path
from tempfile import TemporaryDirectory

from chat_partial_recovery import prepare
from elf_package import bridge, packaged_server, private_env, request
from hosted_chat import KEY, ROTATED, tls_server
from local_chat import add_source, wait_for_update
from movie_media import private_dir, put_private
from movie_workbench import OWNER
from vulkan_image_look import PAGE, PARENT, PNG, URI, outer_model
from workspace_bridge import create_threads


MODEL = "configured-vision-fixture"
DESCRIPTION = "Vision returned a small teal fixture."


def verify(package, room):
    received = []
    probes = []
    legacy_can_see = True
    trust = private_dir(room / "trust")
    profile = private_dir(room / "profile")
    exchange = private_dir(room / "exchange")
    put_private(exchange / "window-authority", OWNER.encode())

    class Vision(BaseHTTPRequestHandler):
        def log_message(self, *_):
            pass

        def reply(self, result, status=200):
            data = json.dumps(result).encode()
            self.send_response(status)
            self.send_header("Content-Type", "application/json")
            self.send_header("Content-Length", str(len(data)))
            self.end_headers()
            self.wfile.write(data)

        def do_GET(self):
            if self.path == "/look/v1/models":
                return self.reply({"data": [{"id": MODEL, "capabilities": ["vision"]}]})
            probes.append(self.path)
            assert self.headers["Authorization"] == f"Bearer {ROTATED}"
            assert self.headers.get("Content-Length", "0") == "0"
            if self.path == "/redirect/props":
                self.send_response(302)
                self.send_header("Location", "/unexpected/props")
                self.send_header("Content-Length", "0")
                self.end_headers()
                return
            assert self.path == "/legacy/props", self.path
            self.reply({"modalities": {"vision": legacy_can_see}})

        def do_POST(self):
            assert self.path in ("/look/v1/chat/completions", "/legacy/v5/chat/completions")
            assert self.headers["Authorization"] in [f"Bearer {KEY}", f"Bearer {ROTATED}"]
            assert self.headers["Content-Type"] == "application/json"
            body = json.loads(self.rfile.read(int(self.headers["Content-Length"])))
            assert body["model"] == MODEL and body["stream"] is False and "tools" not in body
            blocks = body["messages"][1]["content"]
            assert blocks == [{"type": "text", "text": "Which color?"},
                              {"type": "image_url", "image_url": {"url": URI}}]
            assert KEY not in json.dumps(body) and ROTATED not in json.dumps(body)
            received.append(body)
            self.reply({"model": MODEL, "choices": [{"message": {"content": DESCRIPTION}}]})

    with tls_server(trust, Vision, "DNS:localhost.localdomain") as (vision, sni), outer_model() as (endpoint, plans, receipts):
        url = f"https://localhost.localdomain:{vision}/look/v1"
        env = private_env(room / "env") | {
            "ANTIMATTER_STATE_DIR": str(profile), "ANTIMATTER_FOLDER_EXCHANGE": str(exchange),
            "ANTIMATTER_CA_FILE": str(trust / "root.pem"),
        }
        with packaged_server(package, room, env, use_fixture_exchange=True) as port:
            create_threads(port, "primary", "stranger")
            parent = add_source(port, endpoint, PARENT)
            bridge(port, "providers:model-update", parent["id"], PARENT, {"name": PARENT, "vision": False})
            assert bridge(port, "chat:renderer-ready", OWNER, PAGE)
            source = {
                "id": "hosted-vision", "kind": "openai-compatible", "protocol": "openai-chat",
                "name": "Hosted Test Vision", "baseUrl": url, "apiKey": KEY,
                "models": [{"id": MODEL, "name": MODEL, "vision": True}], "supportsStreaming": True,
            }
            assert bridge(port, "providers:add", source)["id"] == source["id"]
            status, raw = request(port, "POST", "/api/chat-image", body=PNG, headers={
                "Origin": f"http://127.0.0.1:{port}", "Content-Type": "application/octet-stream",
                "X-Antimatter-Window": OWNER, "X-Antimatter-Operation": "save",
            })
            assert status == 200, raw
            attachment = json.loads(raw)["result"] | {"name": "Private fixture.png"}
            asset_id = sha256(PNG).hexdigest()
            assert attachment["imageAssetId"] == asset_id
            state = bridge(port, "conversations:load")
            primary = next(row for row in state["threads"] if row["id"] == "primary")
            primary["accessMode"] = "full"
            primary["messages"].append({"id": "asset-owner", "role": "user", "content": "", "attachments": [attachment]})
            bridge(port, "conversations:save", state)

            def start(label, mode="ask", thread="primary", target=asset_id, offered=True):
                plans[label] = (f"chat-image:{target}", offered)
                pending = prepare(port, parent, label, label, thread)
                pending["accessMode"] = mode
                return bridge(port, "chat:stream", pending, OWNER, PAGE)

            def completed(token):
                update = wait_for_update(port, token, 0, lambda value: value["phase"] != "running")
                assert update["phase"] == "complete", update
                assert KEY not in json.dumps(update) and ROTATED not in json.dumps(update) and URI not in json.dumps(update)

            def pending_for(token, name="Hosted Test Vision", base=url):
                def pending(update):
                    return any(item["kind"] == "tool" and json.loads(item["content"])["awaitingApproval"] for item in update["events"])
                update = wait_for_update(port, token, 0, pending)
                held = next(json.loads(item["content"]) for item in update["events"] if item["kind"] == "tool"
                            and json.loads(item["content"])["awaitingApproval"])
                assert name in held["caution"] and MODEL in held["caution"] and base in held["caution"]
                assert URI not in json.dumps(held) and KEY not in json.dumps(held)
                return held["approvalId"]

            def decide(token, approval, accepted, *authority):
                return bridge(port, "tools:approve", token["id"], token["receipt"], approval, accepted, *authority)

            completed(start("read-only", "read"))
            assert "requires individual approval" in receipts["read-only"] and not received
            completed(start("forged-asset", target="a" * 64))
            assert "unavailable" in receipts["forged-asset"] and not received
            completed(start("unrelated-chat", thread="stranger", offered=False))
            assert not received
            full = start("full-denied", "full")
            approval = pending_for(full)
            assert not decide(full, approval, True)
            assert not decide(full, approval, True, OWNER, "wrong-page")
            assert decide(full, approval, False, OWNER, PAGE)
            completed(full)
            assert not received and DESCRIPTION not in receipts["full-denied"]
            allowed = start("ask-approved")
            approval = pending_for(allowed)
            assert not received
            assert decide(allowed, approval, True, OWNER, PAGE)
            completed(allowed)
            assert len(received) == 1 and DESCRIPTION in receipts["ask-approved"]
            assert sni and set(sni) == {"localhost.localdomain"}

            obsolete = start("destination-changed")
            approval = pending_for(obsolete)
            bridge(port, "providers:credential-replace", {"id": source["id"], "apiKey": ROTATED})
            decide(obsolete, approval, True, OWNER, PAGE)
            completed(obsolete)
            assert len(received) == 1 and "destination changed" in receipts["destination-changed"]

            bridge(port, "providers:model-update", source["id"], MODEL, {"name": MODEL, "vision": False})
            authority = f"https://localhost.localdomain:{vision}"
            for sid, name, path, models in (
                ("text-only-vision", "Text-only Vision", "/false/v1",
                 [{"id": MODEL, "name": MODEL, "vision": False}]),
                ("multi-model-vision", "Multi-model Vision", "/multiple/v1",
                 [{"id": MODEL, "name": MODEL}, {"id": PARENT, "name": PARENT}]),
                ("redirect-vision", "Redirecting Vision", "/redirect/v2",
                 [{"id": MODEL, "name": MODEL}]),
                ("legacy-vision", "Legacy Vision", "/legacy/v5",
                 [{"id": MODEL, "name": MODEL}]),
            ):
                bridge(port, "providers:add", source | {
                    "id": sid, "name": name, "baseUrl": authority + path, "apiKey": ROTATED, "models": models,
                })
            legacy = start("legacy-per-call-review", "full")
            approval = pending_for(legacy, "Legacy Vision", authority + "/legacy/v5")
            assert probes == ["/redirect/props", "/legacy/props"], probes
            assert len(received) == 1
            assert decide(legacy, approval, True, OWNER, PAGE)
            completed(legacy)
            assert len(received) == 2 and DESCRIPTION in receipts["legacy-per-call-review"]

            legacy_can_see = False
            completed(start("no-vision-after-probes"))
            assert probes == ["/redirect/props", "/legacy/props"] * 2, probes
            assert len(received) == 2 and "No configured vision source confirmed" in receipts["no-vision-after-probes"]


if __name__ == "__main__":
    parser = ArgumentParser(description=__doc__)
    parser.add_argument("--package", type=Path, required=True)
    args = parser.parse_args()
    with TemporaryDirectory(prefix="antimatter-hosted-vision-") as temporary:
        verify(args.package.resolve(strict=True), Path(temporary))
    print("Approved hosted vision used only the named TLS destination and the image attached to the active chat.")
