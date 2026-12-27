"""Drive the packaged desktop's local steering controls against a held response."""

from argparse import ArgumentParser
from pathlib import Path
from shutil import which
import subprocess
from tempfile import TemporaryDirectory

from agent_tasks import application
from chat_steering import Reply, fixture
from dimension_settings import SELECT
from elf_package import HOST, bridge
from local_chat import MODEL, add_source
from movie_media import private_dir
from movie_workbench import OWNER
from remote_desktop_view import chromium
from workspace_bridge import create_threads


def verify(args, surface, root):
    prompt = "Desktop steering fixture"
    note = "Check the same words twice."
    plans = {prompt: [Reply("First response."), Reply.ready("Second response.")]}
    with fixture(plans, hold_timeout=65) as (source, requests), \
            application(args.package, root / "run", private_dir(root / "profile")) as (port, _):
        bridge(port, "setup:complete")
        bridge(port, SELECT, OWNER, {"surface": surface})
        provider = add_source(port, source, MODEL)["id"]
        create_threads(port, "steering")
        state = bridge(port, "conversations:load")
        state["threads"][0].update(providerId=provider, modelId=MODEL)
        bridge(port, "conversations:save", state)
        with chromium(root, args.chrome) as debug:
            subprocess.run([args.node, Path(__file__).with_suffix(".mjs"), debug,
                            f"http://{HOST}:{port}/", OWNER, surface, prompt, note], check=True, timeout=65)
        assert not plans[prompt][0].release.is_set()
        assert len(requests[prompt]) == 2
        assert requests[prompt][1]["messages"][-1] == {"role": "user", "content": note}
        messages = bridge(port, "conversations:load")["threads"][0]["messages"]
        first, second = messages[-1]["meta"]["typedGuidance"]
        assert first["id"] != second["id"] and first["text"] == second["text"] == note
        assert [first["status"], second["status"]] == ["cancelled", "delivered"]
        print(f"{surface} edited and promoted distinct receipts for identical steering text.")


if __name__ == "__main__":
    parser = ArgumentParser(description=__doc__)
    parser.add_argument("--package", type=Path, required=True)
    parser.add_argument("--node", default=which("node"))
    parser.add_argument("--chrome", default="/usr/bin/google-chrome")
    args = parser.parse_args()
    args.package = args.package.resolve(strict=True)
    for name in ("lambda", "legacy"):
        with TemporaryDirectory(prefix="desktop-steering-") as folder:
            verify(args, name, Path(folder))
