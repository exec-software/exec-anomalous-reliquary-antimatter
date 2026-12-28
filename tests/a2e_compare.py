#!/usr/bin/env python3
# Copyright (C) MMVIII - MMXXVI Execute Software.  All rights reserved.
# SPDX-License-Identifier: MIT
"""Compare a Linux release with a hosted Anomalous build of the same Antimatter sources."""

import argparse
from collections import Counter
from hashlib import sha256
import json
import os
from pathlib import Path
import shutil
import struct
import subprocess
import sys
import tempfile
import traceback

import a2e_desktop
import a2e_native
import a2e_state
import elf_package


EXECUTION = "linux-hosted-nil"
RUNTIME = ("bin/nilinterpreter", "bin/nilbuild", "lib/libnilwebview.so")
ROLES = ("server", "desktop")
STARTUP_SCHEMA = "a2e.linux.probe.v4"
CATALOG_SCHEMA = "a2e.linux.probe.v5"
HEALTH_SCHEMA = a2e_state.HEALTH_SCHEMA
PARTICLE_SCHEMA = a2e_state.PARTICLE_SCHEMA
LOCAL_LIMITS = {HEALTH_SCHEMA: 256, PARTICLE_SCHEMA: 288}
DESKTOP_OPS = [
    "webview.v1.configure", "webview.v1.window", "webview.v1.show", "webview.v1.close",
    "std_time.monotonic_milliseconds", "webview.v1.poll", "webview.v1.event_number",
    "webview.v1.event_text", "webview.v1.release_event", "webview.v1.set_minimum_window_size",
    "webview.v1.navigate", "webview.v1.evaluate_function",
]
SERVER_OPS = [
    "file.exists", "file.create_private_directory", "file.is_private_directory", "file.acquire_file_lock",
    "std_time.now", "net.listen", "net.set_blocking", "net.watch", "std_time.monotonic_milliseconds",
    "random.hex", "file.is_executable", "file.inspect_rooted_directory", "file.probe_verified_rooted_path",
    "file.create_verified_rooted_private_directory",
]
CATALOG_OPS = [
    "file.list_verified_rooted_directory", "file.inspect_verified_rooted_directory",
    "file.read_owned_rooted_snapshot", "random.bytes", "checksum.sha256_hex",
]


