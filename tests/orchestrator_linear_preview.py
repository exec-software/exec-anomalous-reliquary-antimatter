"""Read the Linear plan and private prompt fields over verified fixture TLS."""

from argparse import ArgumentParser
from contextlib import contextmanager
from http.server import BaseHTTPRequestHandler
import json
from pathlib import Path
import subprocess
from tempfile import TemporaryDirectory
from urllib.parse import urlsplit

from elf_package import packaged_server, private_env
from hosted_chat import tls_server
from image_preview import choose
from movie_media import private_dir, put_private
from movie_workbench import OWNER
from orchestrator_plan import PREVIEW_PROMPT
from smoke import bridge
from workspace_bridge import create_threads


TOKEN = "synthetic-linear-token"
ROOT = Path(__file__).resolve().parents[1]
READ_PAGES = [
    ("issues", None), ("blockers", "rel-next"), ("blockers", "rel-last"),
    ("issues", "issue-next"), ("blockers", "rel-next"),
]


def page(nodes, following=None):
    return {"nodes": nodes, "pageInfo": {"hasNextPage": following is not None, "endCursor": following}}


def issue(name, priority, *, state="Todo", blockers=None, **fields):
    return {"id": f"fixture-{name}", "identifier": name, "title": f"Task {name}", "priority": priority,
            "createdAt": "2026-03-02T00:00:00Z", "state": {"name": state},
            "description": "PRIVATE-ISSUE-TEXT", "inverseRelations": blockers if blockers is not None else page([]),
            **fields}


def blocks(name, state, slot="issue"):
    return {"type": " BlOcKs ", slot: {"id": f" fixture-{name} ", "identifier": f" {name} ", "state": state}}


def environment(root):
    exchange = private_dir(root / "window")
    put_private(exchange / "window-authority", OWNER.encode())
    return private_env(root / "session") | {
        "ANTIMATTER_STATE_DIR": str(root / "profile"),
        "ANTIMATTER_FOLDER_EXCHANGE": str(exchange),
        "ANTIMATTER_CA_FILE": str(root / "trust/root.pem"),
        "OTHER_APP_SECRET": "PRIVATE-ENVIRONMENT-TOKEN",
    }


def workflow(endpoint, key=TOKEN, prompt=PREVIEW_PROMPT):
    return (f"---\ntracker:\n  kind: linear\n  endpoint: {json.dumps(endpoint)}\n"
            f"  api_key: {json.dumps(key)}\n  project_slug: test-project\n"
            f"  active_states: [Todo, In Progress, Done]\n"
            f"  terminal_states: [Resolved, Done]\n---\n{prompt}\n")


