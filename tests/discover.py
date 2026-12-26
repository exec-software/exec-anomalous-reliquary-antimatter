#!/usr/bin/env python3
"""Exercise standalone Discover with a private, anonymous HTTPS catalog."""

import argparse
from concurrent.futures import ThreadPoolExecutor
from contextlib import contextmanager
from http.server import BaseHTTPRequestHandler
import json
from pathlib import Path
import shutil
import subprocess
import tempfile
from threading import Event
import time
from urllib.parse import parse_qs, urlsplit
from urllib.request import urlopen

from elf_package import packaged_server, private_env, request
from hosted_chat import tls_server
from smoke import bridge, serve
from workspace_bridge import create_threads

REPO = "fixture/Orion-GGUF"
SECOND = "fixture/Second-GGUF"
REVISION = "0123456789abcdef" * 2 + "01234567"
DIGEST = "a" * 64
NEXT = "page+1/=&"
PRIVATE = "fixture raw body or credential that must never appear"
SEARCH_FIELDS = ["author", "downloads", "likes", "lastModified", "pipeline_tag", "tags", "gated", "private", "gguf"]
DETAIL_FIELDS = ["sha", "siblings", "gguf", "gated", "private", "pipeline_tag", "cardData", "lastModified"]


def facts():
    return {"architecture": "llama", "context_length": 32768, "total": 3000000000, "chat_template": PRIVATE}


def detail():
    return {
        "id": REPO, "sha": REVISION, "gated": "auto", "private": False, "pipeline_tag": "image-text-to-text",
        "lastModified": "2025-01-01T12:00:00.000Z", "gguf": facts(), "cardData": {"license": ["mit", "apache-2.0"]},
        "siblings": [
            {"rfilename": "split/Orion-Q4_K_M-00002-of-00002.gguf", "lfs": {"size": 2400000000, "sha256": DIGEST.upper()}},
            {"rfilename": "split/Orion-Q4_K_M-00001-of-00002.gguf", "lfs": {"size": 2300000000, "sha256": DIGEST}},
            {"rfilename": "Orion-UD-IQ2_XXS.gguf", "size": 2000000000},
            {"rfilename": "Orion-Q8_0-00003-of-00003.gguf", "size": 5100000000},
            {"rfilename": "Orion-Q8_0-00001-of-00003.gguf", "size": 5000000000},
            {"rfilename": "Orion-Q8_0-00001-of-00003.gguf", "size": 5000000000},
            {"rfilename": "mmproj-F16.gguf", "size": 41000},
            {"rfilename": "README.md"}, {"rfilename": "model.safetensors"},
            {"rfilename": "bad/../model-Q6_K.gguf"}, {"rfilename": "bad\\model-Q6_K.gguf"},
            {"rfilename": "/absolute.gguf"}, {"rfilename": "bad//empty-segment.gguf"}, {"rfilename": "bad/./relative.gguf"},
        ],
    }


