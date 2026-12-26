#!/usr/bin/env python3
"""Exercise bounded private Linear terminal and active-ID responses over fixture TLS."""

from argparse import ArgumentParser
from http.server import BaseHTTPRequestHandler
import json
from pathlib import Path
import subprocess
from tempfile import TemporaryDirectory
from threading import Event

from hosted_chat import tls_server
from orchestrator_linear_preview import TOKEN, page

ROOT = Path(__file__).resolve().parents[1]
PROJECT = "fixture-project"


def row(issue_id, state, project=PROJECT):
    return {"id": issue_id, "state": {"name": state}, "project": {"slugId": project}}


def terminal(issue_id, state="Done", project=PROJECT):
    return row(issue_id, state, project) | {"identifier": f"T-{issue_id}", "title": "Fixture issue"}


def verify(args, artifact, root):
    observed = []
    controls = {"fault": ""}
    started = Event()
    release = Event()

    class Handler(BaseHTTPRequestHandler):
        protocol_version = "HTTP/1.1"

        def log_message(self, *_arguments):
            pass

        def do_POST(self):
            assert self.path == "/graphql" and self.headers.get("Authorization") == TOKEN
            wire = json.loads(self.rfile.read(int(self.headers["Content-Length"])))
            query, variables = wire["query"], wire["variables"]
            scope = "terminal" if "query SymphonyTerminalIssues(" in query else "ids"
            assert "project: { slugId: { eq: $projectSlug } }" in query and variables["projectSlug"] == PROJECT
            assert "project { slugId }" in query and "mutation" not in query
            observed.append((scope, variables))
            after = variables["after"]
            fault = controls["fault"]
            if scope == "terminal":
                assert "state: { name: { in: $stateNames } }" in query and variables["stateNames"] == ["Done", "Resolved"]
                assert variables["first"] == 50
                if after is None:
                    records = page([terminal("a")], "cursor")
                else:
                    assert after == "cursor"
                    records = page([terminal("b", "Resolved")])
            else:
                ids = variables["issueIds"]
                assert "id: { in: $issueIds }" in query and variables["first"] == len(ids)
                assert ids == [f"id-{number}" for number in (range(50) if len(ids) == 50 else range(50, 52))]
                if after is None:
                    records = page([row(ids[0], "Todo")], "cursor")
                else:
                    assert after == "cursor"
                    records = page([row(ids[-1], "Resolved")])

            status = 200
            if fault == "wrong-project" and after:
                records = page([terminal("foreign", project="PRIVATE-FOREIGN-PROJECT")])
            if fault == "wrong-batch" and after is None:
                records = page([row("id-50", "PRIVATE-UNREQUESTED-ROW")])
            if fault == "repeat" and after:
                records = page([], after)
            if fault == "active-terminal":
                records = page([terminal("active", state="Todo")])
            if fault == "duplicate" and after:
                records = page([terminal("a")])
            if fault == "bad-page":
                records = {"nodes": [], "pageInfo": {"hasNextPage": "PRIVATE-INVALID"}}
            if fault == "redirect":
                status = 302
            if fault == "hold":
                started.set()
                assert release.wait(8)
            response = {"data": {"issues": records}}
            if fault == "graphql-error":
                response = {"errors": [{"message": "PRIVATE-UPSTREAM-CREDENTIALS"}]}
            packet = json.dumps(response).encode()
            self.send_response(status)
            self.send_header("Content-Type", "application/json")
            self.send_header("Content-Length", str(len(packet)))
            if status == 302:
                self.send_header("Location", "/redirect")
            try:
                self.end_headers()
                self.wfile.write(packet)
            except OSError:
                if fault != "hold":
                    raise

    with tls_server(root, Handler) as (port, sni):
        def invoke(mode, *, trust=None, control=""):
            return [args.interpreter, "--no-ai", artifact, "--", str(port), trust or root / "root.pem", mode, control]

        def run(mode, fault="", *, exc=0, trust=None):
            controls["fault"] = fault
            start = len(observed)
            result = subprocess.run(invoke(mode, trust=trust), capture_output=True, text=True, timeout=12)
            assert result.returncode == exc and not result.stderr, result
            assert TOKEN not in result.stdout and "PRIVATE-" not in result.stdout, result.stdout
            return result.stdout.splitlines(), observed[start:]

        values, pages = run("terminal")
        assert [json.loads(value)["state"] for value in values] == ["Done", "Resolved"], values
        assert [arguments["after"] for _, arguments in pages] == [None, "cursor"]
        values, pages = run("ids")
        assert values == ["id-0|Todo", "id-49|Resolved", "id-50|Todo", "id-51|Resolved"], values
        assert [arguments["after"] for _, arguments in pages] == [None, "cursor", None, "cursor"]
        assert run("empty") == ([], [])

        invalid = "Linear returned invalid reconciliation records."
        for mode, fault, error, requests in (
            ("terminal", "wrong-project", invalid, 2),
            ("ids", "wrong-batch", invalid, 1),
            ("terminal", "active-terminal", invalid, 1),
            ("terminal", "duplicate", invalid, 2),
            ("terminal", "repeat", "Linear repeated a reconciliation page cursor.", 2),
            ("ids", "bad-page", "Linear returned an invalid issue or blocker page.", 1),
            ("terminal", "redirect", "Linear returned HTTP 302.", 1),
            ("ids", "graphql-error", "Linear rejected the issue query.", 1),
        ):
            lines, pages = run(mode, fault, exc=1)
            assert len(lines) == 1 and lines[0].startswith(error) and len(pages) == requests, (lines, pages)
        assert run("terminal", exc=1, trust=root / "unavailable.pem")[1] == []
        assert set(sni) == {"localhost"}

        controls["fault"] = "hold"
        stop = root / "stop"
        with subprocess.Popen(invoke("terminal", control=stop), stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True) as child:
            try:
                assert started.wait(6)
                stop.touch()
                out, err = child.communicate(timeout=8)
                assert child.returncode == 0 and not err and out.strip() == "cancelled", (out, err)
            finally:
                release.set()
                if child.poll() is None:
                    child.kill()


if __name__ == "__main__":
    parser = ArgumentParser(description=__doc__)
    for tool in ("compiler", "interpreter", "stdlib", "web"):
        parser.add_argument("--" + tool, required=True, type=lambda item: Path(item).resolve(strict=True))
    args = parser.parse_args()
    with TemporaryDirectory(prefix="antimatter-linear-reconciliation-") as temporary:
        root = Path(temporary)
        for encoding, flags in (("text", []), ("binary", ["--emit-binary-nil"])):
            artifact = root / (encoding + ".nil")
            subprocess.run([args.compiler, "--quiet", "--no-bundle", *flags, "-I", args.stdlib, "-I", args.web / "src",
                            "-I", ROOT / "backend", "-o", artifact, ROOT / "tests/orchestrator_linear_reconciliation.matrix"],
                           check=True, timeout=30)
            scratch = root / encoding
            scratch.mkdir()
            verify(args, artifact, scratch)
    print("Linear reconciliation verified terminal pagination, disjoint ID batches, TLS, cancellation, and adverse records.")