def expected_probe_policy(schema, adapter, pattern=None):
    if schema not in (STARTUP_SCHEMA, CATALOG_SCHEMA, *LOCAL_LIMITS):
        raise AssertionError("Expected a signed v4 startup, v5 catalog, v10 or v11 health policy")
    expected = {
        "schema": schema,
        "adapter_sha256": adapter,
        "operations": {"desktop": DESKTOP_OPS, "server": SERVER_OPS},
        "smoke": {"script_sha256": a2e_desktop.PAGE_CHECK,
                  "setup_function": "antimatter__setup__default_setup", "sleep_ms": 25},
        "paired_server": {"execution": EXECUTION, "role": "server",
                          "network": "private-loopback", "profile": "disposable"},
        "startup": {"random_bytes": 24, "draws": 1, "root": "/state",
                    "git_candidates": ["/usr/bin/git", "/bin/git"], "child": "model-downloads"},
    }
    if schema in (CATALOG_SCHEMA, *LOCAL_LIMITS):
        expected["operations"]["server"] = SERVER_OPS + CATALOG_OPS
        expected["catalog"] = {
            "path": "/state/model-downloads", "limit": 4096, "reply_bytes": 1024,
            "fixtures": list(a2e_state.CATALOG),
            "missing": ["pensieve", "ny-tools.json", "tasks.json", "idle-compaction.json",
                        "impulse-schedule.json", "/share/antimatter/vendor/pensieve"],
            "snapshot_bytes": 4096, "journal_bytes": 16, "draws": 1,
            "settings": "/state/dimension-settings", "lock": "settings.lock", "checksum": "ADKS1-empty",
        }
    if schema in LOCAL_LIMITS:
        if not pattern:
            raise AssertionError("Missing SDK pattern adapter")
        expected["operations"]["server"].extend([
            "file.write_bytes_durable", "file.is_private_regular_file", "file.read_regular_bytes",
            "file.file_lock_is_held", "regex.search", "net.wait", "net.next_ready", "net.accept",
            "net.set_no_delay", "net.peer_address", "net.receive", "net.received", "net.send_some",
            "net.unwatch", "net.close",
        ])
        expected["pattern_sha256"] = pattern
        expected["settings"] = {
            "fixtures": ["settings", "settings-reopen"], "path": "/state/dimension-settings/settings.bin",
            "read_limit": 262144, "reopen": "same-inode-read-only",
            "create_sha256": sha256(a2e_state.INITIAL_STORE).hexdigest(),
            "replace_sha256": sha256(a2e_state.MIGRATION_STORE).hexdigest(),
        }
        expected["relay"] = {
            "fixtures": list(a2e_state.RELAY), "random_bytes": 8, "draws": 1,
            "runtime": "/runtime", "home": "/home", "sdk_candidates": list(a2e_state.SDK_PATHS),
            "missing": ["model-download-location", "goetic-preferences.json"],
        }
        expected["engine"] = {
            "fixtures": list(a2e_state.ENGINE), "keyring": "off", "search_path": "/usr/bin:/bin",
            "beholdd": list(a2e_state.BEHOLDD), "manifest": a2e_state.MANIFEST, "read_limit": 65536,
            "missing": ["/home/.beholdd/config.v2.yaml", "/state/vendor/beholdd/share/config.example.yaml",
                        "/state/vulkan-workload-selection.json", "/state/image-generation.json",
                        "/state/audio-generation.json"],
            "tools": ["git", "gh"],
        }
        expected["movie"] = {
            "fixtures": list(a2e_state.MOVIE), "call_limit": 8192, "clock_limit": 96, "local_limit": LOCAL_LIMITS[schema],
            "missing": list(a2e_state.MOVIE_FILES), "rooted_missing": ["/state/universes", "/state/node-agent"],
            "profile_missing": ["/state/desktop-avatar.json", "/state/features.json", "/state/local-providers.json"],
            "wait": {"timeout_ms": 100, "count": 1, "ready": 0},
        }
        expected["health"] = {
            "fixtures": list(a2e_state.HEALTH), "call_limit": 8192, "clock_limit": 128, "local_limit": LOCAL_LIMITS[schema],
            "clients": 1, "wait": {"timeout_ms": 100, "count": 2, "ready": 1},
            "request": {"method": "GET", "path": "/healthz", "max_bytes": 128},
            "response": {"status": 200, "max_bytes": 1024},
        }
    return expected


def check_probe_policy(policy, adapter, pattern=None):
    """Check the signed authority independently of the runtime verifier."""
    expected = expected_probe_policy(policy["schema"], adapter, pattern)
    # Compare the two descriptors byte-for-byte against their own editions below.
    actual = policy.copy()
    for key in ("desktop_anpg", "listener_anpg"):
        if not isinstance(actual.pop(key, None), str):
            raise AssertionError(f"Missing {key} probe descriptor")
    # JSON distinguishes integer limits from floats and booleans.
    if json.dumps(actual, sort_keys=True) != json.dumps(expected, sort_keys=True):
        raise AssertionError("Unexpected signed Linux probe scope, operations or adapter")


def check_targets(role, meta, operations):
    """Count literal service sites, including calls that probes never activate."""
    families = Counter()
    targets = set()
    for row in meta["interop_targets"]:
        namespace, target, sites = row["namespace"], row["target"], row["sites"]
        if (set(row) != {"namespace", "target", "sites"} or type(sites) is not int or sites <= 0
                or not isinstance(namespace, str) or not namespace or not isinstance(target, str) or not target
                or (namespace, target) in targets):
            raise AssertionError(f"Invalid {role} interop target metadata")
        targets.add((namespace, target))
        family = "intrinsic." + target.partition(".")[0] if namespace == "intrinsic" else namespace
        families[family] += sites
    requested = {("std_time", op.removeprefix("std_time.")) if op.startswith("std_time.") else ("intrinsic", op)
                 for op in operations}
    # Some compilers lower the wall clock directly. It can satisfy this
    # server operation without contributing a single literal interop site.
    if role == "server" and ("std_time", "now") in requested - targets:
        opcodes = meta.get("opcodes")
        count = opcodes.get("TIME_NOW") if type(opcodes) is dict else None
        if type(count) is int and 0 < count <= 1_000_000:
            requested.remove(("std_time", "now"))
    if (not requested <= targets or dict(families) != meta["service_families"]
            or type(meta["unique_direct_interop_targets"]) is not int or len(targets) != meta["unique_direct_interop_targets"]
            or type(meta["direct_interop_sites"]) is not int or sum(families.values()) != meta["direct_interop_sites"]
            or any(type(n) is not int for n in meta["service_families"].values())):
        raise AssertionError(f"Probe operations and static {role} service inventory disagree")
    if role == "desktop":
        sleeps = meta["opcodes"].get("TIME_SLEEP")
        if type(sleeps) is not int or sleeps <= 0:
            raise AssertionError("Missing desktop smoke sleep instruction")


