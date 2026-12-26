#!/usr/bin/env python3
"""Exercise LLDB's split launch/configuration ordering with a deterministic adapter."""

import argparse
import json
import os
from pathlib import Path
from shlex import quote
import sys
import tempfile

from elf_package import packaged_server, private_env
from project_debug import DebugSession
from project_workflow import make_workspace
from smoke import bridge, serve


def read_packet(stream):
    headers = {}
    while line := stream.readline():
        if line == b"\r\n":
            return json.loads(stream.read(int(headers[b"content-length"])))
        name, value = line.split(b":", 1)
        headers[name.lower()] = value.strip()
    return None


def fake_adapter():
    early_initialized = Path("early-initialized").exists()
    pause_manually = Path("pause-manually").exists()
    launch = None
    configured = False
    breakpoint_sent = False
    sequence = 0

    def send(packet):
        nonlocal sequence
        sequence += 1
        data = json.dumps({"seq": sequence, **packet}, separators=(",", ":")).encode("utf-8")
        sys.stdout.buffer.write(f"Content-Length: {len(data)}\r\n\r\n".encode() + data)
        sys.stdout.buffer.flush()

    def event(name, body=None):
        send({"type": "event", "event": name, "body": body or {}})

    def reply(request, body=None):
        send({"type": "response", "request_seq": request["seq"], "command": request["command"], "success": True,
              "body": body or {}})

    assert not sys.argv[2:], "LLDB DAP does not use nildebugger's --dap argument"
    while packet := read_packet(sys.stdin.buffer):
        command = packet["command"]
        args = packet["arguments"]
        if command == "initialize":
            assert args["adapterID"] == "lldb" and args["supportsRunInTerminalRequest"] is False, args
            if early_initialized:
                event("initialized")
            reply(packet, {"supportsConfigurationDoneRequest": True})
        elif command == "launch":
            assert args["cwd"] == str(Path.cwd()) and args["args"] == ["argument with spaces", "λ"], args
            assert args["console"] == "internalConsole" and args["stopOnEntry"] is False, args
            binary = Path(args["program"])
            assert binary.is_absolute() and binary.is_file() and os.access(binary, os.X_OK), args
            assert not binary.is_relative_to(Path.cwd()), args
            launch = packet
            if not early_initialized:
                event("initialized")
        elif command == "setBreakpoints":
            assert launch is not None and args["source"]["path"] == str(Path("main.cpp").absolute()), args
            breakpoint_sent = True
            reply(packet, {"breakpoints": [{"id": 14, "verified": False, "line": entry["line"]}
                                           for entry in args["breakpoints"]]})
        elif command == "configurationDone":
            assert launch is not None and (breakpoint_sent or pause_manually), packet
            configured = True
            if early_initialized:
                reply(packet)
                reply(launch)
            else:
                reply(launch)
                reply(packet)
            if not pause_manually:
                event("breakpoint", {"reason": "changed", "breakpoint": {"id": 14, "verified": True, "line": 2}})
                # Adapters may omit the stopped thread; the client must query it.
                event("stopped", {"reason": "breakpoint"})
        elif command == "threads":
            assert configured
            reply(packet, {"threads": [{"id": 73, "name": "main"}]})
        elif command == "stackTrace":
            assert args["threadId"] == 73, args
            reply(packet, {"stackFrames": [{"id": 0, "name": "main", "line": 2, "column": 5,
                                             "source": {"path": str(Path("main.cpp").absolute())}}]})
        elif command == "scopes":
            assert args["frameId"] == 0, args
            reply(packet, {"scopes": [{"variablesReference": 4, "name": "Locals", "expensive": False}]})
        elif command == "variables":
            assert args["variablesReference"] == 4, args
            reply(packet, {"variables": [{"name": "answer", "value": "42", "type": "int"}]})
        elif command == "evaluate":
            assert args["frameId"] == 0 and args["expression"] == "answer", args
            reply(packet, {"result": "42"})
        elif command == "pause":
            assert args["threadId"] == 73, args
            reply(packet)
            event("stopped", {"reason": "pause", "threadId": 73})
        elif command == "next":
            assert args["threadId"] == 73, args
            event("stopped", {"reason": "step", "threadId": 73})
            reply(packet)
        elif command == "continue":
            assert args["threadId"] == 73, args
            reply(packet)
            event("output", {"category": "stdout", "output": "native debugger λ\n"})
            event("exited", {"exitCode": 7})
            event("terminated")
        elif command == "disconnect":
            assert args["terminateDebuggee"] is True, args
            reply(packet)
            return
        else:
            raise AssertionError(packet)


