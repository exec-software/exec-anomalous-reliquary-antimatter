#!/usr/bin/env python3
"""Verify v55 Movie ComfyUI workflow preparation without submitting a graph."""

import json
import os
from pathlib import Path
import subprocess
import tempfile


ROOT = Path(__file__).resolve().parents[1]
WAN = "wan-2-2-comfy"
PROMPT = 'A "blue" light — λ 🌒, 50% and %seed% \\ $1'
NEGATIVE = 'No "snow" or %prompt% \\'
MODEL = 'model%width%\\synthetic'


def run_cases(interpret):
    label_key = '%prompt% "setting" \\ λ'
    source = {
        "3": {"class_type": "FixtureEncoder", "inputs": {
            "text": "%prompt%", "negative": "%negative%", "width": "%width%", "height": "%height%",
            "connection": ["9", 0, True, None], "nested": [{"fps": "%fps%", "frames": "%frames%"}],
            "seed": "%seed%", "seconds": "%seconds%", "model": "%model%",
            "prefix": "🌙 λ: %prompt% | %negative% | %model% | %width%x%height% | %seconds% seconds",
            "awkward": "%%prompt%% and %unknown%prompt% and %Width% and %unknown%",
            label_key: "keep the key",
        }},
        "9": {"class_type": "FixtureOutput", "inputs": {}, "_meta": {"title": "Seed %seed%"}},
    }
    graph, inputs, seed, notes = interpret(source, seconds="1.25")
    assert graph == {
        "3": {"class_type": "FixtureEncoder", "inputs": {
            "text": PROMPT, "negative": NEGATIVE, "width": 1280, "height": 704,
            "connection": ["9", 0, True, None], "nested": [{"fps": 24, "frames": 29}],
            "seed": 4294967295, "seconds": 1.25, "model": MODEL,
            "prefix": f"🌙 λ: {PROMPT} | {NEGATIVE} | {MODEL} | 1280x704 | 1.25 seconds",
            "awkward": f"%{PROMPT}% and %unknown%prompt% and %Width% and %unknown%",
            label_key: "keep the key",
        }},
        "9": {"class_type": "FixtureOutput", "inputs": {}, "_meta": {"title": "Seed 4294967295"}},
    }, graph
    assert inputs == {"prompt", "negative", "width", "height", "frames", "fps", "seconds", "seed", "model"}
    assert not notes and seed == 4294967295
    assert type(graph["3"]["inputs"]["width"]) is int and type(graph["3"]["inputs"]["seconds"]) is float
    generic, _, _, _ = interpret(source, generator="fixture-comfy", seconds="1.25")
    assert generic["3"]["inputs"]["nested"][0]["frames"] == 30
    for seconds, expected in (("0.001", 1), ("0.125", 5), ("4", 97), ("120", 2881)):
        wan, _, _, _ = interpret(source, seconds=seconds)
        assert wan["3"]["inputs"]["nested"][0]["frames"] == expected
    assert "settings are invalid" in interpret(source, seconds="0", error=True)

    sparse = {
        "1": {"class_type": "Fixture", "inputs": {"array": [None, "[%prompt%]", {"frames": "%frames%"}]},
              "_meta": {"seed": "%seed%", "negative": "%negative%"}},
        "2": {"inputs": {"width": "%width%", "height": "%height%", "fps": "%fps%"}},
        "3": {"class_type": "Fixture", "inputs": ["%prompt%", "%width%", "%seconds%"]},
        "4": {"class_type": "  ", "inputs": {"height": "%height%"}},
    }
    graph, inputs, seed, notes = interpret(sparse)
    assert inputs == {"prompt", "frames"} and seed is None
    assert notes == [
        "This workflow has no %seed% input. Its seed is unknown; any requested seed was not applied.",
        "This workflow has no %negative% input. The requested negative prompt was not applied.",
        "The workflow controls width, height, frame rate; those requested settings were not applied.",
    ]
    assert graph["1"]["inputs"]["array"] == [None, f"[{PROMPT}]", {"frames": 97}]
    assert graph["1"]["_meta"] == {"seed": 4294967295, "negative": NEGATIVE}
    assert graph["2"]["inputs"] == {"width": 1280, "height": 704, "fps": 24}
    assert graph["3"]["inputs"] == [PROMPT, 1280, 4]
    assert not any("%negative%" in line for line in interpret(sparse, negative="")[3])
    duration_note = interpret({"1": {"class_type": "Fixture", "inputs": {"prompt": "%prompt%"}}})[3][-1]
    assert "width, height, duration, frame rate;" in duration_note

    for graph in [
        {"1": {"class_type": "Fixture", "inputs": {"%prompt%": "label"}, "_meta": {"title": "%prompt%"}}},
        {"1": {"class_type": "Fixture", "inputs": ["%prompt%"]}},
        {"1": {"class_type": " ", "inputs": {"text": "%prompt%"}}},
        {"meta": {"deeper": {"class_type": "Fixture", "inputs": {"text": "%prompt%"}}}},
        {"inputs": {"text": "%prompt%"}},
    ]:
        assert "does not use the Movie prompt" in interpret(graph, error=True)
    assert "editor workflow" in interpret({"nodes": [], "links": []}, error=True)
    for invalid in ({}, [], None, 5):
        assert "does not contain a ComfyUI API workflow" in interpret(invalid, error=True)
    assert "Save (API format)" in interpret(b"broken JSON", error=True)
    assert "no ComfyUI workflow configured" in interpret(b"", error=True)
    padded = json.dumps(source).encode().ljust(1048576)
    assert interpret(padded)[1] == {"prompt", "negative", "width", "height", "frames", "fps", "seconds", "seed", "model"}
    assert "exceeds 1 MiB" in interpret(b" " * 1048577, error=True)
    large = {"1": {"class_type": "Fixture", "inputs": {"text": "%prompt%" * 2300}}}
    assert "exceeds 8 MiB" in interpret(large, prompt="x" * 4000, error=True)


