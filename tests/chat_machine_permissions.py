"""Verify the standing Chat command preference with disposable shell fixtures."""

from argparse import ArgumentParser
from pathlib import Path
import stat
from tempfile import TemporaryDirectory

from chat_command_terminals import PAGE, current_tool
from chat_partial_recovery import prepare
from desktop_window_actions import reject
from elf_package import bridge, packaged_server, private_env
from image_preview import choose
from local_chat import MODEL, add_source, wait_for_update
from memory_tools import call, provider, tool_results
from movie_media import private_dir, put_private
from movie_workbench import OWNER
from workspace_bridge import create_threads


GET = "machine-wide-commands:get"
SET = "machine-wide-commands:set"
RUN = "run_command"
LAUNCH = "launch_program"
SUDO_FIXTURE = "sudo () { printf 'fixture machine command\\n'; }; sudo --fixture"
CAPTURE_FIXTURE = "sudo () { printf 'fixture capture command\\n'; }; sudo grim /tmp/never-created"


def verify(package, room):
    profile = private_dir(room / "profile")
    exchange = private_dir(room / "exchange")
    workspace = private_dir(room / "workspace")
    put_private(exchange / "window-authority", OWNER.encode())
    env = private_env(room / "env") | {
        "ANTIMATTER_STATE_DIR": str(profile), "ANTIMATTER_FOLDER_EXCHANGE": str(exchange),
        "ANTIMATTER_KEYRING": "off",
    }
    cases = {
        "Default approval": (RUN, SUDO_FIXTURE),
        "Standing run": (RUN, SUDO_FIXTURE),
        "Standing launch": (LAUNCH, SUDO_FIXTURE),
        "Ask still prompts": (LAUNCH, SUDO_FIXTURE),
        "Capture still prompts": (RUN, CAPTURE_FIXTURE),
        "Read remains read": (RUN, SUDO_FIXTURE),
        "Revoked approval": (RUN, SUDO_FIXTURE),
    }
    plans = {case: [[call("machine-command", tool, command=command)]] for case, (tool, command) in cases.items()}
    with provider(plans) as (url, seen), packaged_server(package, room, env, use_fixture_exchange=True) as port:
        create_threads(port, "fixture")
        choose(port, exchange, "fixture", workspace)
        assert bridge(port, "chat:renderer-ready", OWNER, PAGE)
        source = add_source(port, url, MODEL)

        def send(case, mode):
            stored = bridge(port, "conversations:load")
            stored["threads"][0]["accessMode"] = mode
            bridge(port, "conversations:save", stored)
            request = prepare(port, source, case, case.lower().replace(" ", "-"), "fixture")
            request["accessMode"] = mode
            return bridge(port, "chat:stream", request, OWNER, PAGE)

        def pending(case, receipt):
            tool = cases[case][0]
            result = wait_for_update(port, receipt, 0, lambda update: current_tool(update, "pending", tool))
            activity = current_tool(result, "pending", tool)
            assert not any(row["runId"] == receipt["id"] for row in bridge(port, "terminal:command-list", OWNER, PAGE))
            return activity["approvalId"]

        def finish(case, receipt):
            wait_for_update(port, receipt, 0, lambda update: update["phase"] == "complete")
            results = tool_results(seen[case][-1])
            return results[0]["content"] if results else ""

        assert bridge(port, GET, OWNER) == {"withoutAsking": False}
        reject(port, GET, 403, "1" * 48)
        reject(port, SET, 403, "1" * 48, True)
        reject(port, SET, 400, OWNER, "true")

        case = "Default approval"
        receipt = send(case, "full")
        approval = pending(case, receipt)
        assert bridge(port, SET, OWNER, True) == {"withoutAsking": True}
        assert pending(case, receipt) == approval
        assert not bridge(port, "tools:approve", receipt["id"], receipt["receipt"], approval, True, OWNER, "other-page")
        assert bridge(port, "tools:approve", receipt["id"], receipt["receipt"], approval, True, OWNER, PAGE)
        assert "fixture machine command" in finish(case, receipt)

        for case in ("Standing run", "Standing launch"):
            assert "fixture machine command" in finish(case, send(case, "full"))
        for case, mode in (("Ask still prompts", "ask"), ("Capture still prompts", "full")):
            receipt = send(case, mode)
            approval = pending(case, receipt)
            assert bridge(port, "tools:approve", receipt["id"], receipt["receipt"], approval, False, OWNER, PAGE)
            assert "fixture " not in finish(case, receipt)
        assert "fixture machine command" not in finish("Read remains read", send("Read remains read", "read"))
        assert bridge(port, SET, OWNER, False) == {"withoutAsking": False}
        case = "Revoked approval"
        receipt = send(case, "full")
        approval = pending(case, receipt)
        assert bridge(port, "tools:approve", receipt["id"], receipt["receipt"], approval, False, OWNER, PAGE)
        assert "fixture machine command" not in finish(case, receipt)
        assert bridge(port, SET, OWNER, True) == {"withoutAsking": True}

    settings = profile / "machine-wide-commands.json"
    assert stat.S_IMODE(settings.stat().st_mode) == 0o600
    with packaged_server(package, room, env, use_fixture_exchange=True) as port:
        assert bridge(port, GET, OWNER) == {"withoutAsking": True}
        put_private(profile / "developer.json", b'{"version":1,"machineWide":{"withoutAsking":true}}')
        settings.write_bytes(b"")
        assert bridge(port, GET, OWNER) == {"withoutAsking": False}
        settings.unlink()
        assert bridge(port, GET, OWNER) == {"withoutAsking": True}
        settings.symlink_to("missing")
        assert bridge(port, GET, OWNER) == {"withoutAsking": False}


if __name__ == "__main__":
    parser = ArgumentParser(description=__doc__)
    parser.add_argument("--package", required=True, type=lambda path: Path(path).resolve(strict=True))
    with TemporaryDirectory(prefix="antimatter-command-permissions-") as folder:
        verify(parser.parse_args().package, Path(folder))
    print("Machine-wide commands keep the native preference and independent approval boundaries.")