def fingerprint(path):
    with path.open("rb") as stream:
        digest = sha256()
        for block in iter(lambda: stream.read(1024 * 1024), b""):
            digest.update(block)
        return {"bytes": stream.tell(), "sha256": digest.hexdigest()}


def renderer_files(directory):
    return {path.relative_to(directory).as_posix(): fingerprint(path)
            for path in sorted(directory.rglob("*")) if path.is_file()}


def check_hosted_layout(hosted):
    for path in hosted.rglob("*"):
        if path.is_symlink() and not path.resolve(strict=True).is_relative_to(hosted):
            raise AssertionError(f"A2E package link escapes the relocated bundle: {path}")
        if (path.name in {"antimatter-next.an", "a2e.json"}
                or path.suffix in {".nil", ".lz4", ".anpg"}
                or path == hosted / "share/antimatter/renderer"):
            raise AssertionError(f"Unexpected loose guest content: {path.relative_to(hosted)}")
    for name in ("antimatter", "a2e"):
        executable = hosted / name
        if not executable.is_file() or not os.access(executable, os.X_OK):
            raise AssertionError(f"The A2E package needs an executable {name}")


def unpack_reliquary(root, hosted, report):
    check_hosted_layout(hosted)
    archive = hosted / "antimatter-next.re"
    key = hosted / "libexec/reliquary.pub"
    if key.stat().st_size != 32:
        raise AssertionError("Expected a raw 32-byte Ed25519 public key")
    identity = {**fingerprint(archive), "key_sha256": fingerprint(key)["sha256"]}
    verified = root / "verified"
    # Verify in a separate process and directory. The two real launchers
    # receive neither this projection nor its path in their environments.
    result = subprocess.run([hosted / "a2e", "unpack", archive, verified], cwd=root,
                            env=elf_package.private_env(root / "inspection"), check=True,
                            stdout=subprocess.PIPE, text=True, timeout=60)
    receipt = json.loads(result.stdout)
    if (receipt.get("event") != "reliquary.admitted" or receipt.get("executed") is not False
            or receipt.get("native_anomalous_execution") is not False or receipt.get("execution") != EXECUTION
            or receipt.get("profile") != "A2E1" or receipt.get("signature") != "Ed25519"
            or any(receipt.get(key) != value for key, value in identity.items())):
        raise AssertionError("Reliquary inspection receipt does not match the signed archive and key")
    if verified.is_symlink() or not verified.is_dir() or any(p.is_symlink() for p in verified.rglob("*")):
        raise AssertionError("Expected a standalone verified guest tree without symlinks")
    if (receipt["entry"] != "antimatter-next.an" or receipt["application"] != "antimatter-next"
            or receipt["architecture"] != "x86_64" or receipt["abi"] != "ANPG-v1"
            or receipt["grants"] != ["edition_read"]):
        raise AssertionError("Unexpected verified application, entry or grant")
    report["reliquary"] = receipt
    return verified


