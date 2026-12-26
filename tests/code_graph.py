#!/usr/bin/env python3
"""Run the Code Graph tools through the confirmed-workspace Matrix adapter."""

import json
import os
from pathlib import Path
import shutil
import subprocess
from tempfile import TemporaryDirectory

ROOT = Path(__file__).resolve().parents[1]


def verify(tmp, invoke):
    workspace = tmp / "project"
    source = workspace / "src"
    source.mkdir(parents=True)
    outside = tmp / "outside"
    outside.mkdir()
    secret = outside / "unrelated.ts"
    secret.write_text("export function outsideOnly() {}")
    (source / "shortcut.ts").symlink_to(secret)
    for path in ("node_modules/pkg.ts", "dist/generated.ts", "src/types.d.ts"):
        (workspace / path).parent.mkdir(exist_ok=True)
        (workspace / path).write_text("export const ignored = true;")
    view = source / "view.tsx"
    view.write_text("""import { helper, other as alias } from './helpers.js';
import { remote } from 'external';
export interface Shape { size: number; }
export class Widget extends Base implements Shape {
  size = 1;
  render(): string { return helper(this.size); }
}
export const build = (count: number): Widget => {
  const made = new Widget();
  alias(made);
  remote();
  return made;
};
export function Copy() {
  return <p>It doesn't matter which 🦊.</p>;
}
export function describe(input: string): { name: string; size: number } {
  const size = input.length;
  return { name: input, size };
}
export function outer() {
  const scratch = 1;
  const shaped = () => {
    return scratch;
  };
  return shaped();
}
""")
    helpers = source / "helpers.ts"
    helpers.write_text("export function helper(value: number) { return value; }\nexport function other() {}")
    (source / "duplicates.ts").write_text("export function helper() { return false; }\nexport function remote() {}")

    def run(action, arg=None, rc=0):
        return invoke(workspace, action, arg, rc)

    def explore(symbol, **kwargs):
        return run("explore_code", dict(symbol=symbol, **kwargs))

    home = workspace / ".antimatter/codegraph"
    assert json.loads(run("settings")) == {"enabled": False}
    assert "off" in run("code_graph_status", {}, 4)
    assert not home.exists()
    assert "boolean" in run("enable", "true", 2)
    assert json.loads(run("enable", True)) == {"enabled": True}
    assert not home.exists()
    run("recovery")
    assert not home.exists()
    for malformed in ({}, {"symbol": " "}, {"symbol": "x", "path": 42},
                      {"symbol": "x", "limit": 101}, {"symbol": "x", "cwd": ".."}):
        run("explore_code", malformed, 3)
    run("code_graph_status", {"path": "../"}, 3)
    assert not home.exists()

    first = run("code_graph_status", {})
    assert "files: 3" in first and "3 file(s) re-scanned" in first, first
    assert "0 file(s) re-scanned" in run("code_graph_status", {})
    assert home.stat().st_mode & 0o777 == 0o700
    records = {}
    for path in home.glob("*.json"):
        assert path.stat().st_mode & 0o077 == 0
        record = json.loads(path.read_text())
        records[record["path"]] = (path, record)
    assert set(records) == {"src/view.tsx", "src/helpers.ts", "src/duplicates.ts"}, records.keys()
    rows = records["src/view.tsx"][1]
    definitions = {d["name"]: d for d in rows["symbols"]}
    assert "shaped" in definitions and "scratch" not in definitions and "made" not in definitions
    assert definitions["render"]["container"] == "Widget"
    assert definitions["describe"]["endLine"] == 20
    assert any(e["name"] == "Base" and e["kind"] == "extends" for e in rows["references"])
    assert "outsideOnly" not in str(records)
    assert "in Widget  (implements)" in explore("Shape")
    assert "in build" in explore("Widget")
    assert "helper  src/helpers.ts:1 (import)" in explore("render")
    found = explore("build")
    assert "alias  src/helpers.ts:2 (import)" in found and "remote  not defined in this workspace" in found, found
    assert "as alias" in explore("other")
    assert "2 definitions" in explore("helper")
    assert "return value;" in explore("helper", path="helpers.ts", limit=1)
    assert "2 definitions" in explore("helper", path="../outside")
    assert "Names containing it:" in explore("hel")
    assert "return { name: input, size };" in explore("describe")
    assert "No definition of outsideOnly" in explore("outsideOnly")

    initial = helpers.stat()
    helpers.write_text(helpers.read_text().replace("value;", "value!").replace("other", "fresh"))
    os.utime(helpers, ns=(initial.st_atime_ns, initial.st_mtime_ns))
    changed = explore("fresh")
    assert "1 definition" in changed and "1 file(s) re-scanned" in changed, changed
    stored = records["src/helpers.ts"][0]
    stored.write_text("malformed cache")
    assert "1 file(s) re-scanned" in explore("fresh")
    helpers.unlink()
    removed = explore("fresh")
    assert "No definition" in removed and "1 removed" in removed and not stored.exists(), removed
    # The module file shadows the directory's index even if only the latter
    # exports the requested name. Deleting the file must change resolution on
    # the next query, with no edit to the calling file.
    module = source / "library.ts"
    module.write_text("export function different() {}")
    (source / "library").mkdir()
    (source / "library/index.ts").write_text("export function shadow() {}")
    (source / "declarations.ts").write_text("""import { shadow } from './library';
export const first = make(1, [2, 3]), second = finish(first), third = 42;
export const testRegex = flag && /phantom()/;
export function select<T extends Shape>(input: T) { return input; }
export function through() { return shadow(); }
const ANeedle = 1;
export const BNeedleVeryLong = 2;
export function ZNeedle() { return 1; }
""" + "".join(f"const CNeedle{i} = 0;\n" for i in range(11)))
    before = explore("through")
    assert "shadow  not defined in this workspace" in before, before
    module.unlink()
    after = explore("through")
    assert "shadow  src/library/index.ts:1 (import)" in after and "1 removed" in after, after
    sibling = explore("second")
    assert "* const (exported)" in sibling and "second = finish(first)," in sibling, sibling
    assert "finish  not defined" in sibling and "make(" not in sibling, sibling
    assert "third = 42;" in explore("third")
    assert "It is called" not in explore("phantom")
    implemented = explore("Shape")
    assert "in Widget  (implements)" in implemented and "in select" not in implemented, implemented
    suggestions = explore("needle").split("Names containing it:\n", 1)[1].split("\n\n", 1)[0].splitlines()
    assert len(suggestions) == 10, suggestions
    assert [line.split()[0] for line in suggestions[:3]] == ["ZNeedle", "BNeedleVeryLong", "ANeedle"], suggestions

    # Direct imports bind only to exports of the resolved module. Track aliases
    # in both directions, including namespace members and default exports.
    (source / "service.ts").write_text("""class Internal { invoke() {} }
export function invoke() { return 'service'; }
export default class Service {}
export interface Contract {}
function privateOnly() {}
""")
    (source / "other-service.ts").write_text("""export function invoke() { return 'other'; }
export default function Alternative() { return 1; }
""")
    (source / "consumer.ts").write_text("""import Worker, { invoke as runJob, Contract as Api } from './service.js';
import * as svc from './service';
import * as alt from './other-service';
import { privateOnly } from './service';
import runAnother from './other-service';
export class Child extends Worker implements Api {}
export class FromNamespace extends svc.Service implements svc.Contract {}
export function perform() {
  runJob();
  svc.invoke();
  alt.invoke();
  new Worker();
  runAnother();
  privateOnly();
}
export function useObject(obj: any) { obj.runJob(); }
""")
    (source / "foreign.ts").write_text("""import { invoke } from 'third-party';
import * as svc from 'vendor';
export function borrowed() { invoke(); svc.invoke(); }
""")
    query = explore("perform")
    for encoded in ("runJob  src/service.ts:2 (import)", "svc.invoke  src/service.ts:2 (import)",
                    "alt.invoke  src/other-service.ts:1 (import)", "Worker  src/service.ts:3 (import)",
                    "runAnother  src/other-service.ts:2 (import)", "privateOnly  not defined in this workspace"):
        assert encoded in query, (encoded, query)
    assert "obj.runJob  not defined in this workspace" in explore("useObject")
    assert "svc.invoke  not defined in this workspace" in explore("borrowed")
    base = explore("Service")
    assert "as Worker" in base and "in Child  (extends)" in base and "in perform" in base, base
    # Default-only Service cannot also be reached as svc.Service.
    assert "in FromNamespace" not in base, base
    contract = explore("Contract")
    assert "in Child  (implements)" in contract and "in FromNamespace  (implements)" in contract, contract
    assert "as Api" in contract
    calls = explore("invoke", path="src/service.ts")
    assert "CALLED BY (2)" in calls and "src/consumer.ts:9" in calls and "src/consumer.ts:10" in calls, calls
    assert "as runJob" in calls and "in borrowed" not in calls and "in useObject" not in calls, calls
    assert "src/consumer.ts:11" not in calls, calls
    other_calls = explore("invoke", path="other-service.ts")
    assert "CALLED BY (1)" in other_calls and "src/consumer.ts:11" in other_calls, other_calls
    assert "as runJob" not in other_calls, other_calls
    assert "in perform" in explore("Alternative")
    # Removing the export changes caller resolution without modifying its users.
    (source / "other-service.ts").write_text("export function replaced() {}")
    changed_resolution = explore("perform")
    assert "alt.invoke  not defined in this workspace" in changed_resolution, changed_resolution
    assert "runAnother  not defined in this workspace" in changed_resolution, changed_resolution

    # A late export list is common in the original desktop, for example
    # WorkspaceCache in engineIpc.ts. Forward it under two public names,
    # including a local import followed by an export from a barrel.
    (source / "engine.ts").write_text("""class WorkspaceCache {}
interface ICache {}
function openCache() { return new WorkspaceCache(); }
function notPublic() {}
export { WorkspaceCache, type ICache, openCache as open };
""")
    (source / "engine-other.ts").write_text("export class WorkspaceCache {}")
    folder = source / "public"
    folder.mkdir()
    barrel = folder / "index.ts"
    barrel.write_text("""export { WorkspaceCache as Cache, type ICache as Contract, open as start } from '../engine.js';
export { notPublic as unavailable } from '../engine';
""")
    (source / "entry.ts").write_text("""import { Cache as LocalCache, start } from './public';
export { LocalCache as default, start as boot };
export type { Contract as Shape } from './public';
""")
    (source / "client.ts").write_text("""import { WorkspaceCache, openCache } from './engine';
import Sdk, { boot as loadCache, Shape as CacheShape } from './entry';
import * as api from './public';
import { unavailable } from './public';
export class Derived extends Sdk implements CacheShape {}
export class Nested extends api.Cache implements api.Contract {}
export function configure() {
  new WorkspaceCache();
  new Sdk();
  new api.Cache();
  loadCache();
  api.start();
  openCache();
  unavailable();
}
""")
    configured = explore("configure")
    for label in ("WorkspaceCache", "Sdk", "api.Cache"):
        assert f"{label}  src/engine.ts:1 (import)" in configured, configured
    for label in ("loadCache", "api.start"):
        assert f"{label}  src/engine.ts:3 (import)" in configured, configured
    for label in ("openCache", "unavailable"):
        assert f"{label}  not defined in this workspace" in configured, configured
    cache = explore("WorkspaceCache", path="src/engine.ts")
    assert "* class (exported)  src/engine.ts:1" in cache, cache
    assert cache.count("in configure") == 3 and "in openCache" in cache, cache
    assert "in Derived  (extends)" in cache and "in Nested  (extends)" in cache, cache
    contract = explore("ICache")
    assert "in Derived  (implements)" in contract and "in Nested  (implements)" in contract, contract
    opens = explore("openCache")
    assert opens.count("in configure") == 2 and "as loadCache" in opens, opens
    assert "in configure" not in explore("notPublic")
    # Only the re-export changes. All intermediate records remain valid, and
    # incoming edges must filter by the final definition's path.
    barrel.write_text("export { WorkspaceCache as Cache } from '../engine-other';")
    redirected = explore("configure")
    assert "1 file(s) re-scanned" in redirected, redirected
    assert "Sdk  src/engine-other.ts:1 (import)" in redirected and "api.Cache  src/engine-other.ts:1 (import)" in redirected
    assert "loadCache  not defined" in redirected and "api.start  not defined" in redirected
    assert explore("WorkspaceCache", path="src/engine.ts").count("in configure") == 1
    assert explore("WorkspaceCache", path="engine-other.ts").count("in configure") == 2
    # Cycles and non-relative forwarding links never fall back to unrelated
    # definitions elsewhere in the workspace.
    barrel.write_text("export { default as Cache } from '../entry';\nexport { openCache as start } from 'third-party';")
    cyclic = explore("configure")
    for label in ("Sdk", "api.Cache", "loadCache", "api.start"):
        assert f"{label}  not defined in this workspace" in cyclic, cyclic

    # The original's hag-production-beholdd fixture forwards every export
    # except a handful of local overrides. Star links are resolved against
    # current records, including calls through a namespace and renamed links.
    (source / "backend.ts").write_text("""export function status() {}
export function restart() {}
export default class Primary {}
function secretImpl() {}
export class Options { static defaults() {} }
export interface Settings {}
export { status as inspect };
""")
    (source / "shim.ts").write_text("""export * from './backend.js';
export function restart() {}
""")
    (source / "sdk.ts").write_text("""export * from './shim';
export * as tools from './shim';
export { inspect as probe } from './shim';
export { restart as $restart } from './shim';
""")
    (source / "app.ts").write_text("""import Missing, { status as readStatus, restart, probe, secretImpl, tools as client } from './sdk';
import * as sdk from './sdk';
import { Options } from './backend';
export class Config extends client.Options implements sdk.Settings {}
export function checkStatus() {
  readStatus();
  restart();
  sdk.inspect();
  probe();
  client.status();
  secretImpl();
  new Missing();
  Options.defaults();
}
""")
    result = explore("checkStatus")
    for label in ("readStatus", "sdk.inspect", "probe", "client.status"):
        assert f"{label}  src/backend.ts:1 (import)" in result, result
    assert "restart  src/shim.ts:2 (import)" in result, result
    assert "Options.defaults  src/backend.ts:5 (unique name)" in result and "in checkStatus" in explore("defaults"), result
    for label in ("secretImpl", "Missing"):
        assert f"{label}  not defined in this workspace" in result, result
    status = explore("status")
    assert status.count("in checkStatus") == 4 and "as readStatus" in status and "as probe" in status, status
    assert "in Config  (extends)" in explore("Options")
    assert "in Config  (implements)" in explore("Settings")
    assert "in checkStatus" not in explore("restart", path="src/backend.ts")

    # Duplicate routes to the same binding agree. Distinct wildcard matches
    # are ambiguous. A cycle cannot hide a unique result on another branch.
    branch = source / "branch.ts"
    branch.write_text("export * from './sdk';\nexport * from './backend';")
    sdk = source / "sdk.ts"
    sdk.write_text("export * from './branch';\nexport * from './shim';")
    diamond = explore("checkStatus")
    assert "readStatus  src/backend.ts:1 (import)" in diamond and "restart  not defined" in diamond, diamond
    assert "client.status  not defined" in diamond and explore("status").count("in checkStatus") == 2, diamond
    branch.write_text("export function status() {}")
    collision = explore("checkStatus")
    assert "1 file(s) re-scanned" in collision and "readStatus  not defined" in collision, collision
    assert "as readStatus" not in explore("status", path="src/backend.ts")
    sdk.write_text(sdk.read_text() + "\nexport { status } from './branch';")
    chosen = explore("checkStatus")
    assert "1 file(s) re-scanned" in chosen and "readStatus  src/branch.ts:1 (import)" in chosen, chosen
    assert "as readStatus" in explore("status", path="src/branch.ts")

    pathological = source / "malformed.ts"
    pathological.write_text("(" * 260)
    assert "PARTIAL INDEX" in run("code_graph_status", {})
    repeat = run("code_graph_status", {})
    assert "0 file(s) re-scanned" in repeat and "Skipped 1" in repeat, repeat
    pathological.write_text("export function recovered() {}")
    assert "1 definition" in explore("recovered")
    (source / "big.ts").write_bytes(b" " * 262145)
    assert "PARTIAL INDEX" in run("code_graph_status", {})

    second = tmp / "second"
    original = second / ".antimatter/codegraph"
    original.mkdir(parents=True)
    legacy = original / "v1"
    legacy.write_text("original")
    (second / "plain.ts").write_text("export function second() {}")
    assert "No definition of Widget" in invoke(second, "explore_code", {"symbol": "Widget"})
    assert (original / "next").is_dir()
    foreign = tmp / "foreign"
    foreign.mkdir()
    (foreign / ".antimatter").symlink_to(outside, target_is_directory=True)
    invoke(foreign, "code_graph_status", {}, 4)
    assert sorted(outside.iterdir()) == [secret]

    sentinel = home / "unrelated"
    sentinel.write_text("do not delete")
    assert "could not be cleaned" in run("enable", False, 2)
    assert json.loads(run("settings")) == {"enabled": False}
    assert "off" in run("code_graph_status", {}, 4)
    assert sentinel.read_text() == "do not delete"
    assert legacy.read_text() == "original" and not (original / "next").exists()
    sentinel.unlink()
    assert json.loads(run("enable", False)) == {"enabled": False}
    assert not home.exists() and (workspace / ".antimatter/.gitignore").exists()
    run("enable", True)
    run("code_graph_status", {})
    shutil.rmtree(home)
    assert "was removed" in run("code_graph_status", {}, 4)
    assert not home.exists()
    run("enable", False)


