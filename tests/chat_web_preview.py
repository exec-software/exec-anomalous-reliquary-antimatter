"""Verify that only trusted desktop Chat can open an admitted Preview URL."""

from argparse import ArgumentParser
import json
from pathlib import Path
from tempfile import TemporaryDirectory

from chat_partial_recovery import prepare
from elf_package import HOST, bridge, packaged_server, private_env, unused_port
from local_chat import MODEL, add_source, wait_for_update
from memory_tools import call, names, provider, tool_results
from movie_media import private_dir, put_private
from movie_workbench import OWNER
from workspace_bridge import create_threads


TOOL = "preview_url"
PAGE = "scoped-chat-preview-page"


def verify(package, room):
    profile = private_dir(room / "profile")
    exchange = private_dir(room / "exchange")
    put_private(exchange / "window-authority", OWNER.encode())
    env = private_env(room / "env") | {
        "ANTIMATTER_STATE_DIR": str(profile), "ANTIMATTER_FOLDER_EXCHANGE": str(exchange),
        "ANTIMATTER_KEYRING": "off",
    }
    plans = {}
    with provider(plans) as (url, seen), packaged_server(
            package, room, env, use_fixture_exchange=True) as port:
        site_port = unused_port()
        address = f"http://localhost:{site_port}/sample?q=1"
        normalized = f"http://{HOST}:{site_port}/sample?q=1"
        rejected = [
            call("file", TOOL, url="file:///tmp/sample.html"),
            call("credential", TOOL, url=f"http://test-name:test-secret@localhost:{site_port}/sample"),
            call("bridge", TOOL, url=f"http://localhost:{port}/healthz"),
            call("numeric", TOOL, url=f"http://127.0.0.1:{port}/healthz"),
        ]
        plans.update({
            "Show a page": [[call("open", TOOL, url=address, title="Sample page")]],
            "Show invalid pages": [rejected],
            "Try from browser": [[call("outside", TOOL, url=address)]],
        })
        create_threads(port, "primary")
        assert bridge(port, "chat:renderer-ready", OWNER, PAGE)
        source = add_source(port, url, MODEL)

        def send(prompt, run, *authority):
            data = prepare(port, source, prompt, run)
            data["accessMode"] = "read"
            receipt = bridge(port, "chat:stream", data, *authority)
            update = wait_for_update(port, receipt, 0, lambda row: row["phase"] != "running")
            assert update["phase"] == "complete", update
            return {activity["callId"]: activity for item in update["events"] if item["kind"] == "tool"
                    if (activity := json.loads(item["content"]))["toolName"] == TOOL}

        opened = send("Show a page", "page", OWNER, PAGE)["open"]
        assert TOOL in names(seen["Show a page"][0])
        assert opened["status"] == "done" and opened["tier"] == "read" and not opened["awaitingApproval"]
        assert opened["preview"] == {"kind": "page", "target": normalized, "title": "Sample page"}
        result, = tool_results(seen["Show a page"][-1])
        assert result["content"] == "Sent the page to the desktop Preview pane."

        errors = send("Show invalid pages", "invalid", OWNER, PAGE)
        assert set(errors) == {row["id"] for row in rejected}
        for activity in errors.values():
            assert activity["status"] == "failed" and "preview" not in activity and activity["args"] == "{}"

        outside = send("Try from browser", "browser")
        assert TOOL not in names(seen["Try from browser"][0])
        assert all(row["status"] == "denied" and "preview" not in row for row in outside.values())


if __name__ == "__main__":
    parser = ArgumentParser(description=__doc__)
    parser.add_argument("--package", required=True, type=lambda path: Path(path).resolve(strict=True))
    with TemporaryDirectory(prefix="antimatter-chat-web-preview-") as folder:
        verify(parser.parse_args().package, Path(folder))
    print("Chat handed URL selection to the isolated desktop Preview and rejected private, credentialed and untrusted requests.")
