#!/usr/bin/env python3
"""Exercise the SDK checks without a compiler, a renderer or a user profile."""

import os
from pathlib import Path
from shutil import rmtree
import subprocess
from tempfile import TemporaryDirectory


SCRIPTS = Path(__file__).resolve().parents[1] / "scripts"
NIL = {
    "io/file.ny": (
        "read_versioned_rooted_snapshot replace_verified_rooted_snapshot is_executable "
        "create_verified_rooted_tree create_verified_rooted_file probe_verified_rooted_path "
        "remove_verified_rooted_entry read_verified_rooted_snapshot_with_permissions "
        "read_regular_stream directory_names_bounded filesystem_space read_symbolic_link"
    ),
    "net/socket.ny": "resolve_async begin_tls listen_private_unix",
    "security/keyring.ny": "",
    "security/base64.ny": "decode_base64_bytes",
    "process/process.ny": "start_duplex_verified start_detached_verified start_background_verified",
    "text/string_utils.ny": "to_bytes prefix_utf16 decode_utf8",
    "datetime/std_time.ny": "format_utc_iso8601 parse_iso8601_timestamp",
    "nildata/nildata.ny": "array_items",
    "image/raster.ny": "inspect_png_jpeg",
}


def write(path, content="", executable=False):
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(content)
    if executable:
        path.chmod(0o700)


def check_djinn(root):
    # Run the real discovery script in a disposable sibling layout. The compiler
    # stand-in writes its location into the installed bundle for inspection.
    execute = root / "Antimatter Next/.execute"
    script = execute / "djinn/code/scripts/build.sh"
    write(script, (SCRIPTS.parent / ".execute/djinn/code/scripts/build.sh").read_text(), executable=True)
    current, legacy = root / "exec-nilf", root / "exec-nil-framework"

    def install(tree):
        names = ("directory_names", "directory_exists", "escape_text", "read_regular_bytes",
                 "from_bytes", "first_match", "capture_named", "run_wait")
        write(tree / "nilstd/src/apis.ny", "".join(f"pub fn {name}()\n" for name in names))
        write(tree / "build/bin/nilinterpreter", executable=True)
        write(tree / "build/bin/nilcompiler",
              '#!/bin/sh\nwhile [ "$#" -gt 1 ]; do shift; done\nprintf "%s" "$0" > "$1"\n',
              executable=True)

    def select(expected, *, flat=False, **env):
        bundle = execute / "djinn.an"
        bundle.unlink(missing_ok=True)
        result = subprocess.run([script], env=dict(PATH=os.environ["PATH"], **env),
                                capture_output=True, text=True, timeout=10)
        if expected is None:
            assert result.returncode == 2 and not bundle.exists(), result
        else:
            assert result.returncode == 0, result
            assert Path(bundle.read_text()).resolve() == expected / ("nilcompiler" if flat else "build/bin/nilcompiler")

    install(current)
    select(current)
    install(legacy)
    select(legacy)
    select(current, DJINN_SDK=str(current))
    select(None, DJINN_SDK=str(root / "missing"))
    (legacy / "nilstd/src/apis.ny").unlink()
    select(current)

    write(current / "VERSION", "1.2.3\n")
    packages = current / ".execute/djinn-void/packages"
    for release in ("nilf-v2.0.0", "nil-framework-v1.2.3", "nilf-v1.2.3"):
        package = packages / release
        write(package / "nilcompiler", (current / "build/bin/nilcompiler").read_text(), executable=True)
        write(package / "nilinterpreter", executable=True)
        write(package / "nilstd/prelude.ny", (current / "nilstd/src/apis.ny").read_text())
        if release == "nilf-v2.0.0":
            select(current)
        else:
            select(package, flat=True)
    # Without its own runtime, the compiler would silently try PATH.
    (packages / "nilf-v1.2.3/nilinterpreter").unlink()
    select(packages / "nil-framework-v1.2.3", flat=True)
    (packages / "nil-framework-v1.2.3/nilinterpreter").chmod(0o600)
    select(current)
    select(None, DJINN_SDK=str(packages / "nilf-v1.2.3"))
    write(packages / "nilf-v1.2.3/nilinterpreter", executable=True)
    write(current / "VERSION", "../unexpected")
    select(current)