@contextmanager
def catalog_fixture(trust):
    requests = []
    slow_started = Event()
    release_slow = Event()

    class Catalog(BaseHTTPRequestHandler):
        def log_message(self, *_args):
            pass

        def response(self, body, status=200, headers=None):
            payload = json.dumps(body).encode()
            try:
                self.send_response(status)
                self.send_header("Content-Type", "application/json; charset=utf-8")
                self.send_header("Content-Length", str(len(payload)))
                for name, value in (headers or {}).items():
                    self.send_header(name, value)
                self.end_headers()
                self.wfile.write(payload)
            except (BrokenPipeError, ConnectionResetError):
                pass

        def do_GET(self):
            target = urlsplit(self.path)
            params = parse_qs(target.query, keep_blank_values=True)
            requests.append((target.path, params, dict(self.headers) | {":method": self.command}))
            origin = f"https://localhost:{self.server.server_port}"
            if target.path == "/api/models":
                term = params.get("search", [""])[0]
                if term == "slow":
                    slow_started.set()
                    assert release_slow.wait(timeout=8)
                if term == "non-array":
                    self.response({"message": PRIVATE})
                    return
                if term == "oversized":
                    self.response([{"ignored": "x" * (1024 * 1024)}])
                    return
                if params.get("cursor") == [NEXT]:
                    self.response([{"modelId": SECOND, "likes": 1}])
                    return
                link = f"<{origin}/api/models?cursor=page%2B1%2F%3D%26>; rel=\"next\""
                if term == "bad-link":
                    other = f"https://127.0.0.1:{self.server.server_port}"
                    link = f"<{other}/api/models?cursor=foreign>; rel=next, </resolve/none?cursor=asset>; rel=next"
                if term == "bad-cursor":
                    link = "</api/models?cursor=first&cursor=second>; rel=next"
                if term == "tab-link":
                    link = "</api/models?cursor=page%2B1%2F%3D%26>;\trel=next"
                self.response([
                    {"id": REPO, "downloads": 45000, "likes": 90, "pipeline_tag": "text-generation",
                     "lastModified": "2025-01-01T12:00:00.000Z", "tags": ["gguf", 17], "gguf": facts()},
                    {"id": REPO, "downloads": 9}, {"id": "bad/../untrusted"}, {"id": "https://untrusted"},
                ], headers={"Link": link})
                return
            if target.path == f"/api/models/{REPO}":
                self.response(detail())
                return
            if target.path == f"/api/models/{SECOND}":
                self.response({"id": SECOND, "sha": REVISION, "siblings": [{"rfilename": "README.md"}]})
                return
            if target.path == "/api/models/fixture/redirect":
                self.response({"message": PRIVATE}, 302, {"Location": f"{origin}/resolve/fixture/model.gguf"})
                return
            if target.path == "/api/models/fixture/wrong-revision":
                self.response({"sha": "branch", "siblings": []})
                return
            if target.path == "/api/models/fixture/wrong-repository":
                self.response(detail())
                return
            if target.path == "/api/models/fixture/excessive-detail":
                self.response({"sha": REVISION, "siblings": [{}] * 1025})
                return
            status = {"/api/models/fixture/gated": 403, "/api/models/fixture/auth": 401,
                      "/api/models/fixture/rate": 429, "/api/models/fixture/down": 503}.get(target.path, 404)
            self.response({"message": PRIVATE}, status)

        do_POST = do_GET
        do_HEAD = do_GET

    with tls_server(trust, Catalog) as (port, names):
        try:
            yield port, requests, names, slow_started, release_slow
        finally:
            release_slow.set()


def bridge_error(port, channel, expected, *args):
    status, raw = request(
        port, "POST", "/api/bridge",
        headers={"Origin": f"http://127.0.0.1:{port}", "Content-Type": "application/json"},
        body=json.dumps({"channel": channel, "args": args}),
    )
    document = json.loads(raw)
    assert status == 422 and document["ok"] is False and expected in document["error"], (status, document)
    assert PRIVATE not in document["error"]


def snapshot(directory):
    return {path.relative_to(directory): path.read_bytes() for path in directory.rglob("*") if path.is_file()}


def verify_browser(port, chrome, directory, script_options=()):
    script = Path(__file__).with_name("discover_renderer.mjs")
    with tempfile.TemporaryFile() as log, subprocess.Popen([
        str(chrome), "--no-sandbox", "--disable-background-networking", "--disable-component-update",
        "--headless", "--no-first-run", "--no-default-browser-check", "--disable-dev-shm-usage",
        "--host-resolver-rules=EXCLUDE 127.0.0.1, EXCLUDE localhost, MAP * ~NOTFOUND",
        "--remote-debugging-port=0", f"--user-data-dir={directory}", f"http://127.0.0.1:{port}/",
    ], stdout=log, stderr=log) as process:
        try:
            marker = directory / "DevToolsActivePort"
            deadline = time.monotonic() + 8
            while not marker.is_file() and process.poll() is None and time.monotonic() < deadline:
                time.sleep(0.05)
            if not marker.is_file():
                log.seek(0)
                raise AssertionError(log.read().decode(errors="replace"))
            debug_port = marker.read_text().splitlines()[0]
            with urlopen(f"http://127.0.0.1:{debug_port}/json/list", timeout=4) as stream:
                page = next(target for target in json.load(stream) if target["type"] == "page")
            subprocess.run(["node", str(script), page["webSocketDebuggerUrl"], *script_options], check=True, timeout=40)
        finally:
            process.terminate()
            process.wait(timeout=6)


