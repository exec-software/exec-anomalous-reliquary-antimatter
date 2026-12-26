"""Exercise durable Remote metadata receipts before and after the selector commit."""

import argparse
from concurrent.futures import ThreadPoolExecutor
from contextlib import contextmanager, suppress
from hashlib import sha256
from pathlib import Path
import http.client
import json
import os
import secrets
import signal
import stat
import subprocess
import sys
import tempfile

from desktop_window_actions import until
from elf_package import HOST, bridge, launch, private_env, request, unused_port
from image_preview import choose
from keyring import keyring_daemon
from local_chat import MODEL, add_source
from movie_media import private_dir, put_private
from movie_workbench import OWNER
from remote_effect_fixtures import effect_record
from remote_readonly import pair
from remote_tls_host import network, wait_running
from remote_turn_cancel import held_provider, seed_receipts
from workspace_bridge import create_threads


# The test stops the unmodified packaged interpreter at the real selector rename
# or after the subsequent directory fsync. The Phase marker never enters app data.
STOP_AT_SELECTOR = r'''
#define _GNU_SOURCE
#include <dlfcn.h>
#include <fcntl.h>
#include <stdlib.h>
#include <string.h>
#include <sys/stat.h>
#include <unistd.h>

static _Thread_local int wait_for_directory;

static void stopped(void) {
    const char *marker = getenv("AM_RECEIPT_TEST_REACHED");
    int fd = open(marker, O_CREAT | O_WRONLY | O_EXCL | O_CLOEXEC, 0600);
    if (fd < 0) _exit(92);
    close(fd);
    for (;;) pause();
}

int renameat(int fromfd, const char *from, int tofd, const char *to) {
    int (*real)(int, const char *, int, const char *) = dlsym(RTLD_NEXT, "renameat");
    const char *phase = getenv("AM_RECEIPT_TEST_PHASE");
    const char *armed = getenv("AM_RECEIPT_TEST_ARMED");
    int probe = phase && armed && strcmp(to, "conversations.json") == 0 && access(armed, F_OK) == 0;
    if (probe && strcmp(phase, "before") == 0) stopped();
    int result = real(fromfd, from, tofd, to);
    if (probe && result == 0 && strcmp(phase, "after") == 0) wait_for_directory = 1;
    return result;
}

int fsync(int fd) {
    int (*real)(int) = dlsym(RTLD_NEXT, "fsync");
    int result = real(fd);
    if (wait_for_directory && result == 0) {
        struct stat info;
        if (fstat(fd, &info) == 0 && S_ISDIR(info.st_mode)) stopped();
    }
    return result;
}
'''


@contextmanager
def running(bundle, room, environment):
    port, ready = unused_port(), secrets.token_hex(16)
    program = bundle / "share/antimatter"
    env = environment | {"ANTIMATTER_PORT": str(port), "ANTIMATTER_READY_TOKEN": ready,
                         "ANTIMATTER_RENDERER_DIR": str(program / "renderer")}
    command = [bundle / "bin/nilinterpreter", "--no-ai", "--memory-mode=safe", program / "server.nil"]
    with launch(command, room, env) as (process, _):
        def healthy():
            assert process.poll() is None, "Private server exited before readiness"
            with suppress(OSError, http.client.HTTPException):
                return request(port, "GET", "/healthz", timeout=.3) == (200, ready.encode())

        until(healthy, "private Remote command host readiness", timeout=20)
        try:
            yield port, process
        finally:
            if process.poll() is None:
                process.terminate()
                process.wait(timeout=5)


def host(main, tls, expected_pin=None):
    bridge(main, "remote:configure", OWNER, {"address": HOST, "port": tls, "enabled": True})
    pin = wait_running(lambda: bridge(main, "remote:state", OWNER))["certificatePin"]
    assert expected_pin is None or pin == expected_pin
    return pin


