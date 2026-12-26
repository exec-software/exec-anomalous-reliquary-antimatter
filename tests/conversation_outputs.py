#!/usr/bin/env python3
"""Verify native conversation output publication, scope, Code opens, and folder reveals."""

import argparse
import json
from pathlib import Path
import stat
import subprocess
import tempfile

from desktop_window_actions import until
from elf_package import DEFAULT_PACKAGE, bridge, packaged_server, private_env
from local_chat import MODEL, add_source
from memory_tools import Turn, call, provider, tool_results
from movie_media import private_dir, put_private
from movie_workbench import OWNER
from workspace_bridge import create_threads


TEXT = "# Conversation output\n\nEditable fixture text.\n"


def configure_file_manager(env, root):
    fixture = root / "show-output-folder"
    fixture.write_text('#!/bin/sh\nprintf "%s\\n" "$@" >> "$OUTPUT_FIXTURE_RECEIPT"\n', encoding="utf-8")
    fixture.chmod(0o700)
    data = private_dir(Path(env["XDG_DATA_HOME"]) / "applications")
    (data / "outputs-fixture.desktop").write_text(
        '[Desktop Entry]\nType=Application\nName=Antimatter output fixture\n'
        f'Exec="{fixture}" %f\nMimeType=inode/directory;\n',
        encoding="utf-8",
    )
    (Path(env["XDG_CONFIG_HOME"]) / "mimeapps.list").write_text(
        "[Default Applications]\ninode/directory=outputs-fixture.desktop;\n",
        encoding="utf-8",
    )
    receipt = root / "shown-folder"
    env.update({"OUTPUT_FIXTURE_RECEIPT": str(receipt), "GIO_USE_VFS": "local", "GIO_USE_PORTALS": "0",
                "XDG_CONFIG_DIRS": str(root / "unused-config"), "XDG_DATA_DIRS": "/usr/share"})
    chosen = subprocess.check_output(["/usr/bin/gio", "mime", "inode/directory"], env=env, text=True, timeout=5)
    assert "outputs-fixture.desktop" in chosen
    return receipt


def configure_text_editor(env, root):
    applications = Path(env["XDG_DATA_HOME"]) / "applications"
    receipt = root / "opened-original"
    fixture = root / "open-output-text"
    fixture.write_text('#!/bin/sh\nprintf "%s\\n" "$@" >> "$OUTPUT_TEXT_RECEIPT"\n', encoding="utf-8")
    fixture.chmod(0o700)
    (applications / "outputs-text-fixture.desktop").write_text(
        '[Desktop Entry]\nType=Application\nName=Antimatter output text fixture\n'
        f'Exec="{fixture}" %f\nMimeType=text/markdown;text/plain;\n',
        encoding="utf-8",
    )
    with (Path(env["XDG_CONFIG_HOME"]) / "mimeapps.list").open("a", encoding="utf-8") as defaults:
        defaults.write("text/markdown=outputs-text-fixture.desktop;\ntext/plain=outputs-text-fixture.desktop;\n")
    env["OUTPUT_TEXT_RECEIPT"] = str(receipt)
    return receipt


