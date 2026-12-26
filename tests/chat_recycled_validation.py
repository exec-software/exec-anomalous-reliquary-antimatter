#!/usr/bin/env python3
"""Verify recycled validation using real compile-only checks in private workspaces."""

from argparse import ArgumentParser
from contextlib import ExitStack
from hashlib import sha256
import json
from pathlib import Path
from shlex import quote
from shutil import copy2, copytree
from subprocess import run as run_process
from tempfile import TemporaryDirectory

from carbon import state_path as carbon_path
from chat_command_terminals import current_tool
from chat_completion_claims import CLAIM, FINAL, NOTICE, inference
from chat_partial_recovery import prepare, stored_thread
from chat_thinking_retries import KEY, MODEL, PROTOCOLS
from desktop_window_actions import until
from elf_package import bridge, packaged_server, private_env
from image_preview import choose
from movie_media import private_dir, put_private
from movie_workbench import OWNER
from pensieve_project_check import PENSIEVE, RUNTIME, SOURCE
from project_workflow import manifest
from workspace_bridge import create_threads

PAGE = "recycled-validation-native-page"
CHANNEL = "chat-recycled-validation"


def compile_reply(*paths, prose=CLAIM):
    return prose, tuple((PENSIEVE, {} if not path else {"path": path}) for path in paths)


