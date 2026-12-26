#!/usr/bin/env python3
"""Exercise exact named screenshot approval in a disposable Xvfb and Openbox session."""

import argparse
from contextlib import ExitStack, contextmanager
from pathlib import Path
import os
import signal
import subprocess
import sys
from tempfile import TemporaryDirectory

from PIL import Image

from chat_partial_recovery import prepare
from chat_preview_capture import observed_json, setup_workspace, window_exchange
from desktop_window_actions import until
from elf_package import bridge, launch, private_env, unused_port
from local_chat import MODEL, add_source
from memory_tools import Turn, call, names, provider, tool_results


TOOL = "screenshot"
TITLE = "NIL Fixture Editor [private patient label]"
QUERY = "  fiXTure eDItor  "
COLOR = (36, 86, 171)


def window_list():
    result = subprocess.run(["wmctrl", "-l"], text=True, capture_output=True, timeout=3)
    return result.stdout if result.returncode == 0 else ""


@contextmanager
def target(title, color, offset):
    with subprocess.Popen(["xmessage", "-title", title, "-geometry", f"180x112+{offset}+635",
                           "-bg", color, "-fg", "white", "Synthetic named capture"], stderr=subprocess.DEVNULL) as native:
        try:
            until(lambda: title in window_list(), "managed synthetic target")
            yield native
        finally:
            if native.poll() is None:
                native.terminate()


def fixture_renderer(app):
    remaining = [app.pid]
    while remaining:
        pid = remaining.pop()
        proc = Path(f"/proc/{pid}")
        try:
            if os.getpgid(pid) != app.pid:
                continue
            remaining.extend(map(int, (proc / f"task/{pid}/children").read_text().split()))
            if (proc / "exe").readlink().name == "WebKitWebProcess":
                return os.pidfd_open(pid)
        except (FileNotFoundError, ProcessLookupError):
            continue
    return None


