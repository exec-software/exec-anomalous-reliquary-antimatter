#!/usr/bin/env python3
"""Qualify legacy path registration with disposable localhost health listeners."""

import argparse
from contextlib import contextmanager, ExitStack
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
import json
from pathlib import Path
import tempfile
from threading import Thread, Event

from catalog_downloads import FILENAME, METADATA_CONTENT, choose, download_origin, find, paths
from desktop_window_actions import until
from elf_package import packaged_server, private_env
from smoke import bridge

INVENTORY = "synthetic-server-model"


@contextmanager
def endpoint(mode):
    state = {"mode": mode, "requests": [], "started": Event(), "release": Event()}

    class Server(BaseHTTPRequestHandler):
        def do_GET(self):
            state["requests"].append(("GET", self.path, dict(self.headers)))
            mode = state["mode"]
            if self.path == "/v1/models":
                answer = {"object": "list", "data": [{"id": INVENTORY, "context_length": 12000}]}
            elif self.path == "/health":
                if mode == "redirect":
                    self.send_response(303)
                    self.send_header("Location", "/followed-redirect")
                    self.send_header("Content-Length", "0")
                    self.end_headers()
                    return
                if mode == "hold":
                    state["started"].set()
                    state["release"].wait(3)
                answer = {"engine": "legacy-fixture"} if mode in ("legacy", "hold") else {"status": "ok"}
                if mode == "oversized":
                    answer = {"engine": "x" * 17000}
            else:
                answer = {"engine": "an unexpected request must never qualify"}
            content = json.dumps(answer).encode()
            self.send_response(200)
            self.send_header("Content-Type", "application/json")
            self.send_header("Content-Length", str(len(content)))
            self.end_headers()
            try:
                self.wfile.write(content)
            except BrokenPipeError:
                pass

        def do_POST(self):
            state["requests"].append(("POST", self.path, dict(self.headers)))
            self.send_response(500)
            self.end_headers()

        def log_message(self, *_):
            pass

    with ThreadingHTTPServer(("127.0.0.1", 0), Server) as server:
        thread = Thread(target=server.serve_forever)
        thread.start()
        try:
            yield server.server_port, state
        finally:
            state["release"].set()
            server.shutdown()
            thread.join(timeout=5)


def add_source(port, identifier, destination, kind="beholdd"):
    return bridge(port, "providers:add", {
        "id": identifier, "name": identifier, "kind": kind, "protocol": "openai-chat",
        "baseUrl": f"http://127.0.0.1:{destination}/v1", "apiKey": "",
        "models": [{"id": INVENTORY, "name": "Server title", "contextWindow": 12000}],
    })


def source(port, name):
    return next(row for row in bridge(port, "providers:list") if row["id"] == name)


def registered(port, download_id, expected):
    def complete(item):
        actual = {row["sourceId"]: row["status"] for row in item["registrations"] if row["target"] == "external"}
        return actual == expected
    return find(port, download_id, complete, timeout=22)


def owners(profile, source_id):
    document = json.loads((profile / "local-providers.json").read_bytes())
    row = next(item for item in document["sources"] if item["id"] == source_id)
    return {item["id"]: item.get("hubDownloadId") for item in row["models"]}


