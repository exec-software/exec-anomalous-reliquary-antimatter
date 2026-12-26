#!/usr/bin/env python3
"""Exercise the Linux external terminal bridge with private launchers only."""

from argparse import ArgumentParser
import json
import os
from pathlib import Path
import shutil
import sys
import tempfile
import time

from elf_package import packaged_server, private_env
from project_workflow import make_workspace
from smoke import ROOT, bridge, request, serve


def fixture(path, source):
    path.write_text(f"#!{sys.executable}\n" + source, encoding="utf-8")
    path.chmod(0o700)


def wait_for(path):
    deadline = time.monotonic() + 3
    while not path.exists() and time.monotonic() < deadline:
        time.sleep(0.02)
    assert path.exists(), path


def finish(port, receipt, *, status=200):
    deadline = time.monotonic() + 3
    while time.monotonic() < deadline:
        code, raw = request(port, "POST", "/api/bridge", {
            "Origin": f"http://127.0.0.1:{port}",
            "Content-Type": "application/json",
        }, json.dumps({"channel": "terminal:openExternal-poll", "args": [receipt]}))
        payload = json.loads(raw)
        if code == 200 and payload["result"] == {"done": False}:
            time.sleep(0.025)
            continue
        assert code == status, payload
        if status == 200:
            assert payload == {"ok": True, "result": {"done": True}}, payload
        else:
            return payload["error"]
        return
    raise AssertionError("External terminal startup did not finish")


def main():
    parser = ArgumentParser(description=__doc__)
    parser.add_argument("--package", type=Path, help="Run the relocated ELF launcher")
    package = parser.parse_args().package
    with tempfile.TemporaryDirectory(prefix="antimatter-external-terminal-") as temp:
        scratch = Path(temp).resolve()
        workspace = scratch / "project λ ; $(literal) 'quote'"
        workspace.mkdir()
        untouched = scratch / "unconfirmed"
        untouched.mkdir()
        tools = scratch / "tools"
        tools.mkdir(mode=0o700)
        relative = scratch / "relative-tools"
        relative.mkdir(mode=0o700)
        for utility in ("basename", "dirname", "grep", "mkdir", "mktemp", "rm", "sleep"):
            (tools / utility).symlink_to(shutil.which(utility, path="/usr/bin:/bin"))
        state = scratch / "profile"
        server_cwd = scratch if package else ROOT
        variables = private_env(scratch) | {
            "PATH": f"{os.path.relpath(relative, server_cwd)}:{tools}",
            "ELECTRON_RUN_AS_NODE": "fixture",
            "ELECTRON_OVERRIDE_FIXTURE": "fixture",
            "CODEX_EXTERNAL_FIXTURE": "fixture",
            "ANTIMATTER_EXTERNAL_FIXTURE": "retained",
        }
        if package:
            server = packaged_server(package.resolve(), server_cwd, variables | {
                "ANTIMATTER_STATE_DIR": str(state),
            })
        else:
            server = serve(state, variables)
        fixture(relative / "gnome-terminal",
                "from pathlib import Path\nPath('incorrect-relative-launch').touch()\n")
        fixture(tools / "gnome-terminal",
                "from pathlib import Path\nPath('gnome-attempt').touch()\nraise SystemExit(7)\n")
        fixture(tools / "konsole",
                "import json, os, sys, time\nfrom pathlib import Path\n"
                "record = dict(argv=sys.argv[1:], cwd=os.getcwd(), "
                "session=os.getsid(0) == os.getpid(), "
                "environment={k: os.environ.get(k) for k in ("
                "'ELECTRON_RUN_AS_NODE', 'ELECTRON_OVERRIDE_FIXTURE', 'CODEX_EXTERNAL_FIXTURE', "
                "'ANTIMATTER_EXTERNAL_FIXTURE')})\n"
                "Path('konsole-record').write_text(json.dumps(record))\n"
                "deadline = time.monotonic() + 12\n"
                "while not Path('release-terminal').exists() and time.monotonic() < deadline:\n"
                "    time.sleep(0.02)\n"
                "if Path('release-terminal').exists(): Path('terminal-lived').touch()\n")
        release = workspace / "release-terminal"
        try:
            with server as port:
                make_workspace(port, workspace)
                bridge(port, "terminal:openExternal", str(untouched), status=422)
                bridge(port, "terminal:openExternal", "relative", status=422)
                bridge(port, "terminal:openExternal", str(workspace) + "\n", status=422)
                bridge(port, "terminal:openExternal", str(workspace), "extra", status=400)
                bridge(port, "terminal:openExternal-poll", "missing-receipt", status=422)
                assert not list(untouched.iterdir())

                receipt = bridge(port, "terminal:openExternal", str(workspace))["receipt"]
                finish(port, receipt)
                assert bridge(port, "terminal:openExternal-poll", receipt) == {"done": True}
                assert (workspace / "gnome-attempt").is_file()
                assert not (workspace / "incorrect-relative-launch").exists()
                assert json.loads((workspace / "konsole-record").read_text()) == {
                    "argv": ["--workdir", str(workspace)], "cwd": str(workspace), "session": True,
                    "environment": {
                        "ELECTRON_RUN_AS_NODE": None, "ELECTRON_OVERRIDE_FIXTURE": None,
                        "CODEX_EXTERNAL_FIXTURE": None, "ANTIMATTER_EXTERNAL_FIXTURE": "retained",
                    },
                }

                replaced = scratch / "replacement target"
                retired = scratch / "original target"
                replaced.mkdir()
                make_workspace(port, replaced)
                receipt = bridge(port, "terminal:openExternal", str(replaced))["receipt"]
                replaced.rename(retired)
                replaced.mkdir()
                wait_for(retired / "gnome-attempt")
                assert "changed" in finish(port, receipt, status=422)
                bridge(port, "terminal:openExternal", str(replaced), status=422)
                assert not list(replaced.iterdir()) and not (retired / "konsole-record").exists()

                (tools / "gnome-terminal").unlink()
                (tools / "konsole").unlink()
                bridge(port, "terminal:openExternal", str(workspace), status=422)
                fixture(tools / "xterm",
                        "import json, os, sys\nfrom pathlib import Path\n"
                        "Path('xterm-record').write_text(json.dumps([os.getcwd(), sys.argv[1:]]))\n")
                finish(port, bridge(port, "terminal:openExternal", str(workspace))["receipt"])
                assert json.loads((workspace / "xterm-record").read_text()) == [str(workspace), []]

            assert not (workspace / "terminal-lived").exists()
            release.touch()
            wait_for(workspace / "terminal-lived")
        finally:
            release.touch()
    print("Linux external terminal scope, fallback, environment and independent lifetime passed.")


if __name__ == "__main__":
    main()