def verify(package, legacy, room, phase, probe):
    profile = private_dir(room / "profile")
    exchange = private_dir(room / "exchange")
    workspace = private_dir(room / "Fixture project")
    put_private(exchange / "window-authority", OWNER.encode())
    put_private(exchange / "remote-pairing-window", b"f" * 48)
    environment = os.environ | {"ANTIMATTER_STATE_DIR": str(profile), "ANTIMATTER_FOLDER_EXCHANGE": str(exchange),
                                "ANTIMATTER_KEYRING": "on"}
    snapshot_path = profile / "conversations.json"

    def load():
        return json.loads(snapshot_path.read_bytes())

    def stored_title(snapshot):
        return next(row["title"] for row in snapshot["threads"] if row["id"] == "primary")

    def api(method, path, *, token=None, payload=None, status=200):
        return network(tls, method, path, pin=pin, fields={"Authorization": "Bearer " + (token or owner)}, body=payload, status=status)

    def submit(command, *, token=None, status=202):
        return api("POST", "/v1/commands", token=token, payload=command, status=status)

    def bootstrap():
        return api("GET", "/v1/bootstrap?threadId=primary")

    def rename(command_id, title, revision):
        return scope | {"commandId": command_id, "kind": "thread.rename", "expectedThreadRevision": revision,
                        "payload": {"threadId": "primary", "title": title}}

    def fill_hot(target, namespace):
        document = load()
        history = document["remoteThreadReceipts"]
        rows = history["hot"]
        for index in range(target - len(rows)):
            command_id = f"{namespace}-{index}"
            fixture = synthetic[index]
            outcome = fixture["outcome"] | {"receipt": fixture["outcome"]["receipt"] | {"commandId": command_id}}
            rows.append(fixture | {"commandId": command_id, "outcome": outcome})
        temporary = snapshot_path.with_suffix(".staged-json")
        put_private(temporary, json.dumps(document).encode())
        temporary.replace(snapshot_path)

    with running(package, room, environment) as (main, _):
        create_threads(main, "primary")
        choose(main, exchange, "primary", workspace)
        tls = unused_port()
        pin = host(main, tls)
        owner = pair(main, tls, pin, exchange, ["chat"])
        other = pair(main, tls, pin, exchange, ["chat"])
        boot = bootstrap()
        scope = {"protocolVersion": 1, "workspaceId": boot["workspace"]["id"], "projectId": boot["projects"][0]["id"]}
        original = rename("old-exact-rename", "Already committed", boot["selectedThread"]["revision"])
        original_reply = submit(original)
        create = scope | {"commandId": "create-retained", "kind": "thread.create",
                          "payload": {"clientThreadId": "preserved-client", "title": "Preserved client binding"}}
        create_reply = submit(create)
        fresh = rename("switch-archive", "Published with selector", bootstrap()["selectedThread"]["revision"])
        history = load()["remoteThreadReceipts"]
        original_effect = effect_record(profile, history, owner, original["commandId"])
        creation_effect = effect_record(profile, history, owner, create["commandId"])
        retained = history["hot"]
        synthetic = seed_receipts(profile)[:382]
        document = load()
        before_selector = history | {"hot": retained + synthetic}
        document["remoteThreadReceipts"] = before_selector
        put_private(snapshot_path, json.dumps(document).encode())

    armed, reached = room / "armed", room / "reached"
    fault_env = environment | {"LD_PRELOAD": str(probe), "AM_RECEIPT_TEST_PHASE": phase, "AM_RECEIPT_TEST_ARMED": str(armed),
                               "AM_RECEIPT_TEST_REACHED": str(reached)}
    cold = profile / "remote-command-archive" / "receipts-a.json"
    with running(package, room, fault_env) as (main, process):
        tls = unused_port()
        host(main, tls, pin)
        put_private(armed, b"")
        with ThreadPoolExecutor(max_workers=1) as caller:
            interrupted = caller.submit(submit, fresh)
            until(reached.is_file, f"selector boundary {phase}", timeout=20)
            staged = cold.read_bytes()
            assert stat.S_IMODE(cold.stat().st_mode) == 0o600
            assert json.loads(staged)[0] == retained[0]
            physical = load()
            if phase == "before":
                assert physical["remoteThreadReceipts"] == before_selector
                assert stored_title(physical) == "Already committed"
            else:
                assert physical["remoteThreadReceipts"]["digest"] == sha256(staged).hexdigest()
                assert stored_title(physical) == "Published with selector"
            process.kill()
            assert process.wait(timeout=5) == -signal.SIGKILL
            try:
                interrupted.result(timeout=5)
            except (OSError, http.client.HTTPException):
                pass
            else:
                raise AssertionError("Command replied after the process was stopped at publication")

    with running(package, room, environment) as (main, _):
        tls = unused_port()
        host(main, tls, pin)
        first = submit(fresh)
        assert first["replayed"] == (phase == "after")
        assert stored_title(load()) == "Published with selector"
        physical = load()["remoteThreadReceipts"]
        assert physical["slot"] == "a" and len(physical["hot"]) == 257
        assert effect_record(profile, physical, owner, create["commandId"]) == creation_effect
        assert effect_record(profile, physical, owner, original["commandId"]) == original_effect
        assert physical["effectIndex"]["count"] == before_selector["effectIndex"]["count"] + 1
        preserved = {(row["deviceId"], row["commandId"]): row for row in json.loads(cold.read_bytes()) + physical["hot"]}
        assert len(preserved) == len(retained + synthetic) + 1
        assert all(preserved[(row["deviceId"], row["commandId"])] == row for row in retained + synthetic)
        assert any(row["commandId"] == "create-retained" for row in physical["hot"])
        assert all(row["commandId"] != original["commandId"] for row in physical["hot"])
        assert submit(original) == original_reply | {"replayed": True}
        route = "/v1/commands/" + original["commandId"]
        assert api("GET", route) == original_reply["outcome"]
        assert api("GET", route, token=other, status=404)["error"]["code"] == "NOT_FOUND"
        assert submit(original | {"payload": {"threadId": "primary", "title": "Different intent"}},
                      status=409)["error"]["code"] == "IDEMPOTENCY_CONFLICT"
        assert submit(create) == create_reply | {"replayed": True}
        assert submit(create | {"commandId": "duplicate-client"}, status=409)["error"]["code"] == "CLIENT_THREAD_CONFLICT"

        staged = cold.read_bytes()
        cold.rename(cold.with_suffix(".hidden"))
        assert submit(fresh) == first | {"replayed": True}
        assert api("GET", route, status=503)["error"]["code"] == "HOST_BUSY"
        current = bootstrap()
        rejected = rename("archive-unavailable", "Must not apply", current["selectedThread"]["revision"])
        assert submit(rejected, status=503)["error"]["code"] == "HOST_BUSY"
        bridge(main, "conversations:save", {"version": 1, "activeThreadId": "primary"})
        desktop = bridge(main, "conversations:load")
        assert stored_title(desktop) == "Published with selector" and "remoteThreadReceipts" not in desktop
        assert load()["remoteThreadReceipts"] == physical
        cold.with_suffix(".hidden").rename(cold)
        put_private(cold, staged + b" ")
        assert api("GET", route, status=503)["error"]["code"] == "HOST_BUSY"
        put_private(cold, staged)
        assert api("GET", route) == original_reply["outcome"]

    if legacy:
        with running(legacy, room, environment) as (main, _):
            tls = unused_port()
            host(main, tls, pin)
            assert api("GET", "/v1/bootstrap", status=500)["error"]["code"] == "INTERNAL"
            assert submit(original, status=500)["error"]["code"] == "INTERNAL"
            assert "remoteThreadReceipts" not in bridge(main, "conversations:load")
            assert stored_title(load()) == "Published with selector"

    # Model an old on-disk record at a later date without changing the host clock.
    updated = json.loads(staged)
    updated[0]["outcome"]["updatedAt"] -= 7 * 24 * 60 * 60 * 1000 + 1000
    replacement = json.dumps(updated, separators=(",", ":")).encode()
    put_private(cold, replacement)
    document = load()
    document["remoteThreadReceipts"]["digest"] = sha256(replacement).hexdigest()
    put_private(snapshot_path, json.dumps(document).encode())
    with held_provider() as (provider_url, started, disconnected, requests), running(package, room, environment) as (main, _):
        tls = unused_port()
        host(main, tls, pin)
        assert api("GET", route, status=404)["error"]["code"] == "NOT_FOUND"
        revision = bootstrap()["selectedThread"]["revision"]
        assert submit(rename(original["commandId"], "Outside retention", revision), status=409)["error"]["code"] == "IDEMPOTENCY_CONFLICT"
        assert not submit(rename("outside-retention-new-id", "Outside retention", revision))["replayed"]
        if phase != "after":
            return
        fill_hot(384, "rollover")
        revision = bootstrap()["selectedThread"]["revision"]
        assert not submit(rename("second-slot", "Second slot selected", revision))["replayed"]
        history = load()["remoteThreadReceipts"]
        other_slot = cold.with_name("receipts-b.json").read_bytes()
        assert history["slot"] == "b" and history["digest"] == sha256(other_slot).hexdigest()
        assert cold.read_bytes() == replacement
        assert all(row["commandId"] != original["commandId"] for row in json.loads(other_slot))
        assert api("GET", "/v1/commands/switch-archive") == first["outcome"]

        source = add_source(main, provider_url, MODEL)
        revision = bootstrap()["selectedThread"]["revision"]
        start = scope | {"commandId": "active-archive-start", "kind": "turn.start", "expectedThreadRevision": revision,
                         "payload": {"threadId": "primary", "requestId": "active-archive-run", "userMessageId": "active-archive-user",
                                     "responseMessageId": "active-archive-reply", "model": {"providerId": source["id"], "modelId": MODEL},
                                     "content": "Private held archived-profile reply", "attachmentIds": [], "accessMode": "read"}}
        fill_hot(383, "stop-reserve")
        assert submit(start)["outcome"]["state"] == "applied" and started.wait(5)
        stop = scope | {"commandId": "active-archive-stop", "kind": "turn.cancel", "payload": {"requestId": "active-archive-run"}}
        assert submit(stop, token=other, status=403)["error"]["code"] == "TURN_OWNERSHIP"
        applied = submit(stop)
        assert applied["outcome"]["state"] == "applied" and disconnected.wait(5) and len(requests) == 1
        hot = load()["remoteThreadReceipts"]["hot"]
        assert hot[-1]["liveStopOverflow"] is True and hot[-2]["turnStart"]["responseMessageId"] == "active-archive-reply"
        assert submit(stop) == applied | {"replayed": True}


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--package", type=Path, required=True)
    parser.add_argument("--legacy", type=Path, help="Optional exact pre-archive Next package")
    parser.add_argument("--isolated", type=Path)
    args = parser.parse_args()
    bundle = args.package.resolve(strict=True)
    legacy = args.legacy.resolve(strict=True) if args.legacy else None
    if args.isolated:
        scratch = args.isolated
        source, probe = scratch / "selector.c", scratch / "selector.so"
        source.write_text(STOP_AT_SELECTOR)
        subprocess.run(["cc", "-shared", "-fPIC", "-o", probe, source, "-ldl"], check=True, timeout=20)
        with keyring_daemon():
            for point in ("before", "after"):
                verify(bundle, legacy, private_dir(scratch / point), point, probe)
                print(f"Cold Remote receipts survived SIGKILL {point} atomic selector publication.")
    else:
        with tempfile.TemporaryDirectory(prefix="antimatter-cold-receipts-") as temporary:
            room = Path(temporary)
            subprocess.run(["dbus-run-session", "--", sys.executable, Path(__file__).resolve(), "--package", bundle,
                            "--isolated", room, *(["--legacy", legacy] if legacy else [])],
                           env=private_env(room / "env"), check=True, timeout=200)