def verify(package, root):
    profile = root / "profile"
    trust = root / "tls"
    trust.mkdir(mode=0o700)
    with ExitStack() as stack:
        primary, primary_log = stack.enter_context(endpoint("legacy"))
        old, old_log = stack.enter_context(endpoint("legacy"))
        new, new_log = stack.enter_context(endpoint("v2"))
        redirect, redirect_log = stack.enter_context(endpoint("redirect"))
        oversized, large_log = stack.enter_context(endpoint("oversized"))
        managed, managed_log = stack.enter_context(endpoint("legacy"))
        unrelated, unrelated_log = stack.enter_context(endpoint("legacy"))
        reconfigured, reconfigured_log = stack.enter_context(endpoint("hold"))
        upstream, _, _, choices, _, _ = stack.enter_context(download_origin(
            trust, payloads={"Tamper": METADATA_CONTENT, "RemovedDuringProbe": METADATA_CONTENT, "SourceReplaced": METADATA_CONTENT}))
        choices.update({"Tamper": "complete", "RemovedDuringProbe": "complete", "SourceReplaced": "complete"})
        env = private_env(root / "runtime") | {
            "ANTIMATTER_TEST_CATALOG_PORT": str(upstream),
            "ANTIMATTER_CA_FILE": str(trust / "root.pem"),
            "ANTIMATTER_STATE_DIR": str(profile),
            "ANTIMATTER_BEHOLDD_PORT": str(managed),
        }
        with packaged_server(package, root, env) as port:
            add_source(port, "legacy", primary)
            add_source(port, "modern", new)
            add_source(port, "redirect", redirect)
            add_source(port, "large", oversized)
            add_source(port, "managed", managed)
            add_source(port, "unrelated", unrelated, "llama-cpp")
            bridge(port, "providers:add", {"id": "invalid", "name": "invalid", "kind": "beholdd",
                "baseUrl": f"http://localhost:{primary}/v1", "protocol": "openai-chat", "models": []}, status=422)
            bridge(port, "providers:add", {"id": "keyed", "name": "keyed", "kind": "beholdd",
                "baseUrl": f"http://127.0.0.1:{primary}/v1", "protocol": "openai-chat", "apiKey": "fixture-key", "models": []}, status=422)
            identity = choose(port, "Facts")
            checkpoint = paths(profile, identity)[0]
            add_source(port, "manual", old)
            bridge(port, "providers:model-declare", "manual", {"id": str(checkpoint), "name": "Keep this exact alias",
                "contextWindow": 7000, "hubDownloadId": identity})
            external = {"legacy": "registered", "manual": "registered", "modern": "unsupported", "redirect": "failed", "large": "failed"}
            match = registered(port, identity, external)
            assert match["path"] == str(checkpoint) and checkpoint.read_bytes() == METADATA_CONTENT
            assert all(row["modelId"] == str(checkpoint) for row in match["registrations"] if row["target"] == "external" and row["status"] == "registered")
            assert owners(profile, "legacy")[str(checkpoint)] == identity
            assert owners(profile, "manual")[str(checkpoint)] is None
            automatic = next(row for row in source(port, "legacy")["models"] if row["id"] == str(checkpoint))
            assert automatic["contextWindow"] == 12000 and automatic["architecture"] == "qwen3"
            assert "hubDownloadId" not in automatic and "maxEvaluatedTokens" not in automatic
            assert bridge(port, "providers:refresh", "legacy")["ok"]
            assert owners(profile, "legacy")[str(checkpoint)] == identity
            assert bridge(port, "providers:refresh", "manual")["ok"]
            explicit = next(row for row in source(port, "manual")["models"] if row["id"] == str(checkpoint))
            assert explicit["name"] == "Keep this exact alias" and explicit["contextWindow"] == 7000 and explicit["manuallyDeclared"]
            bridge(port, "model:set", "legacy", str(checkpoint))
            bridge(port, "hub:remove", identity, False)
            assert str(checkpoint) not in owners(profile, "legacy")
            assert owners(profile, "manual")[str(checkpoint)] is None and checkpoint.read_bytes() == METADATA_CONTENT
            assert bridge(port, "model:get")["modelId"] == ""

            damaged = choose(port, "Tamper")
            damaged_path = paths(profile, damaged)[0]
            registered(port, damaged, external)
            assert owners(profile, "legacy")[str(damaged_path)] == damaged

        damaged_path.write_bytes(METADATA_CONTENT[:-1] + bytes([METADATA_CONTENT[-1] ^ 1]))
        with packaged_server(package, root, env) as port:
            until(lambda: str(damaged_path) not in owners(profile, "legacy"), "withdraw the modified checkpoint after restart", timeout=18)
            assert owners(profile, "manual")[str(checkpoint)] is None
            primary_log["mode"] = "hold"
            pending = choose(port, "RemovedDuringProbe")
            removed_path = paths(profile, pending)[0]
            assert primary_log["started"].wait(10)
            bridge(port, "hub:remove", pending, True)
            primary_log["release"].set()
            until(lambda: not removed_path.exists(), "remove the private fixture download")
            assert str(removed_path) not in owners(profile, "legacy")

            primary_log["mode"] = "legacy"
            add_source(port, "switchable", reconfigured)
            switched = choose(port, "SourceReplaced")
            switched_path = paths(profile, switched)[0]
            assert reconfigured_log["started"].wait(12)
            bridge(port, "providers:delete", "switchable")
            add_source(port, "switchable", new)
            reconfigured_log["release"].set()
            registered(port, switched, external | {"switchable": "unsupported"})
            assert str(switched_path) not in owners(profile, "switchable")

        for log in (primary_log, old_log, new_log, redirect_log, large_log, managed_log, unrelated_log, reconfigured_log):
            assert all(method == "GET" and path in ("/health", "/v1/models") and
                       "Authorization" not in headers and "Cookie" not in headers
                       for method, path, headers in log["requests"]), log
        assert not managed_log["requests"] and not unrelated_log["requests"]


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--package", type=Path, required=True)
    args = parser.parse_args()
    with tempfile.TemporaryDirectory(prefix="antimatter-legacy-beholdd-") as directory:
        verify(args.package.resolve(strict=True), Path(directory))
    print("External Beholdd admitted only verified local paths and preserved manual rows across refresh and removal.")
