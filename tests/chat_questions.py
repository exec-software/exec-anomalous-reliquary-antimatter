#!/usr/bin/env python3
"""Exercise Chat questions and the exact desktop turn that owns each one."""

from argparse import ArgumentParser
from http.server import BaseHTTPRequestHandler
import json
from pathlib import Path
from tempfile import TemporaryDirectory

from chat_partial_recovery import prepare
from elf_package import bridge, packaged_server, private_env
from hosted_chat import KEY as FIXTURE_KEY, MODEL as HOSTED, probe_input, tls_server
from local_chat import MODEL, add_source, start_payload, wait_for_update
from memory_tools import call, provider
from movie_workbench import OWNER
from responses_memory_tools import answer as responses_text, call as responses_call, response as responses_result
from workspace_bridge import create_threads

QUESTIONS = [{
    "header": "Export format", "question": "Choose the export\nformat.", "options": [
        {"label": "Plain text", "description": "Works in any editor"}, "Markdown",
    ],
}, {
    "header": "Include", "question": "Which columns should be included?",
    "options": ["Date", "Owner", "Status"], "multiSelect": True,
}]
PAGE = "desktop-questions"


def waiting(port, receipt):
    def active(state):
        return any(event["kind"] == "tool" and json.loads(event["content"]).get("status") == "running"
                   for event in state["events"])

    state = wait_for_update(port, receipt, 0, active)
    activity = next(json.loads(event["content"]) for event in state["events"]
                    if event["kind"] == "tool" and json.loads(event["content"])["status"] == "running")
    assert activity["serverId"] == "antimatter.ask" and not activity["awaitingApproval"]
    assert state["phase"] == "running"
    return state["cursor"], activity, f'{receipt["id"]}:{activity["activityId"]}'


def verify(package, root):
    env = private_env(root / "env")
    exchange = root / "exchange"
    exchange.mkdir(mode=0o700)
    (exchange / "window-authority").write_text(OWNER)
    (exchange / "window-authority").chmod(0o600)
    env |= {"ANTIMATTER_STATE_DIR": str(root / "profile"), "ANTIMATTER_FOLDER_EXCHANGE": str(exchange)}
    scenarios = {case: [[call("same-provider-call", "ask_user", questions=QUESTIONS)]]
                 for case in ["Answer", "Discuss", "Dismiss", "Interrupted", "Unattended"]}
    scenarios["Invalid input"] = [[call("same-provider-call", "ask_user", questions=[
        {"question": "Which tab?", "options": ["Éditor", "éditor"]},
    ])]]
    with provider(scenarios) as (url, seen), packaged_server(package, root, env, use_fixture_exchange=True) as port:
        create_threads(port, "one", "two", "other")
        source = add_source(port, url, MODEL)
        assert bridge(port, "chat:renderer-ready", OWNER, PAGE)

        def start(case, run, thread):
            payload = prepare(port, source, case, run, thread)
            return bridge(port, "chat:stream", payload, OWNER, PAGE)

        def finish(receipt, phase, cursor=0):
            return wait_for_update(port, receipt, cursor, lambda state: state["phase"] == phase)

        def answer(receipt, ask_id, outcome, *, owner=OWNER, page=PAGE, status=200):
            return bridge(port, "ask:answer", owner, page, receipt["id"], receipt["receipt"], ask_id, outcome, status=status)

        def model_result(case):
            return next(item["content"] for item in seen[case][1]["messages"] if item["role"] == "tool")

        one = start("Answer", "ask-first", "one")
        two = start("Discuss", "ask-second", "two")
        cursor, activity, first = waiting(port, one)
        _, _, second = waiting(port, two)
        assert first != second and len(seen["Answer"]) == len(seen["Discuss"]) == 1
        choices = json.loads(activity["args"])["questions"]
        assert choices[0]["question"] == "Choose the export format."
        assert choices[0]["options"][1] == {"label": "Markdown", "description": None}
        assert "ask_user" in [item["function"]["name"] for item in seen["Answer"][0]["tools"]]

        choice = {"kind": "answered", "answers": [
            {"chosen": ["NOT_OFFERED", "plain text"], "text": "First line\r\nSecond line"},
            {"chosen": ["Status", "NOT_OFFERED", "Owner", "Status"], "text": None},
        ]}
        answer(one, first, choice, owner="0" * 48, status=403)
        assert answer(one, first, choice, page="other-page") is False
        assert answer(one, second, choice) is False
        assert answer(one | {"receipt": two["receipt"]}, first, choice) is False
        answer(one, first, {"kind": "answered", "answers": []}, status=422)
        assert len(seen["Answer"]) == 1
        assert answer(one, first, choice) is True
        assert answer(one, first, choice) is False
        final = finish(one, "complete", cursor)
        assert {"kind": "ask-settled", "content": '"answered"'} in final["events"]
        assert "Plain text — they also said: First line\nSecond line" in model_result("Answer")
        assert "Status, Owner" in model_result("Answer") and "NOT_OFFERED" not in model_result("Answer")
        assert answer(two, second, {"kind": "discuss", "note": "Can we review the trade-off?"})
        finish(two, "complete")
        assert "rather talk this through" in model_result("Discuss") and "review the trade-off?" in model_result("Discuss")

        dismissed = start("Dismiss", "ask-dismissed", "one")
        _, _, dismiss_id = waiting(port, dismissed)
        assert answer(dismissed, dismiss_id, {"kind": "dismissed"})
        finish(dismissed, "complete")
        assert "closed the question without answering" in model_result("Dismiss")

        invalid = start("Invalid input", "ask-invalid", "one")
        failed = finish(invalid, "complete")
        assert all(event["kind"] != "tool" or json.loads(event["content"])["status"] != "running" for event in failed["events"])
        assert "distinct option labels" in model_result("Invalid input")

        cancelled = start("Interrupted", "ask-interrupted", "two")
        _, _, cancel_id = waiting(port, cancelled)
        assert bridge(port, "chat:renderer-close", OWNER, PAGE)
        result = finish(cancelled, "cancelled")
        assert any(event["kind"] == "tool" and "Nothing was decided" in event["content"] for event in result["events"])
        assert answer(cancelled, cancel_id, choice) is False and len(seen["Interrupted"]) == 1

        payload = start_payload(source, "unattended-ask", "Unattended") | {"threadId": "other"}
        unattended = bridge(port, "chat:stream", payload)
        result = finish(unattended, "complete")
        assert "ask_user" not in [item["function"]["name"] for item in seen["Unattended"][0].get("tools", [])]
        assert all(event["kind"] != "tool" or json.loads(event["content"])["status"] != "running" for event in result["events"])
        assert "no desktop conversation" in model_result("Unattended")