def verify(package, room):
    workspace = room / "workspace"
    workspace.mkdir(mode=0o700)
    profile = room / "profile"
    runtime = private_env(room / "native") | {"ANTIMATTER_STATE_DIR": str(profile)}
    for key in ("DISPLAY", "XAUTHORITY", "LD_LIBRARY_PATH"):
        if key in os.environ:
            runtime[key] = os.environ[key]
    runtime |= {"GTK_A11Y": "none", "NO_AT_BRIDGE": "1", "GSETTINGS_BACKEND": "memory",
                "GSK_RENDERER": "cairo", "GDK_BACKEND": "x11"}
    setup_workspace(package, room, runtime, workspace)
    calls = {}
    actions = ("Approve exact window", "Decline exact window", "Ambiguous exact window",
               "Replace exact window", "Conflicting capture target", "Untrusted named request",
               "Standing external capture", "Ask with standing consent", "Read with standing consent",
               "Owned window capture", "Ask for owned window", "Spoofed ownership title")
    for title in actions:
        fields = {"path": title.split()[0].lower() + ".png", "window": QUERY}
        if title == "Conflicting capture target":
            fields["target"] = "screen"
        if title in ("Owned window capture", "Ask for owned window"):
            fields["window"] = "Antimatter"
        if title == "Spoofed ownership title":
            fields["window"] = "impostor fixture"
        calls[title] = [[call(title.split()[0].lower(), TOOL, **fields)]]

    with ExitStack() as stack:
        endpoint, sent = stack.enter_context(provider(calls))
        port = unused_port()
        app, _ = stack.enter_context(launch(["dbus-run-session", "--", package / "antimatter"], room,
                                             runtime | {"ANTIMATTER_PORT": str(port)}))
        exchange, owner = until(lambda: window_exchange(Path(runtime["TMPDIR"])), "native window exchange")
        until(lambda: bridge(port, "desktop:window-state", owner).get("windowActions"), "mapped Antimatter")
        until(lambda: observed_json(exchange / "named-screenshot-owner").get("generation"), "named capture host readiness")
        source = add_source(port, endpoint, MODEL)
        # The fixture submits the same authorized bridge calls as Chat. Pause
        # its WebKit renderer so it cannot replace the test page registration.
        renderer = until(lambda: fixture_renderer(app), "private package renderer")
        stack.callback(os.close, renderer)
        stack.callback(signal.pidfd_send_signal, renderer, signal.SIGCONT)
        signal.pidfd_send_signal(renderer, signal.SIGSTOP)
        page = "private-named-capture-renderer"
        assert bridge(port, "chat:renderer-ready", owner, page)
        conversations = bridge(port, "conversations:load")
        next(row for row in conversations["threads"] if row["id"] == "primary")["accessMode"] = "full"
        bridge(port, "conversations:save", conversations)

        preference = "screen-capture-permission"
        assert bridge(port, preference + ":get", owner) == {"withoutAsking": False}
        bridge(port, preference + ":set", "a" * 48, True, status=403)
        bridge(port, preference + ":set", owner, "true", status=400)

        def start(title, trusted=True, mode="full"):
            def authorized_bridge(current_port, channel, *args):
                if channel == "chat:stream":
                    receipt = "named-capture-" + title.lower().replace(" ", "-")
                    if trusted:
                        payload = prepare(current_port, source, title, receipt)
                        args = (payload | {"accessMode": mode}, owner, page)
                    else:
                        args = (args[0] | {"requestId": receipt},)
                elif trusted and channel == "tools:approve":
                    args = (*args, owner, page)
                return bridge(current_port, channel, *args)
            return Turn(port, source, title, mode=mode, owner=owner if trusted else None,
                        invoke_bridge=authorized_bridge, wait_seconds=16)

        def pending(turn, path, title=TITLE):
            card = turn.approval(TOOL)
            assert card["tier"] == "danger" and title in card["caution"], card
            assert title not in card["args"], card
            assert not (workspace / path).exists()
            assert bridge(port, "tools:approve", turn.token["id"], turn.token["receipt"],
                          card["approvalId"], True) is False
            return card["approvalId"]

        def result(turn, title, status):
            turn.finish()
            item = turn.activities()[-1]
            assert item["toolName"] == TOOL and item["status"] == status, item
            assert TITLE not in str(tool_results(sent[title][-1])), sent[title][-1]
            return item

        with target(TITLE, "#2456ab", 980) as original:
            approve = start(actions[0])
            approval = pending(approve, "approve.png")
            assert TOOL in names(sent[actions[0]][0])
            assert not observed_json(exchange / "window-screenshot-command").get("receipt")
            assert not approve.invoke("tools:approve", approval + "invalid", True)
            assert approve.invoke("tools:approve", approval, True)
            assert not approve.invoke("tools:approve", approval, True)
            item = result(approve, actions[0], "done")
            assert item["preview"]["target"] == "approve.png"
            with Image.open(workspace / "approve.png") as png:
                assert png.format == "PNG" and png.size == (180, 112), png.size
                assert COLOR in [color for _count, color in png.convert("RGB").getcolors(20160)]
            until(lambda: not list(exchange.glob("window-screenshot-*.png")), "capture staging cleaned")
            prior_capture = observed_json(exchange / "window-screenshot-command")["receipt"]

            declined = start(actions[1])
            assert declined.invoke("tools:approve", pending(declined, "decline.png"), False)
            assert not result(declined, actions[1], "denied").get("preview")
            assert not (workspace / "decline.png").exists()
            assert observed_json(exchange / "window-screenshot-command")["receipt"] == prior_capture
            until(lambda: not observed_json(exchange / "named-screenshot-reply").get("title"), "declined native selection released")

            with target("Other Fixture Editor [private sibling label]", "#e70020", 770):
                ambiguous = start(actions[2])
                failure = result(ambiguous, actions[2], "failed")
                assert "More than one visible window matches" in failure["result"], failure
                assert "private sibling label" not in str(failure)
                assert not any(x.get("awaitingApproval") for x in ambiguous.activities())
                assert not (workspace / "ambiguous.png").exists()

            stale = start(actions[3])
            stale_approval = pending(stale, "replace.png")
            original.terminate()
            original.wait(timeout=5)
            until(lambda: TITLE not in window_list(), "original native window closed")
            with target(TITLE, "#e70020", 980):
                assert stale.invoke("tools:approve", stale_approval, True)
                assert not result(stale, actions[3], "failed").get("preview")
                assert not (workspace / "replace.png").exists()

        conflicting = start(actions[4])
        result(conflicting, actions[4], "failed")
        assert not any(x.get("awaitingApproval") for x in conflicting.activities())
        untrusted = start(actions[5], trusted=False)
        result(untrusted, actions[5], "denied")
        assert TOOL not in names(sent[actions[5]][0])
        assert not (workspace / "untrusted.png").exists()
        assert bridge(port, preference + ":set", owner, True) == {"withoutAsking": True}
        assert bridge(port, preference + ":get", owner) == {"withoutAsking": True}
        preference_file = profile / "screen-capture-permission.json"
        assert preference_file.stat().st_mode & 0o777 == 0o600
        with target(TITLE, "#2456ab", 980):
            standing = start(actions[6])
            item = result(standing, actions[6], "done")
            assert item["preview"]["target"] == "standing.png"
            assert not any(x.get("awaitingApproval") for x in standing.activities())
            with Image.open(workspace / "standing.png") as png:
                assert png.size == (180, 112)
            requested = start(actions[7], mode="ask")
            assert requested.invoke("tools:approve", pending(requested, "ask.png"), False)
            result(requested, actions[7], "denied")
            assert not (workspace / "ask.png").exists()
            until(lambda: not observed_json(exchange / "named-screenshot-reply").get("title"), "standing request released")
            declined = start(actions[8], mode="read")
            result(declined, actions[8], "denied")
            assert TOOL not in names(sent[actions[8]][0])
            assert not (workspace / "read.png").exists()
        assert bridge(port, preference + ":set", owner, False) == {"withoutAsking": False}
        assert bridge(port, preference + ":get", owner) == {"withoutAsking": False}

        owned = start(actions[9])
        item = result(owned, actions[9], "done")
        assert item["preview"]["target"] == "owned.png"
        assert not any(x.get("awaitingApproval") for x in owned.activities())
        with Image.open(workspace / "owned.png") as png:
            assert png.size == (1200, 800), png.size
            assert png.convert("RGB").getbbox()
        owned_ask = start(actions[10], mode="ask")
        assert owned_ask.invoke("tools:approve", pending(owned_ask, "ask.png", "Antimatter"), False)
        result(owned_ask, actions[10], "denied")
        until(lambda: not observed_json(exchange / "named-screenshot-reply").get("title"), "owned request released")
        with target("Antimatter impostor fixture", "#e70020", 980):
            spoofed = start(actions[11])
            assert spoofed.invoke("tools:approve", pending(spoofed, "spoofed.png", "Antimatter impostor fixture"), False)
            result(spoofed, actions[11], "denied")
            assert not (workspace / "spoofed.png").exists()
        assert app.poll() is None


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    for name in ("package", "xvfb-run", "openbox"):
        parser.add_argument("--" + name, required=True, type=lambda item: Path(item).resolve(strict=True))
    parser.add_argument("--private-display", action="store_true", help=argparse.SUPPRESS)
    args = parser.parse_args()
    if not args.private_display:
        with TemporaryDirectory(prefix="nil-named-app-x11-") as room:
            authority = Path(room) / "Xauthority"
            environment = os.environ.copy()
            for key in ("DISPLAY", "WAYLAND_DISPLAY", "WAYLAND_SOCKET", "DBUS_SESSION_BUS_ADDRESS", "XAUTHORITY"):
                environment.pop(key, None)
            environment |= {"HOME": room, "XDG_RUNTIME_DIR": room, "NIL_NAMED_TEST_AUTHORITY": str(authority),
                            "PATH": f"{args.xvfb_run.parent}:/usr/bin:/bin"}
            subprocess.run([args.xvfb_run, "-a", "-f", authority, "-s", "-screen 0 1280x900x24 -nolisten tcp",
                            "dbus-run-session", "--", sys.executable, __file__, *sys.argv[1:], "--private-display"],
                           env=environment, check=True, timeout=110)
            return
    authority = os.environ.get("NIL_NAMED_TEST_AUTHORITY")
    if not authority or os.environ.get("XAUTHORITY") != authority or not Path(authority).is_file():
        parser.error("The private runner must start this test's Xvfb instance.")
    with TemporaryDirectory(prefix="nil-named-app-") as folder:
        room = Path(folder)
        with subprocess.Popen([args.openbox, "--sm-disable"], stderr=subprocess.DEVNULL) as manager:
            try:
                verify(args.package, room)
            finally:
                if manager.poll() is None:
                    manager.terminate()
    print("Named screenshot approval, exact capture, refusal and desktop authorization passed on private Xvfb.")


if __name__ == "__main__":
    main()