@contextmanager
def fixture(root):
    requests = []
    control = {"mode": "normal", "mutate": None, "done": set(), "states": {}, "omit": set(), "ids_fault": False}

    class Linear(BaseHTTPRequestHandler):
        protocol_version = "HTTP/1.1"

        def log_message(self, _format, *_arguments):
            pass

        def do_POST(self):
            assert self.path == "/graphql" and self.headers.get("Authorization") == TOKEN
            incoming = json.loads(self.rfile.read(int(self.headers["Content-Length"])))
            variables = incoming["variables"]
            after = variables["after"]
            query = incoming["query"]
            relation = "query SymphonyIssueRelations(" in query
            terminal = "query SymphonyTerminalIssues(" in query
            states = "query SymphonyIssueStates(" in query
            assert "mutation" not in query and "PRIVATE-" not in json.dumps(incoming)
            if terminal or states:
                assert "project { slugId }" in query and variables["projectSlug"] == "test-project"
            else:
                assert "type issue { id identifier state { name } }" in query
            requests.append(("terminal" if terminal else "states" if states else "blockers" if relation else "issues", after))
            status = 200
            if control["mutate"] is not None:
                mutate, control["mutate"] = control["mutate"], None
                mutate()
            if control["mode"] == "graphql-error":
                document = {"errors": [{"message": "PRIVATE-REMOTE-ERROR"}]}
            elif control["mode"] == "redirect":
                status = 302
                document = {"error": "PRIVATE-REMOTE-ERROR"}
            elif terminal:
                assert after is None and variables["stateNames"] == ["Resolved", "Done"]
                resolved = {"CLOSED": "Done"} | {name: "Done" for name in control["done"]}
                resolved.update(control["states"])
                rows = [issue(name, None, state=state, project={"slugId": "test-project"})
                        for name, state in resolved.items() if state in variables["stateNames"]]
                document = {"data": {"issues": page(rows)}}
            elif states:
                assert after is None and all(value.startswith("fixture-") for value in variables["issueIds"])
                if control["ids_fault"]:
                    document = {"errors": [{"message": "PRIVATE-ERROR-FROM-STATE-READ"}]}
                else:
                    defaults = {"ACTIVE": "In Progress", "CLOSED": "Done"}
                    rows = [
                        {"id": item, "state": {"name": control["states"].get(
                            name, "Done" if name in control["done"] else defaults.get(name, "Todo"))},
                         "project": {"slugId": "test-project"}}
                        for item in variables["issueIds"] for name in [item.removeprefix("fixture-")]
                    ]
                    document = {"data": {"issues": page(rows)}}
            elif relation:
                assert variables["first"] == 50
                if variables["issueId"] == "fixture-ACTIVE":
                    assert after == "rel-next"
                    blockers = page([blocks("ACTIVE-BLOCKER", "Todo")])
                else:
                    assert variables["issueId"] == "fixture-HOLD" and after in {"rel-next", "rel-last"}
                    if control["mode"] == "repeat-relation":
                        blockers = page([], after)
                    elif control["mode"] == "malformed-relation":
                        blockers = {"nodes": [], "pageInfo": {"hasNextPage": "PRIVATE-MALFORMED"}}
                    elif after == "rel-next":
                        blockers = page([blocks("WAITING", " Resolved ", "sourceIssue")], "rel-last")
                    else:
                        blockers = page([blocks("LAST", {"name": " Done "}, "relatedIssue"), {"type": "blocks"}])
                document = {"data": {"issue": {"inverseRelations": blockers}}}
            elif after is None:
                assert "description" in query and "branchName url" in query
                assert "labels { nodes { name } }" in query and "createdAt updatedAt" in query
                assert variables == {"projectSlug": "test-project", "stateNames": ["Todo", "In Progress", "Done"],
                                     "first": 50, "relationFirst": 50, "after": None}
                held = issue("HOLD", 1, blockers=page([blocks("OPEN", {"name": " Todo "}),
                             {"type": "related", "issue": {"id": "PRIVATE-NON-BLOCKER"}}], "rel-next"),
                             description='  PRIVATE-ISSUE-TEXT "λ"  ', branchName=" private/topic ",
                             url=" https://linear.invalid/PRIVATE-ISSUE ", updatedAt="2026-03-02T01:00:00+01:00",
                             labels={"nodes": [{"name": " Bug "}, {"name": "BUG"}, {"name": " ÉQUIPE "},
                                               {"name": "  "}, {"name": False}, {}]})
                rows = [issue("LATER", "4"), held, {"id": "invalid"}]
                document = {"data": {"issues": page(rows, "issue-next")}}
            else:
                assert after == "issue-next"
                cursor = after if control["mode"] == "repeat-issue" else None
                rows = [issue("FIRST", 1), issue("CLOSED", 1, state="Done"),
                        issue("ACTIVE", 2, state="In Progress", blockers=page([], "rel-next"), updatedAt="bad date")]
                document = {"data": {"issues": page(rows, cursor)}}
            issues = document.get("data", {}).get("issues")
            if issues is not None and not terminal and not states:
                unavailable = control["done"] | control["omit"]
                issues["nodes"] = [row for row in issues["nodes"] if row.get("identifier") not in unavailable]
            payload = json.dumps(document).encode()
            self.send_response(status)
            if status == 302:
                self.send_header("Location", f"https://localhost:{self.server.server_port}/other")
            self.send_header("Content-Type", "application/json")
            self.send_header("Content-Length", str(len(payload)))
            self.end_headers()
            self.wfile.write(payload)

    trust = root / "trust"
    trust.mkdir()
    with tls_server(trust, Linear) as (port, sni):
        yield f"https://localhost:{port}/graphql", requests, control, sni


