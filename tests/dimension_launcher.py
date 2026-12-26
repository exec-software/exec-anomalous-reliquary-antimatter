#!/usr/bin/env python3
"""Exercise saved Dimension views, private chat ports and fresh Chromium sessions."""
from argparse import ArgumentParser
import json
from pathlib import Path
import subprocess
from tempfile import TemporaryDirectory

from agent_tasks import application
from desktop_window_actions import until
from elf_package import HOST, bridge
from lambda_desktop import chat_source
from local_chat import MODEL, add_source
from movie_media import private_dir
from movie_workbench import OWNER
from remote_desktop_view import chromium
from workspace_bridge import create_threads


THREAD = "dimension-launcher"
PROMPT = "Saved conversation for Dimension."
PREVIOUS = "Do not replay this saved reply."
DRAFT = "Keep my unsent draft λ"


def instrument_desk(port):
    """Use ordinary saved bonds and the production Note and Send cards as observers."""
    layout = bridge(port, "surface:layout")
    library = json.loads(layout["antimatter.lambda.views"])
    desk = next(view["lattice"] for view in library["views"] if view["name"] == "Desk")
    places = desk["root"]["placements"]
    places[:] = [p for p in places if p["molecule"]["id"] not in ("d-clock", "d-commands")]
    for index, name in enumerate(("sent-note", "reply-note", "outbound")):
        sender = name == "outbound"
        atom = {"id": name + "-a", "atom": "lambda.send" if sender else "lambda.note",
                "props": {"channel": "private-test"} if sender else {}}
        places.append({"x": .71, "y": .09 + .24 * index, "width": .27, "height": .21,
                       "z": 5 + index, "molecule": {"id": name, "title": name, "atoms": [atom]}})
    for name, source, output, target, receiver in (
            ("sent", "d-composer", "sent", "sent-note", "text"),
            ("reply", "d-transcript", "reply", "reply-note", "text"),
            ("forward", "reply-note", "written", "outbound", "value")):
        desk["bonds"].append({"id": name, "from": {"atom": source + "-a", "port": output},
                              "to": {"atom": target + "-a", "port": receiver}})
    layout["antimatter.lambda.views"] = json.dumps(library)
    assert bridge(port, "surface:save-layout", layout)


def check(package, root, chrome):
    with chat_source() as upstream, application(package, root / "desktop", private_dir(root / "profile")) as (port, _):
        bridge(port, "setup:complete")
        provider = add_source(port, f"http://{HOST}:{upstream}/v1", MODEL)["id"]
        create_threads(port, THREAD)
        state = bridge(port, "conversations:load")
        state["threads"][0].update(providerId=provider, modelId=MODEL,
                                   messages=[{"id": "prompt", "role": "user", "content": PROMPT},
                                             {"id": "history", "role": "assistant", "content": PREVIOUS}])
        bridge(port, "conversations:save", state)

        def saved(view):
            data = bridge(port, "surface:layout").get("antimatter.lambda.views")
            if not data:
                return False
            catalog = json.loads(data)
            selected = next(item for item in catalog["views"] if item["id"] == catalog["activeId"])
            if selected["name"] != view:
                return False
            assert [item["name"] for item in catalog["views"]] == ["Desk", "Chat", "Focus"]
            conversations = bridge(port, "conversations:load")
            assert conversations["threads"][0]["messages"] == state["threads"][0]["messages"]
            return conversations["drafts"].get(THREAD, {}).get("text") == DRAFT

        # A fresh browser in the second pass can only see a persisted arrangement and draft.
        for phase, active in (("open", "Focus"), ("restore", "Desk")):
            with chromium(private_dir(root / phase), chrome) as debug:
                subprocess.run([package / "vendor/nodejs/bin/node", Path(__file__).with_suffix(".mjs"), debug,
                                f"http://{HOST}:{port}/", OWNER, phase, PROMPT, DRAFT], check=True, timeout=65)
                until(lambda: saved(active), f"save {active} and the unsent draft", timeout=12)
        assert bridge(port, "surface:get") == "lambda"
        instrument_desk(port)
        for phase in ("ports", "reopen"):
            with chromium(private_dir(root / phase), chrome) as debug:
                subprocess.run([package / "vendor/nodejs/bin/node", Path(__file__).with_suffix(".mjs"), debug,
                                f"http://{HOST}:{port}/", OWNER, phase, PROMPT, DRAFT], check=True, timeout=65)
            expected = "Stream begins" + "".join(f" · {i}" for i in range(64)) + " · finished"
            def persisted():
                snapshot = bridge(port, "conversations:load")
                thread = next(row for row in snapshot["threads"] if row["id"] == THREAD)
                return ([m["content"] for m in thread["messages"]] == [PROMPT, PREVIOUS, "Unsent λ draft", expected]
                        and snapshot["drafts"].get(THREAD, {}).get("text") == DRAFT + "\n\n" + expected)
            until(persisted, "one accepted send and a separate unsent draft", timeout=12)
            assert "Stream begins" not in json.dumps(bridge(port, "surface:layout"))


if __name__ == "__main__":
    parser = ArgumentParser(description=__doc__)
    parser.add_argument("package", type=Path)
    parser.add_argument("--chrome", default="/usr/bin/google-chrome")
    args = parser.parse_args()
    with TemporaryDirectory(prefix="dimension-launcher-") as directory:
        check(args.package.resolve(), Path(directory), args.chrome)
    print("Launcher views, unsent drafts, live Sent and Reply bonds, opt-in insertion and private relay boundaries passed.")
