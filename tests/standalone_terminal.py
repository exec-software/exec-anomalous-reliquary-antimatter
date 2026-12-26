#!/usr/bin/env python3
"""Exercise the manual terminal bridge on the standalone Linux host."""

import argparse
import json
from pathlib import Path
from shlex import quote
import tempfile
import time

from elf_package import packaged_server, private_env
from project_run import verify_gone, wait_for_pid
from project_workflow import make_workspace
from smoke import bridge, request, serve


class Terminal:
    def __init__(self, port, cwd, cols=91, rows=27):
        self.port = port
        info = bridge(port, "terminal:create", {"cwd": cwd, "cols": cols, "rows": rows})
        assert info["kind"] == "shell" and info["exit"] is None, info
        assert (info["cols"], info["rows"]) == (cols, rows), info
        self.info = info
        self.id = info["id"]
        self.offset = 0
        self.output = ""
        self.exit = None

    def write(self, command):
        return bridge(self.port, "terminal:write", self.id, command.encode("utf-8").hex())

    def read(self):
        result = bridge(self.port, "terminal:read", self.id, self.offset)
        assert self.offset <= result["start"] <= result["next"], result
        self.offset = result["next"]
        self.output += result["data"]
        self.exit = result["exit"]
        return result

    def wait(self, predicate, description):
        deadline = time.monotonic() + 12
        while time.monotonic() < deadline:
            self.read()
            if predicate():
                return
            if self.exit:
                break
            time.sleep(0.025)
        raise AssertionError((description, self.exit, self.output[-2000:]))

    def text(self, content):
        self.wait(lambda: content in self.output, content)

    def stopped(self):
        self.wait(lambda: self.exit is not None, "shell exit")

    def kill(self):
        bridge(self.port, "terminal:kill", self.id)
        self.stopped()


def verify_permissions(port, outside):
    body = json.dumps({"channel": "terminal:create", "args": [{"cwd": None}]})
    headers = {"Origin": "https://example.invalid", "Content-Type": "application/json"}
    status, _ = request(port, "POST", "/api/bridge", headers, body)
    assert status == 403, status
    for folder in (str(outside), str(outside / ".."), "relative path"):
        bridge(port, "terminal:create", {"cwd": folder}, status=422)
    assert bridge(port, "terminal:list") == []
    bridge(port, "terminal:write", "unknown", "f0", status=422)


def verify_sessions(port, workspace, home, root):
    make_workspace(port, workspace)
    first = Terminal(port, str(workspace))
    second = Terminal(port, None)
    assert first.id != second.id and first.info["cwd"] == str(workspace), first.info
    assert second.info["cwd"] == str(home), second.info
    first.write("printf '\\nfirst-cwd=<%s>\\n' \"$PWD\"\r")
    first.text(f"first-cwd=<{workspace}>")
    second.write("printf '\\nsecond-cwd=<%s>\\n' \"$PWD\"\r")
    second.text(f"second-cwd=<{home}>")
    assert "second-cwd=" not in first.output and "first-cwd=" not in second.output

    bridge(port, "terminal:resize", first.id, 109, 37)
    first.write("printf '\\nsize=<%s>\\n' \"$(stty size)\"\r")
    first.text("size=<37 109>")
    first.write("printf '\\ninput-ready=<%s>\\n' yes; IFS= read -r response; printf '\\nreceived=<%s>\\n' \"$response\"\r")
    first.text("input-ready=<yes>")
    first.write("résumé λ 🧪\r")
    first.text("received=<résumé λ 🧪>")
    history = bridge(port, "terminal:read", first.id, 0)
    assert "résumé λ 🧪" in history["data"] and history["start"] == 0, history
    assert len(history["data"].encode("utf-8")) == history["next"], history

    second.write("exit 7\r")
    second.stopped()
    assert second.exit["code"] == 7, second.exit
    assert "second-cwd=" in bridge(port, "terminal:read", second.id, 0)["data"]
    sessions = {item["id"]: item for item in bridge(port, "terminal:list")}
    assert sessions[second.id]["exit"]["code"] == 7 and sessions[first.id]["exit"] is None, sessions

    marker = root / "large output finished"
    first.write("head -c 2000000 /dev/zero | tr '\\0' x; printf '\\nretained-tail-🧪\\n'; "
                f"touch {quote(str(marker))}\r")
    first.wait(marker.exists, "large output completion")
    first.text("retained-tail-🧪")
    oldest = bridge(port, "terminal:read", first.id, 0)
    assert oldest["start"] > 0 and oldest["next"] > oldest["start"] and oldest["exit"] is None, oldest
    first.write("printf '\\nusable after scrolling\\n'\r")
    first.text("usable after scrolling")

    child_marker = root / "shell child PID"
    first.write(f"sleep 120 & printf '%s' \"$!\" > {quote(str(child_marker))}; wait\r")
    child = wait_for_pid(child_marker)
    first.kill()
    verify_gone(child, "Child of a closed shell")


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--package", type=Path, help="Test an extracted ELF bundle")
    arguments = parser.parse_args()
    with tempfile.TemporaryDirectory(prefix="antimatter-shell-") as scratch:
        root = Path(scratch)
        workspace = root / "registered workspace Ω"
        outside = root / "unconfirmed workspace"
        unrelated = root / "launcher cwd"
        for folder in (workspace, outside, unrelated):
            folder.mkdir()
        env = private_env(root / "runtime") | {"SHELL": "/bin/bash"}
        overrides = env | {"ANTIMATTER_STATE_DIR": str(root / "profile")}
        if arguments.package:
            host = packaged_server(arguments.package.resolve(), unrelated, overrides)
        else:
            host = serve(root / "profile", {"HOME": env["HOME"], "SHELL": env["SHELL"], "LANG": env["LANG"]})
        marker = root / "shutdown shell PID"
        with host as port:
            verify_permissions(port, outside)
            verify_sessions(port, workspace, Path(env["HOME"]), root)
            lingering = Terminal(port, str(workspace))
            lingering.write(f"printf '%s' \"$$\" > {quote(str(marker))}\r")
            pid = wait_for_pid(marker)
        verify_gone(pid, "Shell after Antimatter shutdown")

    print("Standalone terminal verified workspace and Home shells, UTF-8, resize, rolling history, exit, and cleanup.")


if __name__ == "__main__":
    main()
