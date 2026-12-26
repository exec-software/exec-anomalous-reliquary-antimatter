#!/usr/bin/env python3
"""Verify live prompt-cache samples at the Matrix inference meter boundary."""

import json
import os
from pathlib import Path
import subprocess
from tempfile import TemporaryDirectory

ROOT = Path(__file__).resolve().parents[1]


def progress(total, cache, processed, elapsed):
    return {"choices": [{"delta": {"role": "assistant", "content": None}, "finish_reason": None}],
            "prompt_progress": {"total": total, "cache": cache, "processed": processed, "time_ms": elapsed}}


def verify(observe):
    # b11223 counts the cache hit in the processed prefix. The final timings
    # measure all evaluated tokens even when the last progress event was partial.
    final = {"choices": [], "usage": {"prompt_tokens": 133000, "completion_tokens": 2,
                                      "prompt_tokens_details": {"cached_tokens": 51807}},
             "timings": {"cache_n": 51807, "prompt_n": 81193, "prompt_ms": 400000,
                         "predicted_n": 2, "predicted_ms": 50}}
    frames = observe(progress(133000, 51807, 51807, 0), progress(133000, 51807, 53855, 9000),
                     "token", progress(133000, 51807, 133000, 400000), final)
    assert [m["phase"] for m in frames] == ["prefill", "prefill", "streaming", "complete"], frames
    first, second, streamed, complete = frames
    assert first["promptProgress"] == {"total": 133000, "cached": 51807, "processed": 51807, "elapsedMs": 0}
    assert first["prefillTokens"] == 0 and second["prefillTokens"] == 2048
    assert "firstTokenMs" not in first and "firstTokenMs" not in second
    assert streamed["firstTokenKind"] == "text" and complete["firstTokenMs"] == streamed["firstTokenMs"]
    assert complete["promptProgress"] == streamed["promptProgress"] == second["promptProgress"]
    assert complete["promptTokens"] == 133000 and complete["cachedPromptTokens"] == 51807
    assert complete["prefillTokens"] == 81193 and complete["promptMs"] == 400000
    assert complete["completionTokens"] == 2 and complete["decodeMs"] == 50

    invalid = [{}, {"progress": 0.5}, {"prompt_progress": [0, 1]}, {"prompt_progress": {"total": 5}},
               progress(0, 0, 0, 0), progress(100, 10, 101, 1), progress(100, 10, 9, 1),
               progress(100, -1, 0, 1), progress(100, 0, 0, -1),
               progress(100.25, 0, 2, 1), progress(100, 1.5, 2, 1), progress(100, 0, 2.3, 1),
               progress(2**53, 0, 2, 1), progress("100", 0, 1, 0), progress(100, False, 1, 0),
               progress(100, 0, None, 0), progress(100, 0, 0, "0"),
               '{"prompt_progress":{"total":1,"cache":0,"processed":1,"time_ms":1e999}}']
    ignored, = observe(*invalid)
    assert set(ignored) == {"requestStartedAt", "requestDurationMs", "phase"}, ignored

    frames = observe(progress(100, 10, 30, 2), progress(100, 10, 29, 3), progress(100, 10, 31, 1),
                     progress(101, 10, 31, 3), progress(100, 11, 31, 3), progress(100.0, 10, 30, 2.0),
                     progress(100, 10, 30, 2.125), progress(100, 10, 31, 2.125))
    assert [m["phase"] for m in frames] == ["prefill", "prefill", "prefill", "complete"], frames
    assert [(m["prefillTokens"], m["promptMs"]) for m in frames] == [(20, 2), (20, 2.125), (21, 2.125), (21, 2.125)]
    assert all("firstTokenMs" not in m for m in frames)
    maximum = 2**53 - 1
    sample, final = observe(progress(maximum, maximum - 1, maximum, 1.5))
    assert sample["prefillTokens"] == 1 and final["promptTokens"] == maximum
    ordinary, = observe({"timings": {"prompt_n": 30}})
    assert ordinary["prefillTokens"] == 30 and "promptTokens" not in ordinary and "promptProgress" not in ordinary


def main():
    sdk = Path(os.environ.get("NIL_SDK", ROOT / "build/nil-sdk"))
    compiler = Path(os.environ.get("NIL_COMPILER", sdk / "bin/nilcompiler"))
    interpreter = Path(os.environ.get("NIL_INTERPRETER", sdk / "bin/nilinterpreter"))
    std = Path(os.environ.get("NIL_STD", ROOT / "build/deps/nil/nilstd/src"))
    with TemporaryDirectory(prefix="antimatter-prompt-progress-") as work:
        program = Path(work) / "metrics.nil"
        subprocess.run([compiler, "--quiet", "--no-bundle", "--emit-binary-nil",
                        "-I", std, "-I", ROOT / "backend", "--output", program,
                        Path(__file__).with_suffix(".matrix").resolve()], cwd=work, check=True, timeout=90)

        def observe(*frames):
            inputs = [m if isinstance(m, str) else json.dumps(m) for m in frames]
            result = subprocess.run([interpreter, program, *inputs], cwd=work, check=True,
                                    capture_output=True, text=True, timeout=20)
            return [json.loads(line)["metrics"] for line in result.stdout.splitlines()]

        verify(observe)
    print("Prompt-cache prefill, malformed and stale samples, first output and final usage passed.")


if __name__ == "__main__":
    main()