def verify(bundle, root):
    profile = private_dir(root / "profile")
    exchange = private_dir(root / "exchange")
    project = private_dir(root / "workspace")
    nested = private_dir(project / "nested folder")
    other = private_dir(root / "unrelated workspace")
    foreign = other / "report.md"
    foreign.write_text("UNRELATED CONTENT")
    executable = nested / "entry.sh"
    executable.write_text("synthetic non-command placeholder\n", encoding="utf-8")
    executable.chmod(0o700)
    put_private(exchange / "window-authority", OWNER.encode())
    env = private_env(root / "runtime") | {
        "ANTIMATTER_STATE_DIR": str(profile), "ANTIMATTER_FOLDER_EXCHANGE": str(exchange),
    }
    file_manager = configure_file_manager(env, root)
    plans = {
        "regular": [[call("regular", "write_file", path="report.md", content=TEXT)]],
        "executable": [[call("executable", "edit_file", path="nested folder/entry.sh",
                             old_string="placeholder", new_string="updated")]],
        "declined": [[call("declined", "write_file", path="blocked.txt", content="Do not save.")]],
        "empty": [[call("empty", "write_file", path="empty.txt", content="")]],
        "rewrite": [[call("rewrite", "write_file", path="report.md", content=TEXT + "Updated.\n")]],
    }

    def confirm(port, thread, folder):
        request = bridge(port, "workspace:begin-pick", thread)
        assert request["mode"] == "native"
        put_private(exchange / "folder-reply", json.dumps({"id": request["id"], "path": str(folder), "error": ""}).encode())
        assert bridge(port, "workspace:poll-pick", request["id"]) == {"done": True, "path": str(folder)}

    def open_output(port, path, receipt, *, thread="primary", owner=OWNER, status=200):
        return bridge(port, "outputs:open", owner, thread, str(path), receipt, status=status)

    def report(port, source, name, tool, approve=True):
        turn = Turn(port, source, name, owner=OWNER)
        awaiting = turn.approval(tool)
        assert "outputReceipt" not in awaiting
        assert turn.invoke("tools:approve", awaiting["approvalId"], approve)
        turn.finish()
        return turn.activities()[-1]

    with provider(plans) as (url, requests):
        with packaged_server(bundle, root, env, use_fixture_exchange=True) as port:
            create_threads(port, "primary", "other", "unconfirmed")
            confirm(port, "primary", project)
            confirm(port, "other", other)
            source = add_source(port, url, MODEL)
            written = report(port, source, "regular", "write_file")
            assert written["status"] == "done" and len(written["outputReceipt"]) == 48
            receipt = written["outputReceipt"]
            assert receipt not in tool_results(requests["regular"][-1])[0]["content"]
            assert not file_manager.exists()

            output = open_output(port, "report.md", receipt)
            assert output["kind"] == "editor" and output["path"] == "report.md"
            assert output["workspace"] == str(project)
            assert open_output(port, project / "report.md", receipt) == output
            file = bridge(port, "env:read", output["path"], output["workspace"], "primary", output["identity"])
            assert file["text"] == TEXT and file["revision"] == output["revision"] and not file["binary"]
            assert not file_manager.exists(), "A regular output was launched by the OS"

            for bad in ("", "1" * 48):
                open_output(port, "report.md", bad, status=422)
            open_output(port, "report.md", receipt, owner="a" * 48, status=403)
            open_output(port, "report.md", receipt, thread="other", status=422)
            open_output(port, foreign, receipt, status=422)
            open_output(port, "../unrelated workspace/report.md", receipt, status=422)
            open_output(port, "", receipt, status=422)
            open_output(port, "different.md", receipt, status=422)

            denied = report(port, source, "declined", "write_file", approve=False)
            assert denied["status"] == "denied" and "outputReceipt" not in denied
            assert not (project / "blocked.txt").exists()
            empty = report(port, source, "empty", "write_file")
            assert open_output(port, "empty.txt", empty["outputReceipt"])["kind"] == "editor"

            edited = report(port, source, "executable", "edit_file")
            assert edited["status"] == "done"
            executable_receipt = edited["outputReceipt"]
            assert stat.S_IMODE(executable.stat().st_mode) == 0o700
            assert open_output(port, "nested folder/entry.sh", executable_receipt) == {"kind": "revealed"}
            until(file_manager.exists, "The private file manager did not receive the verified containing directory")
            assert file_manager.read_text().splitlines() == [str(nested)]

            # A same-byte regular replacement has a different rooted revision.
            leaf = project / "report.md"
            leaf.rename(project / "original.md")
            leaf.write_text(TEXT, encoding="utf-8")
            open_output(port, "report.md", receipt, status=422)
            leaf.unlink()
            leaf.symlink_to(foreign)
            open_output(port, "report.md", receipt, status=422)
            leaf.unlink()
            rewritten = report(port, source, "rewrite", "write_file")
            assert rewritten["status"] == "done" and rewritten["outputReceipt"] != receipt
            open_output(port, "report.md", receipt, status=422)
            rewritten_receipt = rewritten["outputReceipt"]
            assert open_output(port, "report.md", rewritten_receipt)["kind"] == "editor"

            nested.rename(project / "formerly nested")
            nested.symlink_to(project / "formerly nested", target_is_directory=True)
            open_output(port, "nested folder/entry.sh", executable_receipt, status=422)
            assert file_manager.read_text().splitlines() == [str(nested)]
            assert len(list(profile.glob("chat-output-*.json"))) == 3
            assert all(stat.S_IMODE(path.stat().st_mode) == 0o600 for path in profile.glob("chat-output-*.json"))

        native = env | {"ANTIMATTER_TEXT_OPENER": str(bundle / "bin/nilwebview-open-text")}
        editor = configure_text_editor(native, root)
        with packaged_server(bundle, root, native, use_fixture_exchange=True) as port:
            assert open_output(port, "report.md", rewritten_receipt) == {"kind": "opened"}
            until(editor.exists, "The private editor did not receive the original output")
            assert editor.read_text(encoding="utf-8").splitlines() == [str(project / "report.md")]

        with packaged_server(bundle, root, env, use_fixture_exchange=True) as port:
            assert open_output(port, "report.md", rewritten_receipt)["kind"] == "editor"
            stored = bridge(port, "conversations:load")
            bridge(port, "conversations:save", stored | {"activeThreadId": "other"})
            open_output(port, "report.md", rewritten_receipt, status=422)
            open_output(port, "report.md", rewritten_receipt, thread="other", status=422)
            stored = bridge(port, "conversations:load")
            bridge(port, "conversations:save", stored | {"activeThreadId": "primary"})
            confirm(port, "primary", other)
            open_output(port, "report.md", rewritten_receipt, status=422)
            confirm(port, "primary", project)
            assert open_output(port, "report.md", rewritten_receipt)["kind"] == "editor"
            project.rename(root / "former workspace")
            project.mkdir()
            (project / "report.md").write_text(TEXT + "Updated.\n", encoding="utf-8")
            open_output(port, "report.md", rewritten_receipt, status=422)
            confirm(port, "primary", project)
            open_output(port, "report.md", rewritten_receipt, status=422)
    print("Packaged conversation outputs verified the original path, native text handler, Code fallback, folder-only reveal, and scope.")


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--package", type=Path, default=DEFAULT_PACKAGE)
    options = parser.parse_args()
    with tempfile.TemporaryDirectory(prefix="antimatter-conversation-outputs-") as directory:
        verify(options.package.resolve(strict=True), Path(directory))