def verify(port, profile, requests, slow_started, release_slow):
    capability = bridge(port, "hub:state")
    assert capability["browseOnly"] is False and capability["verifiedDownloads"] is True
    assert capability["endpoint"] == "https://huggingface.co" and capability["root"]["path"] == str(profile / "model-downloads")
    assert capability["token"]["configured"] is False and capability["root"]["freeBytes"] > 0
    assert bridge(port, "hub:downloads") == []
    assert not requests
    before = snapshot(profile)

    bridge(port, "hub:setRoot", "/fixture", status=501)
    bridge_error(port, "hub:reregister", "existing model download", "fixture")
    bridge_error(port, "hub:setToken", "without spaces", PRIVATE)
    bridge_error(port, "hub:whoami", "Save a Hugging Face token")
    bridge_error(port, "hub:download", "pinned commit", {"repoId": REPO, "revision": "main", "variantKey": "fixture"})
    bridge_error(port, "hub:resume", "existing model download", "fixture")
    bridge_error(port, "hub:remove", "existing model download", "fixture", True)
    for repo in ("fixture/../bad", "fixture/.", "fixture/a/b", "https://localhost/example", "../test", "fixture/test%2fagain"):
        bridge_error(port, "hub:model", "owner/name", repo)
    bridge_error(port, "hub:search", "supported size", {"text": "x" * 513})
    bridge_error(port, "hub:search", "Choose GGUF", {"format": "unknown"})
    assert not requests

    query = {"text": "  Café & Q4+  ", "sort": "trending", "format": "gguf", "task": "image-text-to-text",
             "author": "fixture+baker", "limit": 1000, "endpoint": "https://127.0.0.1:1"}
    page = bridge(port, "hub:search", query)
    assert page == {
        "models": [{"id": REPO, "author": "fixture", "downloads": 45000, "likes": 90, "updatedAt": "2025-01-01T12:00:00.000Z",
                    "task": "text-generation", "gated": False, "private": False, "tags": ["gguf"],
                    "gguf": {"architecture": "llama", "contextLength": 32768, "parameters": 3000000000}}],
        "nextCursor": NEXT,
    }, page
    assert requests[-1][0:2] == ("/api/models", {
        "direction": ["-1"], "sort": ["trendingScore"], "limit": ["100"], "filter": ["gguf"],
        "search": ["Café & Q4+"], "author": ["fixture+baker"], "pipeline_tag": ["image-text-to-text"], "expand[]": SEARCH_FIELDS,
    })
    continuation = bridge(port, "hub:search", {**query, "cursor": page["nextCursor"]})
    assert continuation["models"][0]["id"] == SECOND and continuation["nextCursor"] is None
    assert requests[-1][1]["cursor"] == [NEXT] and requests[-2][1] == {key: val for key, val in requests[-1][1].items() if key != "cursor"}
    for entry, field_name in (("updated", "lastModified"), ("created", "createdAt"), ("likes", "likes"), ("downloads", "downloads")):
        bridge(port, "hub:search", {"sort": entry, "format": "any", "limit": 1})
        params = requests[-1][1]
        assert params["sort"] == [field_name] and "filter" not in params and params["limit"] == ["1"]
    assert bridge(port, "hub:search", {"text": "bad-link"})["nextCursor"] is None
    assert bridge(port, "hub:search", {"text": "bad-cursor"})["nextCursor"] is None
    assert bridge(port, "hub:search", {"text": "tab-link"})["nextCursor"] == NEXT
    bridge_error(port, "hub:search", "invalid model list", {"text": "non-array"})
    bridge_error(port, "hub:search", "Could not read", {"text": "oversized"})

    information = bridge(port, "hub:model", f"  {REPO}  ")
    assert information["id"] == REPO and information["revision"] == REVISION and information["license"] == "mit, apache-2.0"
    assert information["gated"] == "auto" and information["otherFiles"] == 2
    assert requests[-1][0:2] == (f"/api/models/{REPO}", {"blobs": ["true"], "expand[]": DETAIL_FIELDS})
    assert PRIVATE not in json.dumps(information)
    single, split, incomplete, projector = information["variants"]
    assert single["quant"] == "UD-IQ2_XXS" and single["complete"] and single["files"][0]["sha256"] is None, single
    assert split["quant"] == "Q4_K_M" and split["complete"] and split["bytes"] == 4700000000, split
    assert [file["path"] for file in split["files"]] == [f"split/Orion-Q4_K_M-0000{i}-of-00002.gguf" for i in (1, 2)]
    assert all(file["sha256"] == DIGEST for file in split["files"])
    assert not incomplete["complete"] and incomplete["shards"] == 3 and len(incomplete["files"]) == 2
    assert projector["label"] == "mmproj F16" and projector["role"] == "projector"
    assert all(item["localBytes"] == 0 for item in information["variants"])
    no_variants = bridge(port, "hub:model", SECOND)
    assert no_variants["variants"] == [] and no_variants["otherFiles"] == 1

    for repo, error in [
        ("redirect", "HTTP 302"), ("wrong-revision", "requested model revision"), ("wrong-repository", "requested model revision"),
        ("excessive-detail", "too many files"), ("auth", "requires an account"), ("gated", "denied access"),
        ("missing", "could not find"), ("rate", "rate limiting"), ("down", "HTTP 503"),
    ]:
        bridge_error(port, "hub:model", error, "fixture/" + repo)

    with ThreadPoolExecutor(max_workers=1) as pool:
        pending = pool.submit(bridge, port, "hub:search", {"text": "slow"})
        assert slow_started.wait(5)
        try:
            assert bridge(port, "hub:state")["browseOnly"] is False
        finally:
            release_slow.set()
        assert pending.result(timeout=5)["models"][0]["id"] == REPO
    assert snapshot(profile) == before