def main():
    sdk = Path(os.environ.get("NIL_SDK", ROOT / "build/nil-sdk"))
    compiler = Path(os.environ.get("NIL_COMPILER", sdk / "bin/nilcompiler"))
    interpreter = Path(os.environ.get("NIL_INTERPRETER", sdk / "bin/nilinterpreter"))
    std = Path(os.environ.get("NIL_STD", ROOT / "build/deps/nil/nilstd/src"))
    web = Path(os.environ.get("NIL_WEB_SRC", ROOT / "build/deps/nil-web/src"))
    with TemporaryDirectory(prefix="antimatter-next-graph-") as directory:
        tmp = Path(directory)
        profile = tmp / "private profile"
        profile.mkdir(mode=0o700)
        program = tmp / "code-graph.nil"
        subprocess.run([compiler, "--quiet", "--no-bundle", "--emit-binary-nil",
                        "-I", std, "-I", web, "-I", ROOT / "backend", "--output", program,
                        ROOT / "tests/code_graph.matrix"], cwd=tmp, check=True, timeout=90)

        def invoke(workspace, name, args=None, rc=0):
            result = subprocess.run([interpreter, program, profile, workspace, name, json.dumps(args)],
                                    cwd=tmp, capture_output=True, text=True, timeout=25)
            assert result.returncode == rc, (name, result.returncode, result.stdout, result.stderr)
            return result.stdout

        verify(tmp, invoke)
    print("Code Graph indexing, refresh, queries, permissions and cleanup passed.")


if __name__ == "__main__":
    main()
