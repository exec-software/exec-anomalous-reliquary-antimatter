#!/usr/bin/env python3
"""Exercise the internal managed Beholdd catalog merge without a network request."""

from copy import deepcopy
import json
import os
from pathlib import Path
import stat
import subprocess
import tempfile


ROOT = Path(__file__).resolve().parents[1]
STORE = "local-providers.json"
PORT = 6768
STABLE = "bundled-beholdd"
EMPTY = {"object": "list", "data": []}


def profile(root, name, document=None):
    root = root / name
    root.mkdir(mode=0o700)
    if document is not None:
        store = root / STORE
        store.write_text(json.dumps(document), encoding="utf-8")
        store.chmod(0o600)
    return root


def source(identity, kind="beholdd", url=None, **extra):
    return {
        "id": identity, "name": identity, "kind": kind, "protocol": "openai-chat",
        "baseUrl": url or f"http://127.0.0.1:{PORT}/v1",
        "createdAt": 500, "supportsStreaming": True, "requiresCredential": False,
        "models": [],
    } | extra


def snapshot(path):
    return path.read_bytes(), path.stat().st_ino, path.stat().st_mtime_ns


def verify(merge, root):
    fresh = profile(root, "fresh profile")
    store = fresh / STORE
    invalid = (
        (0, EMPTY), (65536, EMPTY), (-1, EMPTY),
        (PORT, []), (PORT, {"object": "wrong-list", "data": []}),
        (PORT, {"object": "list", "data": None}),
        (PORT, {"object": "list", "data": [{"id": "repeated"}, {"id": "repeated"}]}),
        (PORT, {"object": "list", "data": [{"id": "bad-limit", "execution_limits": {"max_evaluated_tokens": -1}}]}),
        (PORT, {"object": "list", "data": [], "unrelated": "a" * 262144}),
    )
    for port, inventory in invalid:
        assert "error" in merge(fresh, port, inventory)
        assert not store.exists()

    assert merge(fresh, PORT, EMPTY) == {"changed": True}
    assert stat.S_IMODE(store.stat().st_mode) == 0o600
    created = json.loads(store.read_text())
    (bundled,) = created["sources"]
    assert bundled == source(STABLE, name="Beholdd (native)", createdAt=bundled["createdAt"])
    assert bundled["createdAt"] > 0 and created["choice"] is None
    previous = snapshot(store)
    assert merge(fresh, PORT, EMPTY) == {"changed": False}
    assert snapshot(store) == previous

    observed = {"object": "list", "data": [
        {"id": "observed", "display_name": "Managed model", "ctx_size": "8192", "loaded": True,
         "capabilities": ["vision"], "execution_limits": {"max_evaluated_tokens": 16384}},
    ]}
    assert merge(fresh, PORT, observed) == {"changed": True}
    listed = json.loads(store.read_text())["sources"][0]
    assert listed["id"] == STABLE and listed["createdAt"] == bundled["createdAt"]
    assert listed["models"] == [{"id": "observed", "name": "Managed model", "deployment": "local",
                                 "contextWindow": 8192, "vision": True, "maxEvaluatedTokens": 16384}]
    previous = snapshot(store)
    assert merge(fresh, PORT, observed) == {"changed": False}
    assert snapshot(store) == previous
    assert merge(fresh, PORT, EMPTY) == {"changed": True}
    assert json.loads(store.read_text()) == created

    nearby = source(STABLE, url="http://127.0.0.1:7000/v1", models=[{"id": "other-engine", "name": "Other engine"}])
    unrelated = source("same-port-ollama", "ollama", models=[{"id": "ollama-model", "name": "Another adapter"}])
    hosted = source("fixture-hosted", "openai", "https://provider.example.invalid/v1",
                    requiresCredential=True, credentialRef="synthetic-key-reference", models=[{"id": "hosted", "name": "Hosted"}])
    manual = {"id": "manual", "name": "User declared", "manuallyDeclared": True, "contextWindow": 256}
    curated = {
        "id": "curated", "name": "Owner label", "nameCurated": True, "contextWindow": 4096,
        "contextWindowCurated": True, "hidden": True, "vision": False, "visionCurated": True,
        "maxEvaluatedTokens": 99, "architecture": "Owner architecture", "quantization": "Owner quant",
        "deployment": "distributed", "deploymentCurated": True,
    }
    existing = source("owner-managed-id", url=f"http://127.0.0.1:{PORT}/", name="Owner's Beholdd",
                      models=[curated, manual, {"id": "stale", "name": "Old observation"}],
                      supportsStreaming=False, expectedFutureSetting={"keep": True})
    # Keep the saved selection byte-for-byte even if its old model is retired.
    document = {
        "version": 1, "sources": [hosted, nearby, unrelated, existing],
        "choice": {"providerId": existing["id"], "modelId": "stale", "workloadId": "chosen"},
        "keyringCleanup": [{"arbitrary": "synthetic fixture"}], "otherData": {"keep": 7},
    }
    configured = profile(root, "configured profile", document)
    store = configured / STORE
    incoming = {"object": "list", "data": [
        {"id": "curated", "display_name": "Engine label", "context_length": 10000, "capabilities": ["vision"],
         "execution_limits": {"max_evaluated_tokens": None}},
        {"id": "new", "display_name": "New from engine"},
    ]}
    assert merge(configured, PORT, incoming) == {"changed": True}
    catalog = json.loads(store.read_text())
    expected = deepcopy(document)
    expected["sources"][-1]["models"] = [curated | {"maxEvaluatedTokens": None}, manual,
                                         {"id": "new", "name": "New from engine", "deployment": "local"}]
    assert catalog == expected, catalog
    previous = snapshot(store)
    assert merge(configured, PORT, incoming) == {"changed": False}
    assert snapshot(store) == previous
    assert merge(configured, PORT, EMPTY) == {"changed": True}
    expected["sources"][-1]["models"].pop()
    assert json.loads(store.read_text()) == expected
    previous = snapshot(store)
    assert merge(configured, PORT, EMPTY) == {"changed": False}
    assert snapshot(store) == previous

    for index, occupied in enumerate((nearby, source(STABLE, "ollama"))):
        blocked = profile(root, f"reserved id {index}", {"version": 1, "sources": [occupied], "choice": None})
        saved = blocked / STORE
        before = snapshot(saved)
        assert "identifier" in merge(blocked, PORT, observed)["error"]
        assert snapshot(saved) == before

    blocked = profile(root, "invalid authenticated local",
                      {"version": 1, "sources": [source("invalid-key", requiresCredential=True)], "choice": None})
    saved = blocked / STORE
    before = snapshot(saved)
    assert "unauthenticated" in merge(blocked, PORT, observed)["error"]
    assert snapshot(saved) == before

    full = profile(root, "source limit", {"version": 1, "sources": [source(str(i), "ollama") for i in range(32)], "choice": None})
    saved = full / STORE
    before = snapshot(saved)
    assert "limit" in merge(full, PORT, observed)["error"]
    assert snapshot(saved) == before


