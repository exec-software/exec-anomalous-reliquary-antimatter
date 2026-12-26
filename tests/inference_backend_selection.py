#!/usr/bin/env python3
"""Switch local inference backends from the packaged Models settings."""

from argparse import ArgumentParser
import json
from pathlib import Path
import subprocess
import sys
from tempfile import TemporaryDirectory

from agent_tasks import application
from desktop_window_actions import until
from elf_package import HOST, bridge, require_port_closed, unused_port
from inference_servers import SERVER as BEHOLDD, control, fixture_installation
from llama_vulkan import FIXTURE, ID, MODEL
from llama_vulkan_chat import CHAT_HANDLER
from movie_media import private_dir, put_private
from movie_workbench import OWNER
from remote_desktop_view import chromium
from workspace_bridge import create_threads


PROMPT = "Use the selected local backend."
BEHOLDD_MODEL = "fixture-model"


def verify(package, room, browser, baseline):
    beholdd_port, vulkan_port = unused_port(), unused_port()
    _, _, environment = fixture_installation(room, beholdd_port)
    profile = private_dir(room / "profile")
    vendor = private_dir(room / "Vulkan distribution")
    runtime = private_dir(vendor / "runtime")
    model = room / "Synthetic checkpoint.gguf"
    model.write_bytes(b"GGUF synthetic fixture; no model data")
    executable = runtime / "llama-server"
    executable.write_text(f"#!{sys.executable}\n" + FIXTURE.replace(
        "class Handler(BaseHTTPRequestHandler):", "class Handler(BaseHTTPRequestHandler):" + CHAT_HANDLER))
    executable.chmod(0o700)
    environment.update(ANTIMATTER_LLAMA_VULKAN_VENDOR=str(vendor), ANTIMATTER_LLAMA_VULKAN_MODEL=str(model),
                       ANTIMATTER_LLAMA_VULKAN_BINARY="", ANTIMATTER_LLAMA_VULKAN_PORT=str(vulkan_port))
    # A previously registered Beholdd card, using the same private format as the managed inventory.
    native_source = {"id": BEHOLDD, "name": "Beholdd (native)", "kind": "beholdd", "protocol": "openai-chat",
                     "baseUrl": f"http://{HOST}:{beholdd_port}/v1", "createdAt": 500, "supportsStreaming": True,
                     "requiresCredential": False, "models": [{"id": BEHOLDD_MODEL, "name": "Fixture model", "deployment": "local"}]}
    put_private(profile / "local-providers.json", json.dumps({"version": 1, "sources": [native_source], "choice": None}).encode())

    with application(package, room / "initial", profile, extra_env=environment) as (port, _):
        create_threads(port, "primary")
        bridge(port, "setup:complete")
        native = control(port, "start", BEHOLDD)
        assert native["ready"] and native["ownership"] == "app"

        def inventory():
            sources = bridge(port, "providers:list")
            return sources if {BEHOLDD, ID} <= {source["id"] for source in sources} else None

        sources = until(inventory, "both managed backends registered", timeout=20)
        names = {source["id"]: source["name"] for source in sources}
        original = {"providerId": BEHOLDD, "modelId": BEHOLDD_MODEL}
        assert bridge(port, "model:set", BEHOLDD, BEHOLDD_MODEL) == original
        bridge(port, "providers:add", {"id": "workload-unrelated", "name": "Unrelated endpoint", "kind": "openai-compatible",
            "baseUrl": f"http://{HOST}:1/v1", "protocol": "openai-chat", "models": [{"id": "unrelated", "name": "Unrelated"}]})
        fixture = {"owner": OWNER, "beholdd": names[BEHOLDD], "vulkan": names[ID], "prompt": PROMPT, "baseline": baseline,
                   "original": original, "selected": {"providerId": ID, "modelId": MODEL}}
        with chromium(room, browser) as debugger:
            subprocess.run(["node", Path(__file__).with_suffix(".mjs"), debugger, f"http://{HOST}:{port}/", json.dumps(fixture)],
                           check=True, timeout=65)

        if baseline:
            assert bridge(port, "model:get") == original and not list(runtime.glob("record-*"))
            return
        assert bridge(port, "model:get") == fixture["selected"]
        assert (room / f"stopped-{native['pid']}").is_file()
        require_port_closed(beholdd_port)
        [chat] = runtime.glob("chat-*")
        posts = [json.loads(row) for row in chat.read_text().splitlines()]
        assert posts == [{
            "prompt": PROMPT, "authorized": True, "path": "/v1/chat/completions", "thinking": {},
        }], posts
    require_port_closed(vulkan_port)

    with application(package, room / "reopened", profile, extra_env=environment) as (port, _):
        assert bridge(port, "model:get") == fixture["selected"]
        rows = bridge(port, "inference-servers:list")
        assert all(not row["running"] for row in rows)


if __name__ == "__main__":
    parser = ArgumentParser(description=__doc__)
    parser.add_argument("--package", type=Path, required=True)
    parser.add_argument("--browser", required=True)
    parser.add_argument("--baseline", action="store_true")
    options = parser.parse_args()
    with TemporaryDirectory(prefix="am-switch-backend-") as folder:
        verify(options.package.resolve(strict=True), Path(folder), options.browser, options.baseline)
    print("Both managed backends were registered, but the baseline selector was hidden." if options.baseline else
          "The inference settings selected the live Chat backend, deferred startup until the first turn, and saved the choice across restart.")
