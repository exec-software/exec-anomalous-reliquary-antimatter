#!/usr/bin/env python3
"""Exercise the Ny extractor directly, including offsets in UTF-16 code units."""

import json
import os
from pathlib import Path
import subprocess
from tempfile import TemporaryDirectory

ROOT = Path(__file__).resolve().parents[1]


def verify(scan):
    source = """// 🦊
export const zipped: Map<Key, Array<Value>> = zip<Key, Value>(keys, values), next = finish(zipped);
export const pair = <T, U>(x: T, y: U) => combine<T, U>(x, y);
const lower = x < y, upper = other > (n);
const gi = 1;
const pattern = /phantom()/gi;
"""
    scanned = scan(source, "examples/🦊.tsx")
    assert scanned["language"] == "tsx" and scanned["bytes"] == len(source.encode())
    assert scanned["lines"] == source.count("\n") + 1
    symbols = {row["name"]: row for row in scanned["symbols"]}
    assert list(symbols) == ["zipped", "next", "pair", "lower", "upper", "gi", "pattern"], symbols

    def excerpt(row):
        return source.encode("utf-16-le")[row["startOffset"] * 2:row["endOffset"] * 2].decode("utf-16-le")

    assert excerpt(symbols["zipped"]) == source.splitlines()[1].split(" next")[0]
    assert excerpt(symbols["next"]) == "next = finish(zipped);"
    assert excerpt(symbols["pair"]) == source.splitlines()[2]
    assert all(symbols[name]["exported"] for name in ("zipped", "next", "pair"))
    assert [(row["kind"], row["name"], row["from"]) for row in scanned["references"]] == [
        ("call", "zip", "zipped"), ("call", "finish", "next"), ("ref", "zipped", "next"),
        ("call", "combine", "pair"),
    ], scanned

    source = """import type { Bounds } from './types';
export interface Memo<T extends Bounds> extends Base<T>, Cache<T> {
  readonly key?: string
  lookup?<U>(key: U): Promise<T>
  clear(): void, remove?(id: number): void;
}
export default class RecordSet<K extends Bounds = Bounds> extends Container<K> implements Memo<K>, Display {
  private readonly size!: number;
  public async fetch<T extends Bounds>(key: T): Promise<K> {
    return await lookup?.<T, K>(key);
  }
}
"""
    graph = scan(source)
    definitions = {row["name"]: row for row in graph["symbols"]}
    assert definitions["RecordSet"]["default"] is True
    assert "default" not in definitions["Memo"]
    for name in ("key", "lookup", "clear", "remove"):
        assert definitions[name]["container"] == "Memo"
    assert excerpt(definitions["key"]) == "key" and excerpt(definitions["size"]) == "size"
    assert excerpt(definitions["lookup"]) == "lookup?<U>(key: U): Promise<T>"
    assert excerpt(definitions["clear"]) == "clear(): void,"
    assert excerpt(definitions["fetch"]).startswith("public async fetch")
    assert [(row["from"], row["kind"], row["name"]) for row in graph["references"] if row["kind"] != "ref"] == [
        ("Memo", "extends", "Base"), ("Memo", "extends", "Cache"),
        ("RecordSet", "extends", "Container"), ("RecordSet", "implements", "Memo"),
        ("RecordSet", "implements", "Display"), ("fetch", "call", "lookup"),
    ], graph

    # Explicit lists can precede the local import. Keep the public spelling
    # alongside its actual source instead of inventing a new definition.
    named = scan("""export { launch as run, type Status, execute as start, direct };
import { perform as execute } from './runner';
import launch from './entry';
export type { Bounds as Constraint } from './types';
export { default as Service, invoke as call } from './svc';
interface Status {}
function direct() {}
export default direct;
""")
    assert [(row["name"], row["target"], row["source"]) for row in named["exports"]] == [
        ("Constraint", "Bounds", "./types"), ("Service", "default", "./svc"), ("Status", "Status", ""),
        ("call", "invoke", "./svc"), ("default", "direct", ""), ("direct", "direct", ""),
        ("run", "default", "./entry"), ("start", "perform", "./runner"),
    ], named
    assert [item["name"] for item in named["symbols"]] == ["Status", "direct"]
    assert len(named["imports"]) == 2 and not named["references"]
    malformed = scan("""export { invisible } from ;
export { missing as };
export default factory();
export function after() {}
""")
    assert not malformed["exports"] and [item["name"] for item in malformed["symbols"]] == ["after"], malformed
    assert [(row["name"], row["kind"]) for row in malformed["references"]] == [("factory", "call")]

    stars = scan("""export * from './engine';
export * as api from './api.js';
export type * from './types';
import * as ops from './ops';
export { ops as commands };
export * from ;
export * as broken from '';
export * as from './invalid';
export const after = 1;
""")
    assert [(row["name"], row["target"], row["source"]) for row in stars["exports"]] == [
        ("*", "*", "./engine"), ("*", "*", "./types"), ("api", "*", "./api.js"), ("commands", "*", "./ops"),
    ], stars
    assert [item["name"] for item in stars["symbols"]] == ["after"] and not stars["references"]

    # Neither incomplete generics nor a long chain of unpaired comparisons
    # should swallow declarations after the statement boundary.
    malformed = scan("const x = a " + "< b " * 2048 + ";\nexport function after() { return run(); }")
    assert [row["name"] for row in malformed["symbols"]] == ["x", "after"], malformed
    assert [(e["name"], e["from"]) for e in malformed["references"]] == [("run", "after")]


def main():
    sdk = Path(os.environ.get("NIL_SDK", ROOT / "build/nil-sdk"))
    compiler = Path(os.environ.get("NIL_COMPILER", sdk / "bin/nilcompiler"))
    interpreter = Path(os.environ.get("NIL_INTERPRETER", sdk / "bin/nilinterpreter"))
    std = Path(os.environ.get("NIL_STD", ROOT / "build/deps/nil/nilstd/src"))
    with TemporaryDirectory(prefix="antimatter-code-graph-scanner-") as directory:
        program = Path(directory) / "scan.nil"
        subprocess.run([compiler, "--quiet", "--no-bundle", "--emit-binary-nil",
                        "-I", std, "-I", ROOT / "backend", "--output", program,
                        ROOT / "tests/code_graph_scanner.matrix"], cwd=directory, check=True, timeout=60)

        def scan(source, path="src/sample.ts"):
            result = subprocess.run([interpreter, program, path, source], cwd=directory, check=True,
                                    capture_output=True, text=True, timeout=20)
            return json.loads(result.stdout)

        verify(scan)
    print("Code Graph generic spans, constrained inheritance, class and interface members and UTF-16 offsets passed.")


if __name__ == "__main__":
    main()
