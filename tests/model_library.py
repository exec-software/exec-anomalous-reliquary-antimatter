#!/usr/bin/env python3
"""Exercise model declarations, curated metadata and drag order through the Library bridge."""

import argparse
import json
from pathlib import Path
import tempfile

from elf_package import packaged_server, private_env
from local_provider import model_endpoint
from smoke import bridge, serve


SOURCE_ID = "library-fixture"


def edit(port, operation, *parts, status=200):
    return bridge(port, f"providers:model-{operation}", SOURCE_ID, *parts, status=status)


def catalog(source):
    return {entry["id"]: entry for entry in source["models"]}


def declare_source(port, endpoint):
    return bridge(port, "providers:add", {
        "id": SOURCE_ID,
        "name": "Fixture source",
        "baseUrl": f"http://127.0.0.1:{endpoint.server_port}/v1",
        "kind": "llama-cpp",
        "protocol": "openai-chat",
        "apiKey": "",
        "supportsStreaming": True,
        "models": [
            {"id": "listed", "name": "Listed", "contextWindow": 4096, "vision": True, "maxEvaluatedTokens": 16384},
            {"id": "retired", "name": "Retired"},
        ],
    })


def verify_edits(port, endpoint):
    original = declare_source(port, endpoint)
    assert set(catalog(original)) == {"listed", "retired"}
    added = edit(port, "declare", {"id": "  manual λ  ", "architecture": " Qwen ", "vision": False})
    assert catalog(added)["manual λ"] == {
        "id": "manual λ", "name": "manual λ", "architecture": "Qwen",
        "manuallyDeclared": True, "vision": False,
    }
    for request in ({"id": "manual λ"}, {"id": "bad\nname"}, {"id": "bad", "name": ""},
                    {"id": "bad", "contextWindow": 1.5}, {"id": "x" * 513}, {"id": "bad", "deployment": "remote"}):
        edit(port, "declare", request, status=422)
    edit(port, "remove", "listed", status=422)
    edit(port, "update", "missing", {"name": "Missing"}, status=422)
    edit(port, "update", "listed", {"name": "Listed", "hidden": "yes"}, status=422)

    updated = edit(port, "update", "listed", {
        "name": "Curated", "architecture": "Decoder", "quantization": "Q4", "contextWindow": 65536,
        "vision": False, "deployment": "distributed", "hidden": True, "maxEvaluatedTokens": 999,
        "apiKey": "never-persist-unrecognized-model-property",
    })
    assert catalog(updated)["listed"] == {
        "id": "listed", "name": "Curated", "architecture": "Decoder", "quantization": "Q4", "contextWindow": 65536,
        "vision": False, "deployment": "distributed", "hidden": True, "maxEvaluatedTokens": 16384,
    }
    named = edit(port, "update", "listed", {"name": "Curated Renamed", "vision": None, "quantization": ""})
    assert catalog(named)["listed"] == {
        "id": "listed", "name": "Curated Renamed", "architecture": "Decoder", "contextWindow": 65536,
        "deployment": "distributed", "hidden": True, "maxEvaluatedTokens": 16384,
    }

    endpoint.models = [
        {"id": "listed", "display_name": "Underlying name", "context_window": 8192,
         "capabilities": ["vision"], "execution_limits": {"max_evaluated_tokens": None}},
        {"id": "new", "display_name": "Newly observed", "context_window": 16384},
    ]
    assert bridge(port, "providers:refresh", SOURCE_ID)["ok"]
    observed = catalog(bridge(port, "providers:list")[0])
    assert set(observed) == {"listed", "manual λ", "new"}, observed
    assert observed["listed"]["name"] == "Curated Renamed" and observed["listed"]["contextWindow"] == 65536
    assert "vision" not in observed["listed"] and observed["listed"]["maxEvaluatedTokens"] is None
    endpoint.models = [{"id": "new", "display_name": "Newly observed"}]
    assert bridge(port, "providers:refresh", SOURCE_ID)["ok"]
    assert set(catalog(bridge(port, "providers:list")[0])) == {"listed", "manual λ", "new"}

    assert bridge(port, "model:set", SOURCE_ID, "manual λ") == {"providerId": SOURCE_ID, "modelId": "manual λ"}
    removed = edit(port, "remove", "manual λ")
    assert set(catalog(removed)) == {"listed", "new"}
    assert bridge(port, "model:get") == {"providerId": SOURCE_ID, "modelId": "listed"}
    edit(port, "remove", "manual λ", status=422)
    return removed


def verify_order(port):
    assert bridge(port, "library:order-get") == {"order": []}
    order = {"order": [f"{SOURCE_ID}:new", f"{SOURCE_ID}:listed"]}
    assert bridge(port, "library:order-set", {
        "order": [f"  {SOURCE_ID}:new ", False, {"id": "ignored"}, "z" * 513, *order["order"], ""],
    }) == order
    assert bridge(port, "library:order-get") == order
    return order


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--package", type=Path, help="Test a relocated standalone ELF bundle")
    options = parser.parse_args()
    with tempfile.TemporaryDirectory(prefix="antimatter-model-library-") as work:
        root = Path(work)
        profile = root / "profile"

        def server():
            if options.package:
                return packaged_server(options.package.resolve(), root, private_env(root / "runtime") | {
                    "ANTIMATTER_STATE_DIR": str(profile),
                })
            return serve(profile)

        with model_endpoint() as endpoint, server() as port:
            provider = verify_edits(port, endpoint)
            order = verify_order(port)
            state = (profile / "local-providers.json").read_text(encoding="utf-8")
            assert "never-persist-unrecognized-model-property" not in state
            curated = catalog(json.loads(state)["sources"][0])["listed"]
            assert curated["contextWindowCurated"] and curated["visionCurated"] and curated["nameCurated"]
            assert not set(curated.keys() - catalog(provider)["listed"].keys()).difference({
                "contextWindowCurated", "visionCurated", "nameCurated", "deploymentCurated",
            })
        with server() as port:
            assert bridge(port, "providers:list") == [provider]
            assert bridge(port, "model:get") == {"providerId": SOURCE_ID, "modelId": "listed"}
            assert bridge(port, "library:order-get") == order
    print("Model Library verified declarations, curated refreshes, selection fallback, order, and persistence.")


if __name__ == "__main__":
    main()
