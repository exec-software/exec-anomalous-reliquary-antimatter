#!/usr/bin/env python3
"""Verify the private same-issue continuation on all three native provider protocols."""

from argparse import ArgumentParser
from http.server import BaseHTTPRequestHandler
import json
from pathlib import Path
import subprocess
from tempfile import TemporaryDirectory

from elf_package import private_env
from hosted_chat import tls_server
from movie_media import private_dir, put_private

ROOT = Path(__file__).resolve().parents[1]
MODEL = "workflow-fixture-model"
KEY = "synthetic-workflow-provider-key"
ORIGINAL = "original issue file"
FIRST = "First turn is complete."
SECOND = "Continuation is complete."
GUIDANCE = "Continue the same issue and check prior work."
TOOLS = {"read_file", "edit_file", "write_file"}
PROTOCOLS = {
    "/messages": ("anthropic-messages", "anthropic"),
    "/responses": ("openai-responses", "openai"),
    "/chat/completions": ("openai-chat", "openai-compatible"),
}


def encode_answer(suffix, text, call=None, opaque=False):
    if call:
        call_id, name, args = call
    if suffix == "/messages":
        blocks = []
        if opaque:
            blocks.append({"type": "thinking", "thinking": "Private model thinking", "signature": "final-signature"})
        if text:
            blocks.append({"type": "text", "text": text})
        if call:
            blocks.append({"type": "tool_use", "id": call_id, "name": name, "input": args})
        return {"type": "message", "role": "assistant", "content": blocks,
                "stop_reason": "tool_use" if call else "end_turn"}
    if suffix == "/responses":
        items = []
        if opaque:
            items.append({"type": "reasoning", "id": "rs_final", "encrypted_content": "final-encrypted", "summary": []})
        if text:
            items.append({"type": "message", "role": "assistant", "id": "msg_" + str(len(text)),
                          "status": "completed", "content": [{"type": "output_text", "text": text}]})
        if call:
            items.append({"type": "function_call", "id": f"fc_{call_id}", "call_id": call_id, "name": name,
                          "status": "completed", "arguments": json.dumps(args)})
        return {"status": "completed", "output": items}
    message = {"role": "assistant", "content": text}
    if call:
        message["tool_calls"] = [{"id": call_id, "type": "function",
                                  "function": {"name": name, "arguments": json.dumps(args)}}]
    return {"choices": [{"message": message, "finish_reason": "tool_calls" if call else "stop"}]}


def fixture_handler(requests):
    class Source(BaseHTTPRequestHandler):
        protocol_version = "HTTP/1.1"

        def log_message(self, *_arguments):
            pass

        def do_POST(self):
            _, prefix, rest = self.path.split("/", 2)
            suffix = "/" + rest
            if suffix == "/messages":
                assert self.headers.get("x-api-key") == KEY
            else:
                assert self.headers.get("Authorization") == f"Bearer {KEY}"
            incoming = json.loads(self.rfile.read(int(self.headers["Content-Length"])))
            assert incoming["model"] == MODEL and incoming["stream"] is True
            seen = requests.setdefault(prefix, [])
            seen.append(incoming)
            position = len(seen)
            if position == 1:
                answer = encode_answer(suffix, "", ("read-initial", "read_file", {"path": "details.txt"}))
            elif position == 2:
                answer = encode_answer(suffix, FIRST, opaque=True)
            elif position == 3:
                action = ("create-late", "write_file", {"path": "forged.txt", "content": "wrong"}) if prefix.endswith("-qa") else (
                    "edit-later", "edit_file", {"path": "details.txt", "old_string": ORIGINAL, "new_string": "revised issue file"})
                answer = encode_answer(suffix, "", action)
            else:
                assert position == 4
                answer = encode_answer(suffix, SECOND)
            media = "application/json"
            payload = json.dumps(answer).encode()
            if position == 2 and suffix == "/responses":
                events = [{"type": "response.output_text.delta", "delta": FIRST},
                          {"type": "response.completed", "response": answer}]
                payload = "".join("data: " + json.dumps(event) + "\n\n" for event in events).encode()
                media = "text/event-stream"
            if position == 2 and suffix == "/messages":
                events = []
                for index, block in enumerate(answer["content"]):
                    events.extend([{"type": "content_block_start", "index": index, "content_block": block},
                                   {"type": "content_block_stop", "index": index}])
                events.extend([{"type": "message_delta", "delta": {"stop_reason": "end_turn"}},
                               {"type": "message_stop"}])
                payload = "".join("data: " + json.dumps(event) + "\n\n" for event in events).encode()
                media = "text/event-stream"
            self.send_response(200)
            self.send_header("Content-Type", media)
            self.send_header("Content-Length", str(len(payload)))
            self.end_headers()
            self.wfile.write(payload)

    return Source


