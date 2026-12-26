#!/usr/bin/env python3
"""Compare the NIL chat encoder with the renderer capability map and round-trip saved choices."""
import json
import os
from pathlib import Path
import subprocess
from tempfile import TemporaryDirectory

ROOT = Path(__file__).resolve().parents[1]
SDK = Path(os.environ.get("NIL_SDK", ROOT / "build/nil-sdk"))
COMPILER = os.environ.get("NIL_COMPILER", SDK / "bin/nilcompiler")
INTERPRETER = os.environ.get("NIL_INTERPRETER", SDK / "bin/nilinterpreter")
STDLIB = os.environ.get("NIL_STD", ROOT / "build/deps/nil/nilstd/src")
CONTROLS = {"thinking", "output_config", "reasoning", "reasoning_effort", "reasoning_budget_tokens",
            "chat_template_kwargs", "enable_thinking"}

# TypeScript is a build-time test dependency only. Exercise the checked-in
# capability map so future renderer changes cannot silently diverge from NIL.
ORACLE = r'''
const fs = require("node:fs"), ts = require("typescript");
const script = ts.transpileModule(fs.readFileSync("src/api/thinking.ts", "utf8"), {
  compilerOptions: { module: ts.ModuleKind.CommonJS, target: ts.ScriptTarget.ES2022 }
}).outputText;
fs.writeFileSync(process.argv[1], script);
const { thinkingSupport, thinkingParameters } = require(process.argv[1]);
const rows = JSON.parse(fs.readFileSync(0, "utf8"));
process.stdout.write(JSON.stringify(rows.map(({source, request, saved}) => {
  const { levels, mechanism } = thinkingSupport(source, request.model);
  const choice = request.thinkingLevel;
  const thinkingLevel = choice && choice !== "default" && levels.includes(choice) ? choice : saved;
  const limit = source.protocol === "openai-responses" ? "max_output_tokens" :
    mechanism === "effort" && !["llama-cpp", "ollama"].includes(source.kind) ? "max_completion_tokens" : "max_tokens";
  try { return { ...thinkingParameters(source, { ...request, thinkingLevel }), [limit]: request.maxTokens ?? 4096 }; }
  catch (error) { return { error: error.message }; }
})));
'''


def call(program, scratch, command, payload=None):
    result = subprocess.run([INTERPRETER, program, command, scratch, json.dumps(payload)], check=True,
                            capture_output=True, text=True, timeout=35)
    return [json.loads(line) for line in result.stdout.splitlines()]


def check_threads(program, scratch):
    override = {"providerId": "local", "modelId": "Qwen4-35B-A3B", "level": "ultra"}
    row = {"title": "Test", "messages": [], "createdAt": 1, "providerId": "elsewhere", "modelId": "different"}
    inputs = [{**override, "extra": "discard"}, {**override, "level": "low"}, {"level": "high"},
              {**override, "level": "unknown"}, {**override, "level": "default"}, None, "invalid"]
    patch = {"threads": [{**row, "id": str(i), "thinkingOverride": value} for i, value in enumerate(inputs)],
             "activeThreadId": "0", "pinned": [], "drafts": {}}
    saved, = call(program, scratch, "save", patch)
    loaded, = call(program, scratch, "load")
    assert loaded == saved
    assert loaded["threads"][0]["thinkingOverride"] == override
    assert loaded["threads"][1]["thinkingOverride"] == {**override, "level": "low"}
    assert not any("thinkingOverride" in thread for thread in loaded["threads"][2:])
    loaded["threads"][0]["thinkingOverride"]["level"] = "default"
    loaded["threads"][1].pop("thinkingOverride")
    cleared, = call(program, scratch, "save", loaded)
    assert not any("thinkingOverride" in thread for thread in cleared["threads"])
    assert call(program, scratch, "load") == [cleared]

    # Reuse only exact matches to validated rows. A changed first row may
    # duplicate the untouched second row, or try to claim a workspace grant.
    threads = cleared["threads"]
    for change, reason in [({"id": "1"}, "duplicate"), ({"messages": "invalid"}, "messages")]:
        bad = {**cleared, "threads": [{**threads[0], **change}, *threads[1:]]}
        refused, = call(program, scratch, "save", bad)
        assert reason in refused["error"]
    assert call(program, scratch, "load") == [cleared]
    first = {**threads[0], "messages": [{"id": "reply", "role": "assistant", "content": "delta"}],
             "workspaceBinding": {"path": "/untrusted", "confirmed": True}}
    changed, = call(program, scratch, "save", {**cleared, "threads": [first, *threads[1:]]})
    assert changed["threads"][1:] == threads[1:]
    assert changed["threads"][0]["revision"] == threads[0]["revision"] + 1
    assert "workspaceBinding" not in changed["threads"][0]
    assert call(program, scratch, "save", changed) == [changed]
    assert call(program, scratch, "save", cleared) == [changed]