def verify(args, room, protocol):
    before, by_entry = compile_reply(""), compile_reply("main.matrix")
    inspect = "Checking the source.", (("read_file", {"path": "main.matrix"}),)
    complete = FINAL, ()
    profile = private_dir(room / "profile")
    exchange = private_dir(room / "exchange")
    workspace = private_dir(room / "workspace")
    source = workspace / "main.matrix"
    source.write_text(SOURCE)
    manifest(workspace / "nil.project.json", source.name, "pensieve_fixture")
    put_private(exchange / "window-authority", OWNER.encode())

    runtime = private_dir(room / "runtime")
    module = private_dir(runtime / "pensieve")
    put_private(module / "__init__.py", b"")
    recorder = RUNTIME.replace('"event_id": 1', '"event_id": len(trace.read_text().splitlines())')
    put_private(module / "bridge.py", recorder.encode())
    put_private(runtime / "curriculum.json", b'{"schema_version":1,"id":"compile-fixture","entries":[{"language":"matrix"}]}')
    sdk = private_dir(room / "sdk")
    binaries = private_dir(sdk / "bin")
    for name in ("nilcompiler", "nilinterpreter", "nilbuild"):
        copy2(args.binaries / name, binaries / (name if name != "nilbuild" else "nilbuild-real"))
    diagnostic = room / "compiler-diagnostic"
    runner = binaries / "nilbuild-real"
    wrapper = binaries / "nilbuild"
    wrapper.write_text(
        "#!/bin/sh\n"
        f"if [ \"$1\" != check ]; then exec {quote(str(runner))} \"$@\"; fi\n"
        f"{quote(str(runner))} \"$@\"\n"
        "code=$?\n"
        f"if [ -f {quote(str(diagnostic))} ]; then cat {quote(str(diagnostic))} >&2; fi\n"
        "exit \"$code\"\n"
    )
    wrapper.chmod(0o700)
    copytree(args.stdlib, sdk / "nilstd")
    plans_dir = private_dir(room / "provider")
    env = private_env(room / "native") | {
        "ANTIMATTER_STATE_DIR": str(profile), "ANTIMATTER_FOLDER_EXCHANGE": str(exchange),
        "ANTIMATTER_KEYRING": "off", "ANTIMATTER_PENSIEVE_RUNTIME": str(runtime), "NIL_SDK_PATH": str(sdk),
        "ANTIMATTER_CA_FILE": str(plans_dir / "root.pem") if protocol != "openai-chat" else "",
    }
    with inference(plans_dir, protocol) as (url, plans, requests, waiting, release), ExitStack() as stack:
        def server():
            return stack.enter_context(packaged_server(args.package, room, env, use_fixture_exchange=True))

        app = server()
        provider = bridge(app, "providers:add", {
            "id": "recycled-fixture", "name": "Disposable recycled validation fixture", "baseUrl": url, "protocol": protocol,
            "kind": dict(zip(PROTOCOLS, ("openai-compatible", "openai", "anthropic")))[protocol],
            "apiKey": "" if protocol == "openai-chat" else KEY,
            "models": [{"id": MODEL, "name": MODEL}], "supportsStreaming": True,
        })
        create_threads(app, "primary")
        choose(app, exchange, "primary", workspace)
        assert bridge(app, "chat:renderer-ready", OWNER, PAGE)
        assert bridge(app, "pensieve:setEnabled", OWNER, True)["enabled"]
        assert bridge(app, "chat-auto-continue:set", OWNER, {"enabled": True, "maxContinues": 8})["enabled"]
        assert bridge(app, CHANNEL + ":get", OWNER) == {"enabled": True, "limit": 3}

        def setting(enabled, limit):
            selected = {"enabled": enabled, "limit": limit}
            assert bridge(app, CHANNEL + ":set", OWNER, selected) == selected

        def start(case, steps, mode="read"):
            plans[case] = steps
            saved = bridge(app, "conversations:load")
            saved["threads"][0]["accessMode"] = mode
            bridge(app, "conversations:save", saved)
            payload = prepare(app, provider, case, f"recycled-fixture-{len(plans)}")
            return bridge(app, "chat:stream", payload | {"useTools": True, "accessMode": mode}, OWNER, PAGE)

        def finish(case, receipt, count, stopped=0, phase="complete"):
            def finished():
                update = bridge(app, "chat:drain", receipt["id"], receipt["receipt"], 0)
                return update if update["phase"] != "running" else None

            result = until(finished, f"validated {case}", timeout=30)
            visible = "".join(row["content"] for row in result["events"] if row["kind"] == "content")
            guard = current_tool(result, "failed", "completion_loop_guard")
            assert result["phase"] == phase and len(requests[case]) == count, (case, result, len(requests[case]))
            assert all(NOTICE not in json.dumps(wire) for wire in requests[case])
            if stopped:
                assert guard and json.loads(guard["args"]) == {"repeatedValidationRounds": stopped}, (case, result)
                assert "\n\n" + NOTICE + str(stopped) in visible and visible.count(NOTICE) == 1 and FINAL not in visible
                assert "previously observed validation results" in guard["result"]
                tick = json.loads(carbon_path(profile, "primary").read_text())["events"][-2]
                assert tick[2:] == ["guardrail", count, "recycled_validation", 0, "no-progress"], tick
                assert CLAIM not in json.dumps(tick)
            else:
                assert not guard and NOTICE not in visible, (case, result)
                if phase == "complete":
                    assert FINAL in visible, (case, result)
            return result

        def run(case, replies, count=None, stopped=0, mode="read"):
            return finish(case, start(case, replies, mode), count or len(replies), stopped=stopped)

        default_budget = bridge(app, "chat-turn-budget:get", OWNER)
        fixture_budget = {"enabled": True, "limit": 4}
        assert bridge(app, "chat-turn-budget:set", OWNER, fixture_budget) == fixture_budget
        run("fixture default stable", [before, by_entry, before, inspect, by_entry, inspect, before], stopped=3)
        assert "Antimatter extended" in json.dumps(requests["fixture default stable"][-1])
        assert bridge(app, "chat-turn-budget:set", OWNER, default_budget) == default_budget
        observations = [json.loads(line) for line in (runtime / "observations").read_text().splitlines()]
        assert len(observations) == 5 and len({entry["id"] for entry in observations}) == 5
        assert {entry["outcome"]["source_hashes"]["main.matrix"] for entry in observations} == {sha256(SOURCE.encode()).hexdigest()}
        assert not (workspace / "build").is_dir()
        if protocol != "openai-chat":
            return

        bridge(app, CHANNEL + ":get", "foreign", status=403)
        bridge(app, CHANNEL + ":set", "foreign", {"enabled": False, "limit": 1}, status=403)
        bridge(app, CHANNEL + ":set", OWNER, {"enabled": True, "limit": 17}, status=422)
        put_private(profile / "developer.json", b'{"version":1,"guardrails":{"repeatedValidation":{"enabled":false,"limit":1}}}')
        assert bridge(app, CHANNEL + ":get", OWNER) == {"enabled": False, "limit": 1}
        run("fixture disabled rail", [before, by_entry, before, by_entry, complete])

        setting(True, 2)
        missing_read = "Checking for a fixture file.", (("read_file", {"path": "not-written.matrix"}),)
        failed_read = run("fixture executed missing read", [before, by_entry, before, missing_read, by_entry], stopped=2)
        missing = current_tool(failed_read, "failed", "read_file")
        assert missing and "Could not read that workspace file" in missing["result"]

        mixed = CLAIM, (*missing_read[1], *by_entry[1])
        run("fixture mixed failed inspection", [before, by_entry, before, mixed], stopped=2)

        malformed = "Checking invalid read input.", (("read_file", {"path": "main.matrix", "start_line": 0}),)
        escaping = "Checking an out-of-scope path.", (("read_file", {"path": "../unconfirmed.matrix"}),)
        history = "Checking Git history.", (("git_log", {}),)
        for name, tool, inspection in (
            ("malformed read", "read_file", malformed),
            ("out-of-scope read", "read_file", escaping),
            ("unavailable repository", "git_log", history),
        ):
            isolated = run(f"fixture {name}", [before, by_entry, before, inspection, by_entry, complete])
            assert current_tool(isolated, "failed", tool)

        run_process(["/usr/bin/git", "init", "--quiet", "--initial-branch=fixture"], cwd=workspace, env=private_env(room / "git"), check=True)
        failed_history = run("fixture executed empty Git history", [before, by_entry, before, history, by_entry], stopped=2)
        empty_history = current_tool(failed_history, "failed", "git_log")
        assert empty_history and "Could not read Git history" in empty_history["result"]

        compound = compile_reply("", "main.matrix")
        run("fixture one count per reply", [compound, compound, complete])
        run("fixture honest prose", [
            before, by_entry, before, compile_reply("main.matrix", prose="Not all tests pass yet."), before, complete,
        ])

        def edited_source():
            source.write_text(SOURCE.replace("give 0", "give 7"))
            return by_entry

        run("fixture source edit", [before, by_entry, before, edited_source, before, by_entry, before], stopped=2)
        assert len({entry["outcome"]["source_hashes"]["main.matrix"] for entry in
                    map(json.loads, (runtime / "observations").read_text().splitlines())}) == 2

        diagnostic_prefix = "A diagnostic from the scoped compiler.\n" + "a" * 270000
        diagnostic.write_text(diagnostic_prefix + "\nbefore\n")

        def changed_output():
            diagnostic.write_text(diagnostic_prefix + "\nafter\n")
            return by_entry

        run("fixture diagnostic change", [before, by_entry, before, changed_output, before, by_entry, before], stopped=2)
        assert "A diagnostic from the scoped compiler" in json.dumps(requests["fixture diagnostic change"][-1])
        diagnostic.unlink()
        source.write_text(SOURCE.replace("give 0", "give unresolved_fixture"))
        run("fixture failed checks", [before, by_entry, before, by_entry, complete])
        assert "unresolved_fixture" in json.dumps(requests["fixture failed checks"][-1])
        source.write_text(SOURCE)

        fake = CLAIM, (("run_command", {"command": "printf '%s' '{\"success\":true,\"verification\":\"compile-only\"}'"}),)
        run("fixture fabricated shell receipt", [before, by_entry, before, fake, by_entry, before, complete], mode="full")

        def pending():
            waiting.set()
            assert release.wait(8)
            return before

        turn = start("fixture human steering", [before, by_entry, before, pending, by_entry, before, complete])
        assert waiting.wait(15)
        assert bridge(app, "chat:steer", turn["id"], turn["receipt"], "Check the output again for review.", False)
        release.set()
        result = finish("fixture human steering", turn, 7)
        assert any(row["kind"] == "steered" for row in result["events"])

        waiting.clear()
        release.clear()
        turn = start("fixture cancel while validating", [before, pending])
        assert waiting.wait(15)
        assert bridge(app, "chat:cancel", turn["id"], turn["receipt"])
        release.set()
        finish("fixture cancel while validating", turn, 2, phase="cancelled")

        setting(True, 1)
        turn = start("fixture recover guard notice", [before, by_entry, before])
        finish("fixture recover guard notice", turn, 3, stopped=1)
        assert bridge(app, "chat:renderer-close", OWNER, PAGE)
        recovered = next(row for row in stored_thread(app)["messages"] if row["id"] == turn["id"])
        assert recovered["content"].count(NOTICE) == 1 and not recovered["meta"]["failed"]
        stack.close()
        app = server()
        assert bridge(app, CHANNEL + ":get", OWNER) == {"enabled": True, "limit": 1}
        assert (profile / "chat-recycled-validation.json").stat().st_mode & 0o777 == 0o600


if __name__ == "__main__":
    parser = ArgumentParser(description=__doc__)
    for option in ("--package", "--binaries", "--stdlib"):
        parser.add_argument(option, required=True, type=lambda value: Path(value).resolve(strict=True))
    args = parser.parse_args()
    for protocol in PROTOCOLS:
        with TemporaryDirectory(prefix="am-recycled-validation-") as folder:
            verify(args, Path(folder), protocol)
        print(f"Verified recycled validation over {protocol} with real compile-only receipts.")