def check(root):
    sdk, web, view = root / "NIL runtime", root / "Web", root / "WebView"
    std = sdk / "nilstd/src"
    for path, functions in NIL.items():
        write(std / path, "".join(f"pub fn {name}()\n" for name in functions.split()))
    for tool in ("nilcompiler", "nilinterpreter", "nilbuild"):
        write(sdk / "bin" / tool, "#!/bin/sh\nexit 99\n", executable=True)
    write(sdk / "LICENSE")
    http = web / "src/nilweb/http"
    write(http / "client.matrix", "".join(f"public start-https-client{suffix} receives host as text\n"
                                          for suffix in ("", "-bounded", "-at-addresses")))
    write(http / "response_framing.matrix")
    write(http / "sse.matrix")
    engine = web / "src/nilweb/server/engine.matrix"
    fixed = "public allow-large-post receives server as engine\n"
    segmented = "public allow-large-post-segment receives server as engine\n"
    write(engine, fixed + segmented)
    window = view / "src/nilwebview/window_control.matrix"
    write(window, "public set-minimum-window-size receives surface as Window\n")
    for module in ("folder", "preview", "tray"):
        write(view / f"src/nilwebview/{module}.matrix")
    write(view / "build/native/libnilwebview.so")
    write(view / "build/native/nilwebview-open-text", "#!/bin/sh\nexit 99\n", executable=True)
    env = dict(PATH=os.environ["PATH"], HOME=str(root), NIL_SDK=str(sdk),
               NIL_WEB_ROOT=str(web), NIL_WEBVIEW_ROOT=str(view))

    def run(script, *args, success=False):
        result = subprocess.run([SCRIPTS / script, *args], cwd=root, env=env,
                                capture_output=True, text=True, timeout=10)
        assert result.returncode == (0 if success else 1), result
        return result.stdout if success else result.stderr

    def check_notices(*expected):
        report = run("package-elf.sh", "--check-sdk", success=True)
        prefix = "NIL license source: "
        assert [line[len(prefix):] for line in report.splitlines() if line.startswith(prefix)] == [
            str(path) for path in expected
        ], report

    installed = [sdk / "LICENSE.Unicode", sdk / "LICENSE.qrcodegen"]
    legacy = [sdk / "third_party" / name / "LICENSE" for name in ("unicode", "qrcodegen")]
    current = [sdk / "nilcompiler" / path.relative_to(sdk) for path in legacy]
    for paths in (installed, legacy, current):
        for path in paths:
            write(path, path.name)
        check_notices(sdk / "LICENSE", *paths)
    rmtree(sdk / "nilcompiler")
    for path in legacy + installed:
        path.unlink()

    # The flat SDK convention and explicit source roots are also supported.
    for tool in (sdk / "bin").iterdir():
        tool.rename(sdk / tool.name)
    env["NIL_STD"] = str(std.parent)
    run("package-elf.sh", "--check-sdk", success=True)
    # A combined license in an installed SDK wins over unrelated parent files.
    write(root / "LICENSE", "parent")
    write(sdk / "LICENSE", "MIT\nUnicode\nQR\n")
    for item in list(std.iterdir()):
        item.rename(std.parent / item.name)
    std.rmdir()
    std = std.parent
    check_notices(sdk / "LICENSE")
    write(root / "override", "selected")
    env["NIL_LICENSE"] = str(root / "override")
    check_notices(root / "override")
    del env["NIL_LICENSE"]
    write(engine, fixed)
    assert "NIL_WEB_ROOT lacks allow-large-post-segment " in run("package-elf.sh", "--check-sdk")
    write(engine, fixed + segmented)
    write(window, "!!! public set-minimum-window-size receives surface as Window\n")
    assert "NIL_WEBVIEW_ROOT lacks set-minimum-window-size " in run("package-elf.sh", "--check-sdk")
    write(window, "public set-minimum-window-size receives surface as Window\n")
    (view / "src/nilwebview/tray.matrix").unlink()
    assert "NIL_WEBVIEW_ROOT" in run("package-elf.sh", "--check-sdk")

    # Prefix matches and comments must not satisfy missing declarations.
    io = std / "io/file.ny"
    write(io, io.read_text().replace("read_versioned_rooted_snapshot(", "read_versioned_rooted_snapshot_other("))
    write(engine, "!!! " + fixed + segmented)
    for script, args in (("serve.sh", []), ("package-elf.sh", ["--check-sdk"])):
        error = run(script, *args)
        assert "NIL_STD lacks read_versioned_rooted_snapshot " in error, error
        assert "NIL_WEB_ROOT lacks allow-large-post " in error, error
        assert ("NIL_WEBVIEW_ROOT" in error) == (script == "package-elf.sh"), error


if __name__ == "__main__":
    with TemporaryDirectory(prefix="antimatter-sdk-") as directory:
        check(Path(directory))
        check_djinn(Path(directory))
    print("SDK layouts, missing API diagnostics and browser isolation passed.")