class NativeSession(DebugSession):
    def __init__(self, port, workspace, breakpoints=()):
        root, thread, identity = workspace
        request = {"root": root, "source": "main.cpp", "action": "build", "profile": "release",
                   "args": ["argument with spaces", "λ"]}
        launched = bridge(port, "native-project:debug", request, list(breakpoints), thread, identity)
        self.port = port
        self.receipt = launched["receipt"]
        self.state = launched["state"]
        self.cursor = 0
        self.output = ""
        self.commands = {}
        self.done = False
        self.exit = None
        assert self.receipt and self.state["phase"] == "starting", launched


def verify_protocol(port, workspace, project):
    breakpoint = {"file": "main.cpp", "line": 2}
    session = NativeSession(port, workspace, [breakpoint, {"file": "ignored.matrix", "line": 1}])
    session.wait(lambda: session.state["phase"] == "paused", "deferred native launch")
    assert session.state["reason"] == "breakpoint", session.state
    assert session.state["resolved"] == [breakpoint], session.state
    assert session.state["frames"][0]["file"] == "main.cpp" and session.state["selectedFrameId"] == "0", session.state
    assert any(item["name"] == "answer" and item["value"] == "42" for item in session.state["variables"]), session.state
    assert session.command("evaluate", {"expression": "answer", "frameId": "0"})["value"] == "42"
    assert session.command("selectFrame", "0")["value"]["selectedFrameId"] == "0"
    session.command("next")
    session.wait(lambda: session.state["reason"] == "step", "native step event preceding its reply")
    session.command("continue")
    session.wait(lambda: session.done, "native adapter exit")
    assert session.exit == {"code": 7} and "native debugger λ" in session.output, (session.exit, session.output)

    (project / "early-initialized").touch()
    (project / "pause-manually").touch()
    session = NativeSession(port, workspace)
    session.wait(lambda: session.state["phase"] == "running", "initialized before launch acknowledgement")
    assert session.command("pause")["value"]["reason"] == "pause"
    session.stop()


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--package", type=Path, help="Test an extracted ELF bundle")
    options = parser.parse_args()
    with tempfile.TemporaryDirectory(prefix="antimatter-native-dap-") as temp:
        root = Path(temp)
        tools = root / "tools"
        tools.mkdir()
        adapter = tools / "lldb-dap"
        adapter.write_text(f"#!/bin/sh\nexec {quote(sys.executable)} {quote(str(Path(__file__).resolve()))} --adapter \"$@\"\n",
                           encoding="utf-8")
        adapter.chmod(0o755)
        project = root / "C++ workspace Ω"
        project.mkdir()
        (project / "CMakeLists.txt").write_text(
            "cmake_minimum_required(VERSION 3.16)\nproject(app LANGUAGES CXX)\nadd_executable(app main.cpp)\n", encoding="utf-8")
        (project / "main.cpp").write_text("int main() {\n    return 7;\n}\n", encoding="utf-8")
        runtime = private_env(root / "runtime")
        overrides = {"PATH": str(tools) + os.pathsep + runtime["PATH"], "NIL_SDK_PATH": "",
                     "ANTIMATTER_STATE_DIR": str(root / "profile")}
        host = packaged_server(options.package.resolve(), root, runtime | overrides) if options.package else serve(root / "profile", overrides)
        with host as port:
            scope = make_workspace(port, project)
            verify_protocol(port, scope, project)
    print("Native DAP verified deferred launch, breakpoint configuration, real thread/frame identities, stepping, variables, and shutdown.")


if __name__ == "__main__":
    if sys.argv[1:2] == ["--adapter"]:
        fake_adapter()
    else:
        main()
