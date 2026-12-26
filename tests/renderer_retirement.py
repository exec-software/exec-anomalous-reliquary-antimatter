#!/usr/bin/env python3
"""Exercise trusted renderer retirement through private Chat and Remote routes."""

from argparse import ArgumentParser
import os
from pathlib import Path
import shutil
import subprocess
import sys
from tempfile import TemporaryDirectory
from threading import Event

from agent_tasks import application
from chat_partial_recovery import PREFIX, prepare, provider, stored_thread
from elf_package import HOST, bridge, private_env, unused_port
from keyring import keyring_daemon
from local_chat import MODEL, add_source, start_payload, wait_for_update
from movie_media import private_dir, put_private
from movie_workbench import OWNER
from remote_readonly import local_pairing_offer, pair
from remote_tls_host import authenticate_events, pairing_request, wait_running
from workspace_bridge import create_threads

ROOT = Path(__file__).resolve().parents[1]
FIRST_LEASE = "f" * 48
SECOND_LEASE = "e" * 48
THIRD_LEASE = "d" * 48


def compile_program(args, entry, artifact):
    subprocess.run([args.sdk / "bin/nilcompiler", "--quiet", "--no-bundle", "--emit-binary-nil",
                    "-I", args.stdlib, "-I", args.web / "src", "-I", ROOT / "backend",
                    "-o", artifact, entry], timeout=90, check=True)


