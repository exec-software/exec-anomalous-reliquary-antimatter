#!/usr/bin/env python3
"""Verify the exact Particle body cap across both fixed and variable POST paths."""

from argparse import ArgumentParser
import json
from pathlib import Path
from tempfile import TemporaryDirectory

from desktop_window_actions import until
from elf_package import packaged_server, private_env, request
from movie_media import private_dir, put_private
from movie_workbench import OWNER


LIMIT = 8 * 1024 * 1024


def check(bundle, root):
    profile = private_dir(root / "profile")
    session = private_dir(root / "session")
    put_private(session / "window-authority", OWNER.encode())
    env = private_env(root) | {
        "ANTIMATTER_STATE_DIR": str(profile), "ANTIMATTER_FOLDER_EXCHANGE": str(session),
        "ANTIMATTER_SESSION_DIR": str(session), "ANTIMATTER_RESTORE_REMOTE": "1",
    }
    with packaged_server(bundle, root, env, use_fixture_exchange=True, startup_timeout=90):
        descriptor = profile / "particle-history.json"
        connection = until(lambda: json.loads(descriptor.read_bytes()), "Particle discovery", 20)
        headers = {"Content-Type": "application/json", "Authorization": "Bearer " + connection["token"]}

        def send(path, payload, expected):
            code, raw = request(connection["port"], "POST", path, body=payload, headers=headers, timeout=100)
            assert code == expected, (path, code, expected)
            return json.loads(raw)

        # Both requests contain multibyte text. The limit counts UTF-8 bytes.
        path = "/v1/chats"
        for first in (True, False):
            turn = {"user": "☀", "assistant": "λ"}
            if first:
                turn["title"] = "Large fixture"
            else:
                turn["revision"] = 1
            encode = lambda: json.dumps(turn, ensure_ascii=False).encode()
            turn["assistant"] += "x" * (LIMIT - len(encode()))
            payload = encode()
            assert len(payload) == LIMIT
            send(path, payload + b" ", 413)
            saved = send(path, payload, 201 if first else 200)
            assert saved["revision"] == (1 if first else 2)
            if first:
                path = f"/v1/chats/{saved['id']}/turn"
        document = json.loads((profile / "conversations.json").read_bytes())
        thread, = document["threads"]
        messages = thread["messages"]
        assert thread["revision"] == 2 and len(messages) == 4
        assert messages[-1]["content"] == turn["assistant"]
        assert [msg["content"] for msg in messages[::2]] == ["☀", "☀"]


if __name__ == "__main__":
    parser = ArgumentParser(description=__doc__)
    parser.add_argument("--package", type=Path, required=True)
    args = parser.parse_args()
    if not __debug__:
        parser.error("Python assertions must be enabled")
    with TemporaryDirectory(prefix="particle-size-") as directory:
        check(args.package.resolve(strict=True), Path(directory))
    print("Both Particle routes accepted exactly 8 MiB and rejected the next byte without committing it.")