def check_manifest(linux, hosted, verified, files, report):
    manifest = json.loads((verified / "a2e.json").read_text(encoding="utf-8"))
    if manifest.get("schema") != "a2e.antimatter.v1" or set(manifest["roles"]) != set(ROLES):
        raise AssertionError("Expected an a2e.antimatter.v1 manifest for server and desktop")
    if manifest.get("execution") != EXECUTION or manifest.get("native_anomalous_execution") is not False:
        raise AssertionError("Manifest must declare Linux-hosted NIL execution after ANPG delivery")
    if manifest.get("delivery") != "ANPG v1, int 0xf4, LZ4 block":
        raise AssertionError("Unexpected A2E delivery format")
    report.update({key: manifest[key] for key in ("schema", "execution", "native_anomalous_execution", "delivery")})
    receipt = report["reliquary"]
    if (receipt["image_sha256"] != manifest["image_sha256"] or receipt["runtime"] != manifest["runtime"]
            or receipt["roles"] != {role: manifest["roles"][role]["sha256"] for role in ROLES}):
        raise AssertionError("Inspection receipt disagrees with the signed runtime or application manifest")
    policy = manifest["linux_probe"]
    pattern = (fingerprint(hosted / "libexec/probe-pattern")["sha256"]
               if policy["schema"] in LOCAL_LIMITS else None)
    check_probe_policy(policy, fingerprint(hosted / "libexec/probe-webview")["sha256"], pattern)
    report["linux_probe_policy"] = policy

    image = verified / "antimatter-next.an"
    identity = fingerprint(image)
    if identity["sha256"] != manifest["image_sha256"] or elf_package.elf_type(image) != 2:
        raise AssertionError("A2E guest image hash or ELF type mismatch")
    report["image"] = {"format": "ELF64 x86-64 ET_EXEC", **identity}
    if elf_package.prefix(image, 6) != b"\x7fELF\x02\x01" or elf_package.prefix(image, 20)[18:] != b"\x3e\0":
        raise AssertionError("Expected a little-endian x86-64 ELF64 guest image")
    if manifest["renderer"] != {name: item["sha256"] for name, item in files.items()}:
        raise AssertionError("A2E renderer manifest differs from the verified renderer tree")

    report["runtime"] = {}
    for name in RUNTIME:
        reference = fingerprint(linux / name)
        if fingerprint(hosted / name) != reference or manifest["runtime"].get(name) != reference["sha256"]:
            raise AssertionError(f"Runtime identity differs between Linux, A2E or the manifest for {name}")
        report["runtime"][name] = reference

    report["programs"] = {}
    for role in ROLES:
        meta = manifest["roles"][role]
        original = linux / "share/antimatter" / f"{role}.nil"
        raw = fingerprint(original)
        data = verified / "share/antimatter"
        if (data / f"{role}.nil").exists():
            raise AssertionError(f"Unexpected uncompressed {role}.nil in the verified guest")
        descriptor = data / f"{role}.anpg"
        if descriptor.stat().st_size != 256 or elf_package.prefix(descriptor, 8) != b"ANPG\x01\x00\x00\x01":
            raise AssertionError(f"Invalid {role} ANPG v1 descriptor")
        normal = bytearray(descriptor.read_bytes())
        if struct.unpack_from("<Q", normal, 48) != (2,):
            raise AssertionError(f"Unexpected ordinary {role} grant")
        struct.pack_into("<Q", normal, 48, 6)
        alternate = "desktop_anpg" if role == "desktop" else "listener_anpg"
        if normal.hex() != policy[alternate]:
            raise AssertionError(f"{role} probe changes more than its clock-read grant")
        packed = fingerprint(data / f"{role}.nil.lz4")
        if not packed["bytes"] or packed["bytes"] != meta["packed_bytes"] or packed["sha256"] != meta["packed_sha256"]:
            raise AssertionError(f"Packed {role} bytes differ from the A2E manifest")
        if raw["bytes"] != meta["size_bytes"] or raw["sha256"] != meta["sha256"]:
            raise AssertionError(f"Linux {role}.nil differs from the A2E manifest")
        magic, version, flags, sections = struct.unpack("<4sIII", elf_package.prefix(original, 16))
        if magic != b"NIL\0" or (version, flags, sections) != (meta["version"], meta["flags"], meta["section_count"]):
            raise AssertionError(f"Linux {role}.nil has a different wire format than the A2E manifest")
        check_targets(role, meta, policy["operations"][role])
        report["programs"][role] = {
            **raw, "format": f"NIL v{version}", "flags": flags, "sections": sections,
            "packed_bytes": packed["bytes"], "packed_sha256": packed["sha256"],
            "direct_interop_sites": meta["direct_interop_sites"], "service_families": meta["service_families"],
        }
    return report["programs"]


