"""Verify Code's user-directed local command PTY with private workspaces."""

import argparse
from pathlib import Path
import shutil
from tempfile import TemporaryDirectory

from desktop_window_actions import reject
from elf_package import bridge, packaged_server, private_env
from image_preview import choose
from movie_media import private_dir, put_private
from movie_workbench import OWNER
from project_run import Run
from workspace_bridge import create_threads


def verify(bundle, root):
    profile = private_dir(root / "profile")
    exchange = private_dir(root / "exchange")
    put_private(exchange / "window-authority", OWNER.encode())
    environment = private_env(root / "runtime") | {
        "ANTIMATTER_STATE_DIR": str(profile),
        "ANTIMATTER_FOLDER_EXCHANGE": str(exchange),
    }
    work = private_dir(root / "workspace λ")
    other = private_dir(root / "unrelated workspace")
    fixture = work / "fixture runner"
    shutil.copy2("/usr/bin/printf", fixture)
    (work / "linked-runner").symlink_to("/usr/bin/printf")
    dimensions = {"columns": 95, "rows": 29}

    with packaged_server(bundle, root, environment, use_fixture_exchange=True) as port:
        assert bridge(port, "ny:status")["canRunCommand"]
        create_threads(port, "primary", "other", "unconfirmed")
        choose(port, exchange, "primary", work)
        choose(port, exchange, "other", other)
        scope = (str(work), "primary", bridge(port, "env:open", None, "primary")["identity"])

        def manual(command, label="Local Code fixture", *, status=200):
            result = bridge(port, "env:run", OWNER, command, label, *scope, dimensions, status=status)
            return Run(port, result) if status == 200 else None

        reject(port, "env:run", 403, "printf fixture", "forged")
        reject(port, "env:run", 403, "0" * 48, "printf fixture", "forged", *scope, dimensions)
        reject(port, "env:run", 422, OWNER, "pwd", "", str(work), "other", scope[2], dimensions)
        reject(port, "env:run", 422, OWNER, "pwd", "", str(work), "unconfirmed", scope[2], dimensions)
        reject(port, "env:run", 422, OWNER, "pwd", "", str(work), "primary", "wrong", dimensions)
        reject(port, "env:run", 400, OWNER, "pwd", "", *scope, {"columns": 0, "rows": 30})
        for invalid in ("", "printf 'unfinished", "nonexistent-fixture-command", "./linked-runner",
                        "printf first\nprintf second", "printf " + "x " * 129, "x" * 8193):
            manual(invalid, status=422)

        argv = '''printf '[%s]\\n' "two words λ" '$HOME' '|' '' "quoted \\"value\\""'''
        output = manual(argv)
        assert output.state["spec"]["cwd"] == str(work) and output.state["terminal"]
        assert output.state["spec"]["args"] == ["[%s]\\n", "two words λ", "$HOME", "|", "", 'quoted "value"']
        assert output.wait_for_exit()["code"] == 0
        assert output.stdout.replace("\r\n", "\n").splitlines() == ['[two words λ]', '[$HOME]', '[|]', '[]', '[quoted "value"]']

        relative = manual('"./fixture runner" "%s" "relative executable"')
        assert relative.state["spec"]["command"] == str(fixture)
        assert relative.wait_for_exit()["code"] == 0 and relative.stdout == "relative executable"
        cwd = manual("pwd")
        assert cwd.wait_for_exit()["code"] == 0 and cwd.stdout.strip() == str(work)

        interactive = manual("cat", "Interactive fixture")
        bridge(port, "nil-project:resize-terminal", interactive.receipt, 83, 26)
        bridge(port, "nil-project:write-terminal", interactive.receipt, "a terminal line 🧪\n".encode().hex())
        interactive.wait(lambda: interactive.stdout.count("a terminal line 🧪") == 2)
        manual("pwd", status=422)
        interactive.cancel()
        assert interactive.wait_for_exit()["signal"]
        after = manual("printf done")
        assert after.wait_for_exit()["code"] == 0 and after.stdout == "done"

        work.rename(root / "old-workspace")
        work.mkdir()
        manual("pwd", status=422)


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--package", type=Path, required=True)
    args = parser.parse_args()
    with TemporaryDirectory(prefix="antimatter-code-manual-run-") as temporary:
        verify(args.package.resolve(strict=True), Path(temporary))
    print("Native Code manual commands passed literal argv, workspace authorization, PTY input, Stop, and stale-root rejection.")
