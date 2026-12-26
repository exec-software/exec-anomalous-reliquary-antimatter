#!/usr/bin/env python3
"""Install a verified synthetic feed update and exercise the restart handshake."""

from argparse import ArgumentParser
from hashlib import file_digest
import json
from pathlib import Path
import shutil
import subprocess
from tempfile import TemporaryDirectory

from agent_tasks import add_provider, create_agent, dispatch, provider, wait_for as wait_for_task
from desktop_window_actions import reject, until
from elf_package import bridge, packaged_server, private_env
from image_preview import choose
from movie_media import private_dir, put_private
from movie_workbench import OWNER
from update_feed import FOLDER, INSTALLER, NOTES, VERSION, manifest, write_feed
from workspace_bridge import create_threads


def verify(bundle, root):
    environment = private_env(root / "runtime")
    data = Path(environment["XDG_DATA_HOME"])
    bin_home = private_dir(root / "bin")
    exchange = private_dir(root / "window")
    session = private_dir(root / "session")
    profile = private_dir(root / "profile")
    put_private(exchange / "window-authority", OWNER.encode())
    put_private(profile / "untouched", b"retained profile")
    installation = data / "antimatter-next-install"
    current = installation / "current"
    environment["XDG_BIN_HOME"] = str(bin_home)
    subprocess.run([bundle / "install"], env=environment, cwd=root, check=True, timeout=35)
    previous = current.resolve(strict=True)

    feed = private_dir(root / "chosen releases")
    directory = feed / FOLDER / "artifacts"
    directory.mkdir(parents=True)
    (directory / "RELEASE_NOTES.md").write_bytes(NOTES)
    archive = directory / INSTALLER
    updated = root / "antimatter-next"
    shutil.copytree(bundle, updated)
    (updated / "share/antimatter/release-version").write_text(VERSION.removeprefix("v") + "\n")
    marker = b"<!-- synthetic feed renderer -->"
    renderer = updated / "share/antimatter/renderer/index.html"
    renderer.write_bytes(renderer.read_bytes() + marker)
    subprocess.run(["tar", "-czf", archive, "-C", root, "antimatter-next"], check=True, timeout=20)
    with archive.open("rb") as source:
        digest = file_digest(source, "sha256").hexdigest()
    descriptor = manifest()
    advertised = descriptor["latest"]["artifacts"][0]
    advertised |= {"size": archive.stat().st_size, "sha256": "1" * 64}
    write_feed(feed, descriptor)
    environment |= {
        "ANTIMATTER_STATE_DIR": str(profile),
        "ANTIMATTER_FOLDER_EXCHANGE": str(exchange),
        "ANTIMATTER_SESSION_DIR": str(session),
        "ANTIMATTER_NIL_INTERPRETER": str(previous / "bin/nilinterpreter"),
        "ANTIMATTER_SERVER_PROGRAM": str(previous / "share/antimatter/server.nil"),
        "ANTIMATTER_RELEASE_VERSION": "2.1.0-alpha.9",
        "ANTIMATTER_BUNDLE_DIR": str(previous),
    }

    with packaged_server(previous, root, environment, use_fixture_exchange=True) as port:
        def wait_for(status):
            return until(lambda: (state if (state := bridge(port, "updates:state", OWNER))["status"] == status else None),
                         "the installer reached " + status, timeout=45)

        reject(port, "updates:apply", 403, "_" * 48)
        bridge(port, "updates:setAutomatic", OWNER, False)
        receipt = bridge(port, "updates:choose-feed", OWNER)
        info = feed.stat()
        put_private(exchange / "folder-reply", json.dumps({
            "id": receipt, "kind": "verified-directory", "path": str(feed),
            "identity": f"{info.st_dev}:{info.st_ino}",
        }).encode())
        assert bridge(port, "updates:poll-feed", OWNER, receipt)["done"]
        assert wait_for("available")["install"]["canApply"]
        assert bridge(port, "updates:apply", OWNER)["status"] == "installing"
        assert "SHA-256" in wait_for("failed")["error"]
        assert current.resolve(strict=True) == previous

        advertised["sha256"] = digest
        write_feed(feed, descriptor)
        bridge(port, "updates:check", OWNER)
        wait_for("available")
        bridge(port, "updates:apply", OWNER)
        assert wait_for("ready")["readyVersion"] == VERSION
        assert current.resolve(strict=True) != previous
        assert (current / "share/antimatter/renderer/index.html").read_bytes().endswith(marker)
        assert (profile / "untouched").read_bytes() == b"retained profile" and previous.is_dir()

        with provider("update-agent-model") as (endpoint, submitted, releases):
            source = add_provider(port, "update-agent-source", "update-agent-model", endpoint)
            create_agent(port, "update-agent", provider=source, model="update-agent-model")
            running = dispatch(port, "update-agent", "Hold first")
            wait_for_task(port, running, "running")
            until(lambda: bool(submitted), "private provider started the Agent task")
            waiting = dispatch(port, "update-agent", "Queued during restart")
            scheduled = bridge(port, "updates:restart", OWNER)
            assert bridge(port, "updates:restartPrepared", OWNER, scheduled["requestId"], []) is False
            assert wait_for("ready")["restart"]["blockers"] == ["Wait for active work to finish and close open terminals."]
            assert not (session / "restart-update").exists()
            bridge(port, "agents:cancelTask", OWNER, waiting)
            bridge(port, "agents:cancelTask", OWNER, running)
            wait_for_task(port, running, "cancelled")
            wait_for_task(port, waiting, "cancelled")
            releases["Hold first"].set()

        workspace = private_dir(root / "active scan")
        scan_text = "Disposable content for the restart eligibility fixture.\n" * 256
        for group in range(8):
            directory = workspace / f"group-{group}"
            directory.mkdir()
            for index in range(60):
                (directory / f"file-{index:03d}.txt").write_text(scan_text)
        create_threads(port, "update-scan")
        choose(port, exchange, "update-scan", workspace)
        scan = bridge(port, "security:scan", "update-scan", {"modes": ["secrets"]}, OWNER)
        scheduled = bridge(port, "updates:restart", OWNER)
        assert bridge(port, "updates:restartPrepared", OWNER, scheduled["requestId"], []) is False
        assert wait_for("ready")["restart"]["blockers"] == ["Wait for active work to finish and close open terminals."]
        assert not (session / "restart-update").exists()
        assert bridge(port, "security:cancel", "update-scan", OWNER)
        until(lambda: bridge(port, "security:poll", "update-scan", scan, OWNER), "cancelled synthetic Security scan")

        page = "fixture-audio-workbench"
        second_page = "fixture-reopened-workbench"
        assert bridge(port, "chat:renderer-ready", OWNER, page)
        idle = {"playing": False, "exporting": False}
        reject(port, "audio-editor:activity", 403, "_" * 48, page, idle)
        reject(port, "audio-editor:activity", 400, OWNER, page, {"playing": "true", "exporting": False})
        for state in (idle | {"playing": True}, idle | {"exporting": True}):
            assert bridge(port, "audio-editor:activity", OWNER, page, state) is None
            scheduled = bridge(port, "updates:restart", OWNER)
            assert bridge(port, "updates:restartPrepared", OWNER, scheduled["requestId"], []) is False
            assert wait_for("ready")["restart"]["blockers"] == ["The Audio workbench is playing or exporting."]
            assert not (session / "restart-update").exists()
        assert bridge(port, "chat:renderer-close", OWNER, page)
        assert bridge(port, "chat:renderer-ready", OWNER, second_page)
        reject(port, "audio-editor:activity", 403, OWNER, page, idle | {"playing": True})

        scheduled = bridge(port, "updates:restart", OWNER)
        assert scheduled["version"] == VERSION
        assert bridge(port, "updates:restartPrepared", OWNER, scheduled["requestId"], ["Unsaved fixture draft"]) is False
        assert not (session / "restart-update").exists()
        assert wait_for("ready")["restart"]["blockers"] == ["Unsaved fixture draft"]
        assert bridge(port, "audio-editor:activity", OWNER, second_page, idle) is None
        scheduled = bridge(port, "updates:restart", OWNER)
        assert bridge(port, "updates:restartPrepared", OWNER, scheduled["requestId"], []) is True
        restart = session / "restart-update"
        assert restart.read_text() == "1" and restart.stat().st_mode & 0o777 == 0o600


if __name__ == "__main__":
    parser = ArgumentParser(description=__doc__)
    parser.add_argument("--package", type=Path, required=True)
    args = parser.parse_args()
    with TemporaryDirectory(prefix="antimatter-update-apply-") as temporary:
        verify(args.package.resolve(strict=True), Path(temporary))
    print("Update Settings rejected a changed archive, installed the verified release, and waited for Agent tasks and renderer confirmation.")