def check_deliveries(trace, originals, identity, launches, roles):
    if not trace.is_file():
        raise AssertionError(f"No A2E delivery trace for {trace.stem}")
    deliveries = []
    admissions = 0
    address = None
    pending = set()
    with trace.open(encoding="utf-8") as stream:
        for number, line in enumerate(stream, start=1):
            event = json.loads(line)
            if not isinstance(event, dict):
                raise AssertionError(f"{trace.name}:{number} is not a JSON object")
            if event.get("event") == "reliquary.admitted":
                if pending or admissions >= launches:
                    raise AssertionError(f"{trace.name}:{number} unexpected or repeated Reliquary admission")
                if (event.get("execution") != EXECUTION or event.get("sha256") != identity["sha256"]
                        or event.get("key_sha256") != identity["key_sha256"]):
                    raise AssertionError(f"{trace.name}:{number} admitted a different archive, key or execution mode")
                admissions += 1
                pending = set(roles)
                continue
            if event.get("event") == "nil.executed":
                if ("desktop" not in roles or not admissions or pending or address is not None
                        or event.get("function") != a2e_native.ADDRESS or event.get("role") != "desktop"
                        or event.get("sha256") != originals["desktop"]["sha256"]
                        or event.get("execution") != a2e_native.EXECUTION
                        or event.get("calls", 0) < 1 or event.get("steps", 0) < 1):
                    raise AssertionError("Unexpected native desktop call or execution order")
                address = event
                continue
            if event.get("event") != "anpg.delivered":
                raise AssertionError("Unknown event in A2E launch trace")
            role = event.get("role")
            where = f"{trace.name}:{number} ({role})"
            if role not in pending:
                raise AssertionError(f"{where} has no matching Reliquary admission or duplicates a delivery")
            pending.remove(role)
            expected = originals[role]
            if event.get("execution") != EXECUTION:
                raise AssertionError(f"{where} did not declare Linux-hosted NIL execution")
            if type(event.get("packed_bytes")) is not int or event["packed_bytes"] != expected["packed_bytes"]:
                raise AssertionError(f"{where} packed byte count differs from the LZ4 block")
            reads = (expected["packed_bytes"] + 4095) // 4096
            if type(event.get("reads")) is not int or event["reads"] != reads:
                raise AssertionError(f"{where} expected {reads} ANPG reads, got {event.get('reads')}")
            if type(event.get("bytes")) is not int or event["bytes"] != expected["bytes"]:
                raise AssertionError(f"{where} byte count differs from Linux {role}.nil")
            if event.get("sha256") != expected["sha256"]:
                raise AssertionError(f"{where} SHA-256 differs from Linux {role}.nil")
            deliveries.append({key: event[key] for key in ("role", "reads", "packed_bytes", "bytes", "sha256", "execution")})
    if admissions != launches or pending:
        raise AssertionError(f"{trace.name} expected {launches} complete admissions, each delivering {roles}")
    if "desktop" in roles and address is None:
        raise AssertionError("The desktop did not execute its address check in ANPG")
    return admissions, deliveries, address


def exercise(root, bundle, renderer, result, gui, originals=None, identity=None):
    cwd = root / "unrelated directory"
    cwd.mkdir()
    workspace = root / "test workspace"
    env = elf_package.private_env(root / "server")
    trace = root / "serve.jsonl"
    if originals is not None:
        env["A2E_TRACE"] = str(trace)
    # This checks the HTTP assets, exact edited UTF-8 bytes, revision and mode,
    # then restarts, reopens the saved workspace and restores its CRLF contents.
    elf_package.check_server(bundle, renderer, cwd, env, workspace, startup_timeout=90)
    result["workspace"] = fingerprint(workspace / "note.txt")
    if originals is not None:
        result["serve_admissions"], result["serve_deliveries"], _ = check_deliveries(
            trace, originals, identity, 2, ("server",))
    if gui:
        env = elf_package.private_env(root / "desktop")
        trace = root / "smoke.jsonl"
        if originals is not None:
            env["A2E_TRACE"] = str(trace)
        elf_package.check_gui(bundle, cwd, env)
        if originals is not None:
            result["smoke_admissions"], result["smoke_deliveries"], result["address_check"] = check_deliveries(
                trace, originals, identity, 1, ROLES)
    result["gui"] = "passed" if gui else "skipped"