def verify_hosted(package, root):
    root.mkdir()
    seen = {"/v1/responses": [], "/v1/messages": []}

    class Model(BaseHTTPRequestHandler):
        def log_message(self, *_args):
            pass

        def respond(self, value):
            content = json.dumps(value).encode()
            self.send_response(200)
            self.send_header("Content-Type", "application/json")
            self.send_header("Content-Length", str(len(content)))
            self.end_headers()
            self.wfile.write(content)

        def do_GET(self):
            self.respond({"data": [{"id": HOSTED}]})

        def do_POST(self):
            body = json.loads(self.rfile.read(int(self.headers["Content-Length"])))
            requests = seen[self.path]
            requests.append(body)
            assert body["model"] == HOSTED
            if self.path == "/v1/responses":
                assert self.headers.get("Authorization") == f"Bearer {FIXTURE_KEY}"
                block = responses_call("ask", "ask_user", questions=QUESTIONS) if len(requests) == 1 else responses_text("Responses resumed.", "end")
                self.respond(responses_result([block]))
            else:
                assert self.headers.get("x-api-key") == FIXTURE_KEY
                block, reason = ({"type": "tool_use", "id": "toolu_ask", "name": "ask_user", "input": {"questions": QUESTIONS}}, "tool_use") if len(requests) == 1 else (
                    {"type": "text", "text": "Messages resumed."}, "end_turn")
                self.respond({"id": "fixture-message", "type": "message", "role": "assistant", "model": HOSTED,
                    "content": [block], "stop_reason": reason, "usage": {"input_tokens": 16, "output_tokens": 4}})

    exchange = root / "exchange"
    exchange.mkdir(mode=0o700)
    authority = exchange / "window-authority"
    authority.write_text(OWNER)
    authority.chmod(0o600)
    env = private_env(root / "env") | {"ANTIMATTER_STATE_DIR": str(root / "profile"),
        "ANTIMATTER_CA_FILE": str(root / "root.pem"), "ANTIMATTER_FOLDER_EXCHANGE": str(exchange)}
    with tls_server(root, Model) as (endpoint, _), packaged_server(package, root, env, use_fixture_exchange=True) as port:
        create_threads(port, "responses", "messages")
        assert bridge(port, "chat:renderer-ready", OWNER, PAGE)
        for label, protocol in (("responses", "openai-responses"), ("messages", "anthropic-messages")):
            config = probe_input(f"https://localhost:{endpoint}/v1", protocol)
            discovered = bridge(port, "providers:probe", config)
            assert discovered["ok"]
            source = bridge(port, "providers:add", {**config, "name": f"Ask {label}", "id": f"ask-{label}",
                "kind": "openai" if label == "responses" else "anthropic", "models": discovered["models"], "supportsStreaming": True})
            payload = prepare(port, source, f"Ask in {label}", f"turn-{label}", label)
            receipt = bridge(port, "chat:stream", payload, OWNER, PAGE)
            cursor, _, ask_id = waiting(port, receipt)
            submissions = seen[f"/v1/{label}"]
            assert len(submissions) == 1 and "ask_user" in [tool["name"] for tool in submissions[0]["tools"]]
            assert bridge(port, "ask:answer", OWNER, PAGE, receipt["id"], receipt["receipt"], ask_id,
                          {"kind": "answered", "answers": [{"chosen": ["Markdown"]}, {"chosen": ["Date"]}]})
            final = wait_for_update(port, receipt, cursor, lambda state: state["phase"] == "complete")
            assert any(event["kind"] == "content" and event["content"] == f"{label.title()} resumed." for event in final["events"])
            if label == "responses":
                result = next(item["output"] for item in submissions[1]["input"] if item.get("type") == "function_call_output")
            else:
                result = next(block["content"] for item in submissions[1]["messages"] if isinstance(item["content"], list)
                              for block in item["content"] if block["type"] == "tool_result")
                if isinstance(result, list):
                    result = "\n".join(item["text"] for item in result)
            assert "→ Markdown" in result and "→ Date" in result


if __name__ == "__main__":
    parser = ArgumentParser(description=__doc__)
    parser.add_argument("--package", required=True, type=lambda value: Path(value).resolve())
    options = parser.parse_args()
    with TemporaryDirectory(prefix="antimatter-chat-questions-") as directory:
        root = Path(directory)
        verify(options.package, root)
        verify_hosted(options.package, root / "hosted")
    print("Desktop Chat questions kept exact ownership and resumed in OpenAI Chat, OpenAI Responses, and Anthropic Messages.")
