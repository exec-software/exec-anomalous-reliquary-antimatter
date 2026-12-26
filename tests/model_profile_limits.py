#!/usr/bin/env python3
"""Compare the packaged resolver with v66 modelProfiles.ts using an offline catalog."""

from argparse import ArgumentParser
from pathlib import Path
from tempfile import TemporaryDirectory

from elf_package import bridge, packaged_server, private_env


def cases():
    # Model, source metadata, overrides, then v66 context, output and their origins.
    for model, context, output in [
        ("Qwen/Qwen-4-35B", 1048576, 32768), ("Qwen3-Omni-30B", 65536, 16384),
        ("Qwen3-Coder-Next", 262144, 16384), ("Qwen3.5", 262144, 32768),
        ("Qwen3-Next", 262144, 32768), ("Qwen-3", 131072, 32768),
        ("Qwen2.5-Coder", 131072, 32768), ("Llama-3.2", 131072, 32768),
        ("Llama3", 8192, 2048), ("DeepSeek-V4-Flash", 1048576, 32768),
        ("deepseek-coder-v2", 131072, 32768), ("Mistral-Nemo", 131072, 32768),
        ("mixtral", 131072, 32768), ("Codestral", 262144, 32768),
        ("gemma-3", 8192, 2048), ("Phi4", 16384, 4096), ("gpt-oss", 131072, 32768),
        ("Nemotron", 131072, 32768), ("gpt-4.1", 128000, 32000),
        ("gpt-4o", 128000, 32000), ("o3-mini", 128000, 32000), ("Claude", 200000, 32768),
    ]:
        yield model, {}, {}, (context, output, "known", "known")
    yield "unknown", {}, {}, (8192, 2048, "default", "default")
    yield "floor", {"contextWindow": 1024}, {}, (1024, 512, "server", "server")
    yield "odd", {"contextWindow": 9003}, {}, (9003, 2250, "server", "server")
    yield "MiMo-large", {"contextWindow": 131072}, {}, (131072, 16384, "server", "known")
    yield "MiMo-small", {"contextWindow": 16384}, {}, (16384, 4096, "server", "server")
    yield "qwen3-coder-small", {"contextWindow": 65536}, {}, (65536, 16384, "server", "server")
    yield "qwen3-coder-custom", {}, {"maxOutputTokens": 24576}, (262144, 24576, "known", "override")
    yield "narrow", {"contextWindow": 65536}, {"contextTokens": 20000}, (20000, 5000, "override", "override")
    yield "overstated", {"contextWindow": 8192}, {"contextTokens": 65536}, (8192, 2048, "server", "server")
    yield "tiny", {"contextWindow": 8192, "maxEvaluatedTokens": 768}, {}, (768, 192, "server", "server")
    yield "equal", {"maxEvaluatedTokens": 8192}, {"contextTokens": 8192}, (8192, 2048, "server", "server")
    yield "bounded", {"maxEvaluatedTokens": 768}, {"maxOutputTokens": 4096}, (768, 768, "server", "server")
    yield "room", {"maxEvaluatedTokens": 8192}, {"contextTokens": 1024}, (1024, 256, "override", "override")


def check(package, root):
    rows = list(cases())
    models = [{"id": name, "name": name, **metadata} for name, metadata, _, _ in rows]
    env = private_env(root / "runtime") | {"ANTIMATTER_STATE_DIR": str(root / "profile")}
    with packaged_server(package, root, env) as port:
        provider = "offline-limits"
        bridge(port, "providers:add", {
            "id": provider, "name": provider, "kind": "llama-cpp", "protocol": "openai-chat",
            "baseUrl": "http://127.0.0.1:65534/v1", "apiKey": "", "models": models,
        })
        for name, metadata, settings, expected in rows:
            if settings:
                bridge(port, "model-workloads:setDefaultSettings", provider, name, settings)
            result = bridge(port, "model-workloads:resolve", provider, name)
            actual = tuple(result[key] for key in ("contextTokens", "maxOutputTokens", "contextSource", "outputSource"))
            assert actual == expected, (name, actual, expected)
            assert result.get("maxEvaluatedTokens") == metadata.get("maxEvaluatedTokens"), result
            tools = (16, "known") if name.startswith("MiMo") else (32, "default")
            assert (result["maxToolCallsPerMessage"], result["toolCallSource"]) == tools, result
    print(f"{len(rows)} offline model profiles matched v66 limits and provenance.")


if __name__ == "__main__":
    parser = ArgumentParser(description=__doc__)
    parser.add_argument("--package", type=Path, required=True)
    args = parser.parse_args()
    with TemporaryDirectory(prefix="model-limits-") as directory:
        check(args.package.resolve(strict=True), Path(directory))