def run(root, package, chrome):
    profile = root / "profile"
    trust = root / "trust"
    trust.mkdir(mode=0o700)
    with catalog_fixture(trust) as (fixture_port, requests, names, slow_started, release_slow):
        env = private_env(root / "runtime") | {
            "ANTIMATTER_TEST_CATALOG_PORT": str(fixture_port), "ANTIMATTER_CA_FILE": str(trust / "root.pem"),
            "ANTIMATTER_STATE_DIR": str(profile), "HF_TOKEN": PRIVATE, "HF_ENDPOINT": f"https://localhost:{fixture_port}/ignored",
        }

        def service(configuration):
            return packaged_server(package, root, configuration) if package else serve(profile, configuration, ready_timeout=30)

        with service(env) as port:
            verify(port, profile, requests, slow_started, release_slow)
            if chrome:
                bridge(port, "setup:complete")
                create_threads(port, "local-discover-fixture")
                verify_browser(port, chrome, root / "chrome")
        count = len(requests)
        with service(env | {"ANTIMATTER_CA_FILE": ""}) as port:
            bridge_error(port, "hub:search", "localhost port and TLS trust file", {})
        with service(env | {"ANTIMATTER_CA_FILE": str(trust / "missing.pem")}) as port:
            bridge_error(port, "hub:search", "Could not read", {})
        assert len(requests) == count
        assert names and all(name == "localhost" for name in names), names
        assert all(path.startswith("/api/models") for path, _query, _fields in requests), requests
        assert all(fields[":method"] == "GET" and "Authorization" not in fields and "Cookie" not in fields
                   and fields["Accept"] == "application/json" and fields["Host"] == f"localhost:{fixture_port}"
                   for _path, _query, fields in requests), requests


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--package", type=Path, help="exact ELF bundle. Omit for the source server")
    parser.add_argument("--browser", type=Path, help="also verify the renderer with this private Chromium executable")
    args = parser.parse_args()
    chrome = args.browser.resolve(strict=True) if args.browser else None
    if chrome and shutil.which("node") is None:
        parser.error("The renderer check requires Node with WebSocket support.")
    with tempfile.TemporaryDirectory(prefix="antimatter-discover-") as directory:
        run(Path(directory), args.package.resolve() if args.package else None, chrome)
    print("Anonymous Discover metadata, cursor routing, revisioned variants, error handling and no downloads passed.")


if __name__ == "__main__":
    main()