def verify_transcript(suffix, seen, initial, read_only):
    first, results, resumed, continued_results = seen
    schemas = lambda row: {tool.get("function", tool)["name"] for tool in row.get("tools", [])}
    expected = {"read_file"} if read_only else TOOLS
    assert schemas(first) == schemas(resumed) == expected and not schemas(results) and not schemas(continued_results)
    rows = resumed["input"] if suffix == "/responses" else resumed["messages"]
    previous = results["input"] if suffix == "/responses" else results["messages"]
    assert rows[:len(previous)] == previous, (rows, previous)
    assert all(word in json.dumps(previous) for word in ("read-initial", ORIGINAL, initial)), previous
    assert json.dumps(rows).count(initial) == 1 and json.dumps(rows).count(GUIDANCE) == 1, rows
    if suffix == "/responses":
        assert rows[-3]["type"] == "reasoning" and rows[-3]["encrypted_content"] == "final-encrypted", rows
        assert rows[-2]["type"] == "message" and rows[-2]["content"][0]["text"] == FIRST, rows
    elif suffix == "/messages":
        first_completion = rows[-2]["content"]
        assert first_completion[0]["signature"] == "final-signature" and first_completion[1]["text"] == FIRST, rows
    else:
        assert rows[-2] == {"role": "assistant", "content": FIRST}, rows
    assert rows[-1]["role"] == "user" and GUIDANCE in json.dumps(rows[-1]), rows
    assert KEY not in json.dumps(seen)
    final = json.dumps(continued_results)
    assert ("unavailable to a workflow worker" if read_only else "Replaced 1") in final, final


def run_case(args, artifact, room, port, suffix, scenario, requests):
    profile = private_dir(room / "profile")
    put_private(profile / "chat-turn-budget.json", b'{"version":1,"turnBudget":{"enabled":true,"limit":1}}')
    issue = private_dir(profile / "issue")
    put_private(issue / "details.txt", (ORIGINAL + "\n").encode())
    prefix = room.name
    protocol, kind = PROTOCOLS[suffix]
    trust = room.parent.parent / "tls/root.pem"
    initial = f"First task in {prefix}."
    fixture = room / "fixture.json"
    put_private(fixture, json.dumps({
        "provider": {"id": "fixture-source", "name": "Workflow fixture", "kind": kind, "protocol": protocol,
                     "baseUrl": f"https://localhost:{port}/{prefix}", "apiKey": KEY, "models": [{"id": MODEL, "name": MODEL}]},
        "request": {"requestId": "pipeline-continuation", "providerId": "fixture-source", "model": MODEL,
                    "messages": [{"role": "user", "content": initial}]},
    }).encode())
    completed = subprocess.run(
        [args.interpreter, "--no-ai", artifact, "--", profile, issue, trust, scenario, fixture],
        capture_output=True, text=True, env=private_env(room / "runtime"), timeout=22,
    )
    assert completed.returncode == 0 and KEY not in completed.stdout, completed
    output = completed.stdout.splitlines()
    seen = requests[prefix]
    if scenario in ("credentials", "workspace"):
        expected = "inference source or credentials changed" if scenario == "credentials" else "issue workspace changed"
        assert expected in output[-1] and len(seen) == 2, (output[-1], len(seen))
        return
    phases = [json.loads(line) for line in output]
    terminals = [batch for batch in phases if batch["phase"] == "complete"]
    assert len(terminals) == 2, phases
    transcript = [item["content"] for batch in phases for item in batch["events"] if item["kind"] == "content"]
    assert transcript == [FIRST, SECOND], transcript
    verify_transcript(suffix, seen, initial, scenario == "qa")
    expected_text = ORIGINAL if scenario == "qa" else "revised issue file"
    assert (issue / "details.txt").read_text().strip() == expected_text and not (issue / "forged.txt").exists()
    assert not (profile / "conversations.json").exists() and not (profile / "workspace-roots.json").exists()


def main():
    parser = ArgumentParser(description=__doc__)
    for argument in ("compiler", "interpreter", "stdlib", "web"):
        parser.add_argument("--" + argument, required=True, type=lambda item: Path(item).resolve(strict=True))
    args = parser.parse_args()
    with TemporaryDirectory(prefix="antimatter-workflow-continuation-") as folder:
        root = Path(folder).resolve()
        requests = {}
        with tls_server(private_dir(root / "tls"), fixture_handler(requests)) as (port, sni):
            for encoding, flags in (("text", []), ("binary", ["--emit-binary-nil"])):
                artifact = root / (encoding + ".nil")
                subprocess.run([args.compiler, "--quiet", "--no-bundle", *flags, "-I", args.stdlib,
                                "-I", args.web / "src", "-I", ROOT / "backend", "-o", artifact,
                                ROOT / "tests/workflow_continuation.matrix"], check=True, timeout=30)
                room = private_dir(root / encoding)
                for suffix, protocol in PROTOCOLS.items():
                    for scenario in ("work", "qa"):
                        run_case(args, artifact, private_dir(room / f"{encoding}-{protocol[0]}-{scenario}"),
                                 port, suffix, scenario, requests)
                for scenario in ("credentials", "workspace"):
                    run_case(args, artifact, private_dir(room / f"{encoding}-{scenario}"),
                             port, "/chat/completions", scenario, requests)
            assert sni and set(sni) == {"localhost"}
    print("Text/binary NIL passed private continuation on Chat, Responses, and Messages plus credential/root drift.")


if __name__ == "__main__":
    main()