def compare(options, report):
    with tempfile.TemporaryDirectory(prefix="antimatter-compare-") as temp:
        root = Path(temp).resolve()
        linux = root / "linux" / "relocated Linux"
        hosted = root / "a2e" / "relocated A2E"
        shutil.copytree(options.linux_dir, linux, symlinks=True)
        renderer = elf_package.check_members(linux)
        files = renderer_files(renderer)

        shutil.copytree(options.a2e_dir, hosted, symlinks=True)
        verified = unpack_reliquary(root, hosted, report)
        verified_renderer = verified / "share/antimatter/renderer"
        candidate = renderer_files(verified_renderer)
        if files != candidate:
            changed = [key for key in sorted(files.keys() | candidate.keys()) if files.get(key) != candidate.get(key)]
            raise AssertionError(f"Renderer differs in {len(changed)} files, starting with {changed[0]}")
        report["identical_renderer_files"] = len(files)
        originals = check_manifest(linux, hosted, verified, files, report)
        report["linux"] = {}
        exercise(linux.parent, linux, renderer, report["linux"], options.gui)
        report["a2e"] = {}
        exercise(hosted.parent, hosted, verified_renderer, report["a2e"], options.gui,
                 originals, report["reliquary"])
        report["native_functions"] = {"execution": a2e_native.EXECUTION}
        a2e_native.check(linux, hosted, report["native_functions"])
        if report["native_functions"]["reliquary_sha256"] != report["reliquary"]["sha256"]:
            raise AssertionError("Native functions were executed from a different Reliquary")
        probes = report["linux_probes"] = {"server": {}, "desktop": {}}
        schema = report["linux_probe_policy"]["schema"]
        listing = {STARTUP_SCHEMA: (), CATALOG_SCHEMA: a2e_state.CATALOG}.get(schema, a2e_state.LISTING)
        a2e_state.check(linux, hosted, root, probes["server"], listing=listing, schema=schema)
        a2e_desktop.check(linux, hosted, root, probes["desktop"], options.gui)
        for scenario in ("startup", *listing):
            row = probes["server"]["scenarios"][scenario]
            if not (row["matches_linux_listener"] and row["linux_model_downloads_private"]):
                raise AssertionError(f"Missing Linux startup evidence for {scenario}")
            if scenario != "startup" and not (row["matches_linux_catalog"] and row["linux_catalog"]["enumerated"]
                                               and row["linux_settings"]):
                raise AssertionError(f"Missing Linux catalog and settings evidence for {scenario}")
            if scenario in a2e_state.SETTINGS and not (
                    row["matches_linux_settings"] and row["settings"] == row["linux_settings"]):
                raise AssertionError(f"Settings mismatch for {scenario}")
            if scenario in a2e_state.WITH_RELAY and not (
                    row["matches_linux_relay"] and row["linux_relay"]["random_bytes"] == [24, 16, 8]):
                raise AssertionError(f"Relay startup mismatch for {scenario}")
            if scenario in ("relay", "relay-reopen") and row["blocked"]["interop"] != "keyring.lookup_begin":
                raise AssertionError(f"Unexpected keyring boundary for {scenario}")
            if scenario in a2e_state.WITH_ENGINE and not (
                    row["matches_linux_engine"] and row["linux_engine"]["manifest_no_follow"]
                    and row["linux_engine"]["keyring"] == row["keyring"] == "off"
                    and row["linux_engine"]["search_path"] == row["search_path"] == "/usr/bin:/bin"
                    and row["blocked"]["interop"] == ("net.wait" if scenario in a2e_state.WITH_MOVIE else "convert.try_to_f64")):
                raise AssertionError(f"Engine startup mismatch for {scenario}")
            if scenario in a2e_state.WITH_MOVIE and not (
                    row["matches_linux_movie"] and row["matches_linux_profile"]
                    and row["linux_profile"]["second_poll"]
                    and row["linux_profile"]["ready"] == int(scenario in a2e_state.HEALTH)
                    and row["linux_profile"]["listener_poll_ms"] == 100):
                raise AssertionError(f"Movie preferences or listener poll mismatch for {scenario}")
            if scenario in a2e_state.HEALTH and not (
                    row["matches_linux_health"] and row["linux_health"]["status"] == 200
                    and row["linux_health"]["client_eof"] and row["linux_health"]["listener_only_after_close"]):
                raise AssertionError(f"HTTP exchange or connection cleanup mismatch for {scenario}")
        if options.gui:
            paired = probes["desktop"]["scenarios"]["paired"]
            if (not paired["matches_linux"] or paired["paired_server"]["sha256"] != originals["server"]["sha256"]
                    or paired["paired_server"]["interpreter_sha256"] != report["runtime"]["bin/nilinterpreter"]["sha256"]):
                raise AssertionError("Paired desktop did not use the admitted Linux server or interpreter")
            smoke = probes["desktop"]["scenarios"]["smoke"]
            setup = smoke["setup"]
            if (setup["sha256"] != originals["server"]["sha256"]
                    or setup["reads"] != (originals["server"]["packed_bytes"] + 4095) // 4096
                    or setup["function"] != report["linux_probe_policy"]["smoke"]["setup_function"]):
                raise AssertionError("Desktop setup did not use the signed server edition")
        for role, probe in probes.items():
            if (probe["reliquary_sha256"] != report["reliquary"]["sha256"]
                    or probe["sha256"] != originals[role]["sha256"]):
                raise AssertionError(f"{role} Linux probe used a different image or edition")
        check_hosted_layout(hosted)
        if report["linux"]["workspace"] != report["a2e"]["workspace"]:
            raise AssertionError("Restored workspace bytes differ between Linux and A2E")


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("linux_dir", type=Path, metavar="LINUX_DIR")
    parser.add_argument("a2e_dir", type=Path, metavar="A2E_DIR")
    parser.add_argument("--gui", action="store_true", help="run both native WebView smokes under Xvfb")
    parser.add_argument("--report", type=Path, help="write a JSON comparison report")
    options = parser.parse_args()
    if not __debug__:
        parser.error("Python assertions must be enabled for the package checks")
    report = {"status": "failed", "gui_requested": options.gui}
    try:
        compare(options, report)
        report["status"] = "passed"
    except (Exception, SystemExit) as error:
        frame = traceback.extract_tb(error.__traceback__)[-1]
        detail = str(error) or frame.line
        report["error"] = f"{Path(frame.filename).name}:{frame.lineno} {type(error).__name__}: {detail}"
    if options.report:
        options.report.parent.mkdir(parents=True, exist_ok=True)
        options.report.write_text(json.dumps(report, indent=2) + "\n", encoding="utf-8")
    if report["status"] == "failed":
        print(f"Comparison failed at {report['error']}", file=sys.stderr)
        return 1
    count = report["identical_renderer_files"]
    print(f"Linux and A2E matched on {count} renderer files and the save, restart and reopen workflow.")
    print(f"{len(report['native_functions']['checks'])} native NIL calls matched the Linux renderer and workspace.")
    print(f"{len(report['native_functions']['entry_checks'])} guest main exits matched Linux stdout, stderr and status.")
    for role, probe in report["native_functions"]["entry_probes"].items():
        if probe["status"] == "blocked":
            print(f"Native {role} main stopped at {probe['interop']} after {probe['steps']} instructions.")
    for role, probes in report["linux_probes"].items():
        for name, result in probes["scenarios"].items():
            outcome = (f"matched Linux exit {result['value']}" if result.get("matches_linux")
                       else f"stopped at {result['blocked']['interop']}")
            print(f"Linux probe {role} {name} completed {len(result['services'])} requests and {outcome}.")
    print("A2E admitted the signed Reliquary on each launch. Full desktop sessions still use the Linux NIL VM.")
    print("Verified ANPG delivery against Linux NIL bytes for both server launches"
          + (" and the desktop WebView smoke." if options.gui else ". Desktop smoke skipped."))
    return 0


if __name__ == "__main__":
    sys.exit(main())
