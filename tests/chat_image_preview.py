"""Verify that Chat shows a scoped raster without giving its pixels to the model."""

from argparse import ArgumentParser
import base64
import json
from pathlib import Path
from tempfile import TemporaryDirectory

from chat_partial_recovery import prepare
from elf_package import bridge, packaged_server, private_env
from image_preview import choose, image, request
from local_chat import MODEL, add_source, wait_for_update
from memory_tools import call, names, provider, tool_results
from movie_media import private_dir, put_private
from movie_workbench import OWNER
from workspace_bridge import create_threads


TOOL = "preview_image"
PAGE = "scoped-chat-image-page"
CAPTION = "Sample <img onerror='unsafe'>"
RASTER = image(31, 19)
PREVIEW_CALLS = [
    call("good", TOOL, path="chart.png", caption=CAPTION),
    call("linked", TOOL, path="external.png"),
    call("escaped", TOOL, path="../outside/secret.png"),
    call("invalid", TOOL, path="raster.png"),
]


def verify(package, room):
    profile = private_dir(room / "profile")
    exchange = private_dir(room / "exchange")
    workspace = private_dir(room / "workspace")
    outside = private_dir(room / "outside")
    put_private(exchange / "window-authority", OWNER.encode())
    (workspace / "chart.png").write_bytes(RASTER)
    (workspace / "raster.png").write_text("<svg>never a raster</svg>")
    (outside / "secret.png").write_bytes(RASTER)
    (workspace / "external.png").symlink_to(outside / "secret.png")
    env = private_env(room / "env") | {
        "ANTIMATTER_STATE_DIR": str(profile), "ANTIMATTER_FOLDER_EXCHANGE": str(exchange),
        "ANTIMATTER_KEYRING": "off",
    }
    plans = {
        "Show the figure": [PREVIEW_CALLS],
        "Try without interactive page": [[call("unwatched", TOOL, path="chart.png")]],
        "Try forged workspace": [[call("forged", TOOL, path="chart.png", workspace="/")]],
        "Show after replacement": [[call("replaced", TOOL, path="chart.png")]],
    }

    def before_response(prompt, turn):
        if prompt == "Show after replacement" and turn == 0:
            workspace.rename(room / "earlier")
            workspace.mkdir()
            (workspace / "chart.png").write_bytes(RASTER)

    with provider(plans, before_response=before_response) as (url, seen), packaged_server(
            package, room, env, use_fixture_exchange=True) as port:
        create_threads(port, "primary", "second")
        choose(port, exchange, "primary", workspace)
        choose(port, exchange, "second", outside)
        assert bridge(port, "chat:renderer-ready", OWNER, PAGE)
        source = add_source(port, url, MODEL)

        def send(prompt, run, *authority):
            data = prepare(port, source, prompt, run)
            data["accessMode"] = "read"
            token = bridge(port, "chat:stream", data, *authority)
            update = wait_for_update(port, token, 0, lambda row: row["phase"] != "running")
            assert update["phase"] == "complete", update
            return {activity["callId"]: activity for item in update["events"] if item["kind"] == "tool"
                    if (activity := json.loads(item["content"]))["toolName"] == TOOL}

        observed = send("Show the figure", "figure", OWNER, PAGE)
        assert TOOL in names(seen["Show the figure"][0]), seen["Show the figure"][0]
        assert observed["good"]["status"] == "done", observed
        assert observed["good"]["tier"] == "read" and not observed["good"]["awaitingApproval"]
        assert observed["good"]["preview"] == {"kind": "image", "target": "chart.png", "title": CAPTION,
                                                 "workspace": str(workspace)}
        for key in ("linked", "escaped", "invalid"):
            assert observed[key]["status"] == "failed" and "preview" not in observed[key], observed[key]
        results = tool_results(seen["Show the figure"][-1])
        assert [item["tool_call_id"] for item in results] == [row["id"] for row in PREVIEW_CALLS], results
        assert results[0]["content"] == "Showing chart.png (31×19) to the user."
        serialized = json.dumps(seen["Show the figure"][-1])
        assert base64.b64encode(RASTER).decode() not in serialized and "data:image" not in serialized
        assert request(port, OWNER, "chart.png", str(workspace))[2] == RASTER

        forged = send("Try forged workspace", "forged", OWNER, PAGE)["forged"]
        assert forged["status"] == "failed" and "preview" not in forged

        denied = send("Try without interactive page", "no-page", OWNER)
        assert TOOL not in names(seen["Try without interactive page"][0])
        assert all("preview" not in item for item in denied.values())
        denied = send("Show after replacement", "stale", OWNER, PAGE)
        assert denied["replaced"]["status"] == "denied" and "preview" not in denied["replaced"]
        assert request(port, OWNER, "chart.png", str(workspace))[0] == 422


if __name__ == "__main__":
    parser = ArgumentParser(description=__doc__)
    parser.add_argument("--package", required=True, type=lambda path: Path(path).resolve(strict=True))
    with TemporaryDirectory(prefix="antimatter-chat-image-preview-") as folder:
        verify(parser.parse_args().package, Path(folder))
    print("Chat showed the exact workspace image while withholding pixels and denying stale, forged and non-desktop calls.")