def verify(bundle, root):
    root.mkdir(exist_ok=True)
    project = root / "project"
    project.mkdir()
    definition = project / "WORKFLOW.md"
    env = environment(root)
    with fixture(root) as (endpoint, requests, control, sni):
        definition.write_text(workflow(endpoint))
        with packaged_server(bundle, root, env, use_fixture_exchange=True) as port:
            plan = lambda **kwargs: bridge(port, "orchestrator:linear-plan", OWNER, **kwargs)
            plan(status=422)
            create_threads(port, "linear-test")
            choose(port, Path(env["ANTIMATTER_FOLDER_EXCHANGE"]), "linear-test", project)
            bridge(port, "orchestrator:linear-plan", status=403)
            bridge(port, "orchestrator:linear-plan", OWNER, headers={"Origin": "https://outside.invalid"}, status=403)
            inspected = bridge(port, "orchestrator:workflow")
            assert inspected["ok"] and inspected["config"]["tracker"]["endpoint"] == endpoint
            assert TOKEN not in json.dumps(inspected) and not requests

            result = plan()
            assert result["endpoint"] == endpoint and result["path"] == str(definition)
            assert [row["identifier"] for row in result["candidates"]] == ["FIRST", "ACTIVE", "LATER"], result
            assert [row["identifier"] for row in result["blocked"]] == ["HOLD"], result
            assert all(set(row) == {"id", "identifier", "title", "state"}
                       for row in result["candidates"] + result["blocked"]), result
            assert result["invalidCount"] == 1 and result["promptChars"] == len(PREVIEW_PROMPT)
            assert TOKEN not in json.dumps(result) and "PRIVATE-" not in json.dumps(result)
            assert requests == READ_PAGES, requests
            assert sni == ["localhost"] * len(READ_PAGES)
            assert bridge(port, "orchestrator:snapshot")["running"] == []
            bridge(port, "orchestrator:start", status=403)

            count = len(requests)
            for url, token, prompt in ((endpoint + "?query=ignored", TOKEN, PREVIEW_PROMPT),
                (endpoint.replace("https:", "http:"), TOKEN, PREVIEW_PROMPT),
                (endpoint, "$LINEAR_API_KEY", PREVIEW_PROMPT), (endpoint, "$OTHER_APP_SECRET", PREVIEW_PROMPT),
                (endpoint, "bad\r\nheader", PREVIEW_PROMPT), (endpoint, TOKEN, "{{ issue.unknown }}")):
                definition.write_text(workflow(url, token, prompt))
                plan(status=422)
            assert len(requests) == count, requests

            definition.write_text(workflow(endpoint))
            for mode, runs in (("repeat-issue", 4), ("repeat-relation", 2), ("malformed-relation", 2),
                               ("redirect", 1), ("graphql-error", 1)):
                control["mode"] = mode
                start = len(requests)
                plan(status=422)
                assert len(requests) - start == runs, requests

            control["mode"] = "normal"
            control["mutate"] = lambda: definition.write_text(workflow(endpoint, prompt="changed during the read"))
            plan(status=422)
            assert plan()["promptChars"] == len("changed during the read")

        with packaged_server(bundle, root, env | {"ANTIMATTER_CA_FILE": ""}, use_fixture_exchange=True) as port:
            start = len(requests)
            bridge(port, "orchestrator:linear-plan", OWNER, status=422)
            assert len(requests) == start