def scenario(args, room):
    bundle = room / "packaged fixture"
    shutil.copytree(args.package, bundle, symlinks=True)
    vm = bundle / "bin/nilinterpreter"
    shutil.copy2(args.sdk / "bin/nilinterpreter", vm)
    compile_program(args, ROOT / "backend/main.matrix", bundle / "share/antimatter/server.nil")
    writer = room / "retire.nil"
    compile_program(args, ROOT / "tests/fixtures/renderer_retirement.matrix", writer)
    work = room / "server"
    exchange = work / "exchange"
    profile = private_dir(room / "profile")
    tls = unused_port()

    def retire(owner, *, rotate=False, mode=""):
        env = {"FIXTURE_EXCHANGE": str(exchange), "FIXTURE_OWNER": owner, "FIXTURE_ROTATE": "yes" if rotate else "no", "FIXTURE_MODE": mode}
        result = subprocess.run([vm, "--no-ai", "--memory-mode=safe", writer], env=env,
                                capture_output=True, text=True, timeout=10, check=True)
        assert not result.stderr
        return result.stdout.strip()

    with provider() as (url, plans, requests), keyring_daemon():
        prompts = {key: f"Fixture {key}" for key in ("old-native", "ordinary-browser", "rotated-native", "new-native", "twice-displaced")}
        for prompt in prompts.values():
            plans[prompt] = (Event(), "complete")
        bridge_env = {"ANTIMATTER_KEYRING": "on", "DBUS_SESSION_BUS_ADDRESS": os.environ["DBUS_SESSION_BUS_ADDRESS"]}
        try:
            with application(bundle, work, profile, extra_env=bridge_env) as (port, _):
                source = add_source(port, url, MODEL)
                create_threads(port, "primary", "browser")
                assert bridge(port, "chat:renderer-ready", OWNER, "old-page")
                put_private(exchange / "remote-pairing-window", FIRST_LEASE.encode())
                bridge(port, "remote:configure", OWNER, {"address": HOST, "port": tls, "enabled": True})
                pin = wait_running(lambda: bridge(port, "remote:state", OWNER))["certificatePin"]
                paired = pair(port, tls, pin, exchange, ["chat"])
                unclaimed = local_pairing_offer(port, exchange)

                def native(key, owner, page):
                    payload = prepare(port, source, prompts[key], key) | {"useTools": False}
                    receipt = bridge(port, "chat:stream", payload, owner, page)
                    first = wait_for_update(port, receipt, 0, lambda row: any(event["kind"] == "content" for event in row["events"]))
                    assert first["phase"] == "running"
                    return receipt, first["cursor"]

                browser = bridge(port, "chat:stream", start_payload(source, "ordinary-browser", prompts["ordinary-browser"]) |
                                 {"threadId": "browser", "useTools": False})
                old, old_cursor = native("old-native", OWNER, "old-page")
                assert retire("b" * 48) == "stale"
                assert bridge(port, "chat:drain", old["id"], old["receipt"], old_cursor)["phase"] == "running"
                assert retire(OWNER) == "retired"
                assert (exchange / "renderer-retired").read_text() == OWNER + "\n" + FIRST_LEASE
                bridge(port, "chat:renderer-ready", OWNER, "stale-page", status=403)
                update = wait_for_update(port, old, old_cursor, lambda row: row["phase"] != "running")
                assert update["phase"] == "cancelled", update
                old_messages = stored_thread(port)["messages"]
                assert old_messages[-1]["content"] == PREFIX
                assert pairing_request(tls, pin, unclaimed, status=401)["error"]["code"] == "PAIRING_OFFER_INVALID"
                assert authenticate_events(tls, pin, paired)["kind"] == "reset"
                assert bridge(port, "chat:drain", browser["id"], browser["receipt"], 0)["phase"] == "running"
                plans[prompts["ordinary-browser"]][0].set()
                assert wait_for_update(port, browser, 0, lambda row: row["phase"] != "running")["phase"] == "complete"

                next_owner = "c" * 48
                put_private(exchange / "window-authority", next_owner.encode())
                bridge(port, "remote:pairing-offer", next_owner, status=422)
                put_private(exchange / "remote-pairing-window", SECOND_LEASE.encode())
                assert bridge(port, "chat:renderer-ready", next_owner, "rotated-page")
                assert retire(OWNER) == "stale"
                rotated, rotated_cursor = native("rotated-native", next_owner, "rotated-page")
                second_offer = local_pairing_offer(port, exchange, next_owner)
                successor = retire(next_owner, rotate=True)
                assert len(successor) == 48 and successor != next_owner
                bridge(port, "chat:renderer-ready", next_owner, "stale-rotation", status=403)
                assert bridge(port, "chat:renderer-ready", successor, "new-page")
                assert wait_for_update(port, rotated, rotated_cursor, lambda row: row["phase"] != "running")["phase"] == "cancelled"
                assert pairing_request(tls, pin, second_offer, status=401)["error"]["code"] == "PAIRING_OFFER_INVALID"
                assert authenticate_events(tls, pin, paired)["kind"] == "reset"
                put_private(exchange / "remote-pairing-window", THIRD_LEASE.encode())
                assert pairing_request(tls, pin, local_pairing_offer(port, exchange, successor))["device"]["revokedAt"] is None
                fresh, fresh_cursor = native("new-native", successor, "new-page")
                assert retire(next_owner) == "stale"
                plans[prompts["new-native"]][0].set()
                assert wait_for_update(port, fresh, fresh_cursor, lambda row: row["phase"] != "running")["phase"] == "complete"
                displaced, displaced_cursor = native("twice-displaced", successor, "new-page")
                latest = retire(successor, rotate=True, mode="superseded")
                assert len(latest) == 48 and (exchange / "renderer-retired").read_text().splitlines()[0] != successor
                assert wait_for_update(port, displaced, displaced_cursor, lambda row: row["phase"] != "running")["phase"] == "cancelled"
                assert bridge(port, "chat:renderer-ready", latest, "latest-page")
                assert {prompt for prompt, _ in requests} == set(prompts.values())
        finally:
            for release, _ in plans.values():
                release.set()


if __name__ == "__main__":
    parser = ArgumentParser(description=__doc__)
    for argument in ("package", "sdk", "stdlib", "web"):
        parser.add_argument(f"--{argument}", required=True, type=lambda path: Path(path).resolve(strict=True))
    parser.add_argument("--isolated", type=Path)
    args = parser.parse_args()
    if args.isolated is None:
        with TemporaryDirectory(prefix="am-renderer-retirement-") as temporary:
            room = Path(temporary)
            subprocess.run(["dbus-run-session", "--", sys.executable, __file__, *sys.argv[1:], "--isolated", str(room)],
                           env=private_env(room / "bus"), check=True, timeout=150)
    else:
        assert Path(os.environ["XDG_DATA_HOME"]).is_relative_to(args.isolated)
        scenario(args, args.isolated)
        print("Verified renderer retirement cancels only its Chat and unclaimed TLS pairing, including authority rotation.")
