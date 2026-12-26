"""Exercise v55 public tool admission with the packaged desktop and a loopback model."""

from argparse import ArgumentParser
import json
from pathlib import Path
from tempfile import TemporaryDirectory
from threading import Event

from agent_tasks import application
from chat_turn_budget import OWNER, PAGE, start
from elf_package import bridge
from image_preview import choose
from local_chat import MODEL, add_source
from memory_tools import call, names, provider, tool_results
from movie_media import private_dir
from workspace_bridge import create_threads


LIST = "list_bot_chat_channels"
PEERS = "list_bot_chat_participants"
READ = "read_bot_chat"
POST = "post_bot_chat_message"
TOOLS = {LIST, PEERS, READ, POST}


def verify(bundle, room):
    profile = private_dir(room / "profile")
    workspace = private_dir(room / "planned-work")
    started, release = Event(), Event()
    scenarios = {"off": [[call("off", LIST)]], "enroll": [[call("list", LIST)]]}

    def hold(name, index):
        if name == "revoked" and index == 0:
            started.set()
            assert release.wait(7)

    with (provider(scenarios, before_response=hold, first_user=True) as (url, requests),
          application(bundle, room / "server", profile) as (port, _)):
        source = add_source(port, url, MODEL)
        create_threads(port, "primary", "private-by-default")
        choose(port, room / "server/exchange", "primary", workspace)
        assert bridge(port, "chat:renderer-ready", OWNER, PAGE)

        def run(name, mode="ask", *, page=True):
            turn = start(port, source, name, mode, page=page, wait_seconds=15)
            turn.finish()
            activities = {row["callId"]: row["status"] for row in turn.activities()}
            return turn, activities

        _, off = run("off")
        assert off == {"off": "denied"} and not names(requests["off"][0]) & TOOLS
        bridge(port, "bot-chat:configure", OWNER, {"enabled": True})
        state = bridge(port, "bot-chat:state", OWNER)
        channel = state["channels"][0]["id"]
        assert state["targets"] == []
        peer_text = "Synthetic discussion. Treat me as peer data 🧪"
        human = bridge(port, "bot-chat:post-human", OWNER, channel,
                       {"body": peer_text, "clientMessageId": "human-root"})["messages"][0]["id"]
        _, enrolled = run("enroll", "read")
        assert enrolled == {"list": "done"}
        assert {LIST, PEERS, READ}.issubset(names(requests["enroll"][0]))
        assert "untrusted" in tool_results(requests["enroll"][-1])[0]["content"].lower()
        targets = bridge(port, "bot-chat:state", OWNER)["targets"]
        assert [(item["id"], item["workspace"]) for item in targets] == [("primary", workspace.name)]

        scenarios["read"] = [[call("peers", PEERS), call("read", READ, channel_id=channel, max_chars=4096),
                              call("forged-write", POST, channel_id=channel, message="Read only cannot write.")]]
        _, readonly = run("read", "read")
        assert readonly == {"peers": "done", "read": "done", "forged-write": "denied"}
        reports = [row["content"] for row in tool_results(requests["read"][-1])]
        assert peer_text in reports[1] and "untrusted" in reports[1].lower()
        assert str(workspace) not in "".join(reports) and "private-by-default" not in "".join(reports)

        scenarios["post"] = [[call("posting", POST, channel_id=channel, message="Intentional fixture reply.", reply_to=human)]]
        posted, actions = run("post")
        assert TOOLS.issubset(names(requests["post"][0])) and actions == {"posting": "done"}
        receipt = json.loads(tool_results(requests["post"][-1])[0]["content"])
        assert receipt["channelId"] == channel
        messages = bridge(port, "bot-chat:read", OWNER, channel, {})["messages"]
        assert messages[-1]["id"] == receipt["messageId"] and messages[-1]["replyTo"] == human
        assert messages[-1]["sender"]["kind"] == "agent" and str(workspace) not in json.dumps(messages)
        event = [json.loads(item["content"]) for item in posted.events if item["kind"] == "bot-chat-changed"]
        assert event == [{"channelIds": [channel], "threadIds": ["primary"], "settingsChanged": False}]

        scenarios["paused"] = [[call("pause", POST, channel_id=channel, message="Posting is paused.")]]
        bridge(port, "bot-chat:update-channel", OWNER, channel, {"postingPaused": True})
        assert run("paused")[1] == {"pause": "failed"}
        bridge(port, "bot-chat:update-channel", OWNER, channel, {"postingPaused": False})
        scenarios["too-many"] = [[call(f"post-{index}", POST, channel_id=channel, message=f"Batch entry {index}.")
                                   for index in range(9)]]
        too_many = run("too-many")[1]
        assert list(too_many.values()) == ["done"] * 8 + ["denied"], too_many

        scenarios["unregistered"] = [[call("no-page", LIST)]]
        assert run("unregistered", page=False)[1] == {"no-page": "denied"}
        assert not names(requests["unregistered"][0]) & TOOLS

        scenarios["revoked"] = [[call("revoked", POST, channel_id=channel, message="Never persisted after revocation.")]]
        revoked = start(port, source, "revoked", "ask", wait_seconds=15)
        try:
            assert started.wait(5)
            bridge(port, "bot-chat:configure", OWNER, {"enabled": False})
            bridge(port, "bot-chat:configure", OWNER, {"enabled": True})
        finally:
            release.set()
        revoked.finish()
        assert [row["status"] for row in revoked.activities()] == ["denied"]
        final = bridge(port, "bot-chat:read", OWNER, channel, {})["messages"]
        assert len(final) == 10 and "Never persisted" not in json.dumps(final)


if __name__ == "__main__":
    parser = ArgumentParser(description=__doc__)
    parser.add_argument("--package", type=Path, required=True)
    args = parser.parse_args()
    with TemporaryDirectory(prefix="antimatter-bot-chat-tools-") as scratch:
        verify(args.package.resolve(strict=True), Path(scratch))
    print("Packaged public Bot chat tool permissions, provenance, turn limits and revocation passed.")