def verify_prompt(root, compiler, interpreter, stdlib, web):
    root.mkdir()
    with fixture(root) as (endpoint, requests, control, sni):
        command = [interpreter, "--no-ai"]
        arguments = ["--", str(urlsplit(endpoint).port), root / "trust/root.pem"]
        for mode, options in (("text", []), ("binary", ["--emit-binary-nil"])):
            program = root / f"{mode}.nil"
            subprocess.run([compiler, "--quiet", "--no-bundle", *options, "-I", stdlib, "-I", web / "src",
                            "-I", ROOT / "backend", "-o", program, ROOT / "tests/orchestrator_linear_prompt.matrix"],
                           check=True, timeout=30)
            start = len(requests)
            completed = subprocess.run([*command, program, *arguments], timeout=15, capture_output=True, text=True)
            assert completed.returncode == 0, completed
            parsed = [json.loads(line) for line in completed.stdout.splitlines()]
            assert [item["identifier"] for item in parsed] == ["FIRST", "ACTIVE", "LATER", "HOLD"], parsed
            first, active, later, held = parsed
            assert first["branchName"] is None and first["labels"] == [] and first["blockedBy"] == []
            assert active["blockedBy"] == [{"id": "fixture-ACTIVE-BLOCKER", "identifier": "ACTIVE-BLOCKER", "state": "Todo"}]
            assert active["updatedAt"] is None and later["priority"] is None
            assert held == {
                "id": "fixture-HOLD", "identifier": "HOLD", "title": "Task HOLD", "priority": 1,
                "state": "Todo", "description": 'PRIVATE-ISSUE-TEXT "λ"', "branchName": "private/topic",
                "url": "https://linear.invalid/PRIVATE-ISSUE", "labels": ["bug", "équipe"],
                "createdAt": 1772409600000, "updatedAt": 1772409600000,
                "blockedBy": [
                    {"id": "fixture-OPEN", "identifier": "OPEN", "state": "Todo"},
                    {"id": "fixture-WAITING", "identifier": "WAITING", "state": "Resolved"},
                    {"id": "fixture-LAST", "identifier": "LAST", "state": "Done"},
                    {"id": None, "identifier": None, "state": None},
                ],
            }, held
            assert requests[start:] == READ_PAGES and sni[start:] == ["localhost"] * len(READ_PAGES)
            for failure, message in (("repeat-relation", "Linear repeated a blocker page cursor."),
                                     ("malformed-relation", "Linear returned an invalid issue or blocker page.")):
                control["mode"] = failure
                completed = subprocess.run([*command, program, *arguments], timeout=15,
                                           capture_output=True, text=True)
                assert completed.returncode == 1 and completed.stdout.strip() == message, completed
            control["mode"] = "normal"
    print("Text and binary NIL passed full private Linear prompt projection and malformed relation handling.")


if __name__ == "__main__":
    parser = ArgumentParser(description=__doc__)
    parser.add_argument("--package", type=Path, required=True)
    parser.add_argument("--compiler", type=Path)
    parser.add_argument("--interpreter", type=Path)
    parser.add_argument("--stdlib", type=Path)
    parser.add_argument("--web", type=Path)
    args = parser.parse_args()
    source = [args.compiler, args.interpreter, args.stdlib, args.web]
    if any(source) and not all(source):
        parser.error("Supply all four NIL compiler, interpreter, stdlib, and Web paths to test the private prompt fields.")
    with TemporaryDirectory(prefix="antimatter-linear-preview-") as temporary:
        verify(args.package.resolve(strict=True), Path(temporary))
        if all(source):
            verify_prompt(Path(temporary) / "prompt", *(path.resolve(strict=True) for path in source))
    print("Linear issue and blocker pagination, sorting, credential scope, TLS, and changed-workflow handling passed.")