def requests():
    models = ["o1-mini", "o3", "gpt-oss-20b", "gpt-5.1", "gpt-5.1-codex-max", "gpt-5.2-codex", "gpt-5.3-codex",
              "vendor/GPT_5.4_mini", "gpt-5.5-pro", "gpt-5.6", "gpt-5.6-chat-latest", "gpt-5.6-terra-2026-12-03",
              "gpt-6-luna", "gpt-6.1-terra", "gpt-6.2-astra", "gpt-6.3-astra", "gpt-6-unknown", "unrecognised"]
    local = ["Qwen4-35B-A3B", "qwen/Qwen4_35B-A3B", "qwen4-coder", "qwen4-non_thinking", "qwen3",
             "deepseek-v4", "mimo", "gpt-5.6", "gpt-oss"]
    claude = ["claude-3-7-sonnet", "claude-haiku-4-5", "claude-sonnet-4-6", "claude-opus-4.8",
              "claude-haiku-5-5", "claude-opus-5.5", "claude-sonnet-5-6", "claude-mythos", "gpt-5.6"]
    for kind, protocol, choices in [
        ("openai-compatible", "openai-chat", models), ("openai", "openai-chat", models),
        ("openai-compatible", "openai-responses", models),
        ("anthropic", "anthropic-messages", claude), ("llama-cpp", "openai-chat", local),
        ("ollama", "openai-chat", local), ("beholdd", "openai-chat", ["laguna", "gpt-5.6"]),
    ]:
        source = {"kind": kind, "protocol": protocol}
        for model in choices:
            for level in [None, "default", "off", "low", "medium", "high", "ultra", "unknown"]:
                request = {"messages": [{"role": "user", "content": "hello"}], "model": model, "maxTokens": 2050}
                if level is not None:
                    request["thinkingLevel"] = level
                yield {"source": source, "request": request, "saved": "low"}
    for names in [["laguna"], ["laguna", "other"], ["other"]]:
        yield {"source": {"kind": "beholdd", "protocol": "openai-chat", "nativeBeholdd": {"architectures": names}},
               "request": {"model": "example", "messages": [{"role": "user", "content": "hello"}],
                           "thinkingLevel": "off"}, "saved": "default"}
    for limit in (1024, 1025):
        yield {"source": {"kind": "anthropic", "protocol": "anthropic-messages"},
               "request": {"model": "claude-3-7-sonnet", "messages": [{"role": "user", "content": "hello"}],
                           "thinkingLevel": "ultra", "maxTokens": limit}, "saved": "default"}


def main():
    with TemporaryDirectory(prefix="antimatter-thinking-") as temporary:
        root = Path(temporary)
        rows = list(requests())
        reference = subprocess.run(["node", "-e", ORACLE, root / "oracle.cjs"], cwd=ROOT, check=True,
                                   capture_output=True, text=True, input=json.dumps(rows), timeout=20)
        expected = json.loads(reference.stdout)
        for index, flags in enumerate(([], ["--emit-binary-nil"])):
            program = root / "fixture.nil"
            subprocess.run([COMPILER, "--quiet", "--no-bundle", *flags, "-I", STDLIB, "-I", ROOT / "backend",
                            "-o", program, ROOT / "tests/chat_thinking.matrix"], check=True, timeout=90)
            scratch = root / str(index)
            scratch.mkdir(mode=0o700)
            check_threads(program, scratch)
            actual = []
            for start in range(0, len(rows), 150):
                actual.extend(call(program, scratch, "encode", rows[start:start + 150]))
            assert len(rows) == len(actual) == len(expected)
            for row, wire, desired in zip(rows, actual, expected):
                fields = {key: value for key, value in wire.items() if key in CONTROLS or key in
                          {"error", "max_tokens", "max_completion_tokens", "max_output_tokens"}}
                assert fields == desired, (row, fields, desired)
        print(f"PASS per-chat thinking, persistence and {len(rows)} request cases on text and binary NIL")


if __name__ == "__main__":
    main()