def main():
    sdk = Path(os.environ.get("NIL_SDK", ROOT / "build/nil-sdk"))
    stdlib = Path(os.environ.get("NIL_STD", ROOT / "build/deps/nil/nilstd/src"))
    compiler = Path(os.environ.get("NIL_COMPILER", sdk / "bin/nilcompiler"))
    interpreter = Path(os.environ.get("NIL_INTERPRETER", sdk / "bin/nilinterpreter"))
    with tempfile.TemporaryDirectory(prefix="antimatter-comfy-workflow-") as scratch:
        directory = Path(scratch)
        data = directory / "fixture.json"
        for name, options in (("text", []), ("binary", ["--emit-binary-nil"])):
            artifact = directory / f"{name}.nil"
            subprocess.run([compiler, "--quiet", "--no-bundle", *options, "-I", stdlib, "-I", ROOT / "backend",
                            "-o", artifact, ROOT / "tests/movie_comfy_workflow.matrix"], check=True, timeout=30)

            def interpret(source, *, generator=WAN, seconds="4", prompt=PROMPT, negative=NEGATIVE, error=False):
                data.write_bytes(source if isinstance(source, bytes) else json.dumps(source).encode())
                result = subprocess.run([interpreter, "--no-ai", artifact, "--", data,
                                         generator, prompt, negative, seconds, MODEL],
                                        text=True, capture_output=True, timeout=15)
                assert result.returncode == int(error), result.stdout[:300] + result.stderr
                if error:
                    return result.stdout
                graph, inputs, seed, *notes = result.stdout.splitlines()
                return json.loads(graph), set(json.loads(inputs)), json.loads(seed), notes

            run_cases(interpret)
    print("Text and binary NIL passed ComfyUI API validation, structural substitution, input notes, and expansion limits.")


if __name__ == "__main__":
    main()