def main():
    sdk = Path(os.environ.get("NIL_SDK", ROOT / "build/nil-sdk"))
    std = Path(os.environ.get("NIL_STD", ROOT / "build/deps/nil/nilstd/src"))
    compiler = Path(os.environ.get("NIL_COMPILER", sdk / "bin/nilcompiler"))
    interpreter = Path(os.environ.get("NIL_INTERPRETER", sdk / "bin/nilinterpreter"))
    with tempfile.TemporaryDirectory(prefix="beholdd-provider-inventory-") as directory:
        scratch = Path(directory)
        artifact = scratch / "provider-inventory.nil"
        inventory_file = scratch / "inventory.json"
        subprocess.run([compiler, "--quiet", "--no-bundle", "-I", std, "-I",
                        ROOT / "backend", "-o", artifact, ROOT / "tests/beholdd_provider_inventory.matrix"],
                       check=True, timeout=45)

        def merge(profile_path, port, inventory):
            inventory_file.write_text(json.dumps(inventory), encoding="utf-8")
            result = subprocess.run([interpreter, "--no-ai", artifact, "--", profile_path, str(port), inventory_file],
                                    capture_output=True, text=True, timeout=12)
            assert result.returncode == 0 and not result.stderr, (result.stdout, result.stderr)
            return json.loads(result.stdout)

        verify(merge, scratch)
    print("Managed Beholdd inventory verified source scope, curated merge, empty responses, idempotence, and collision refusal.")


if __name__ == "__main__":
    main()
