#!/usr/bin/env python3
"""Remove only verified ELF releases and registrations in a disposable XDG home."""

from argparse import ArgumentParser
import fcntl
from pathlib import Path
import shutil
import subprocess
from tempfile import TemporaryDirectory

from desktop_window_actions import until
from elf_package import launch, private_env, request, require_port_closed, unused_port
from movie_media import private_dir, put_private


def verify(bundle, scratch):
    environment = private_env(scratch / "XDG room")
    data_home = Path(environment["XDG_DATA_HOME"])
    bin_home = private_dir(scratch / "bin path % $")
    environment["XDG_BIN_HOME"] = str(bin_home)
    command = bin_home / "antimatter-next"
    registration = data_home / "applications/co.antimatter.next.desktop"
    root = data_home / "antimatter-next-install"
    releases = root / "releases"
    current = root / "current"

    def run(*argv, expected=0):
        completed = subprocess.run(argv, cwd=scratch, env=environment, text=True, capture_output=True, timeout=55)
        assert completed.returncode == expected, (completed.stdout, completed.stderr)
        return completed

    run(bundle / "install", "--uninstall")
    assert not root.exists()
    run(bundle / "install")
    first = current.resolve(strict=True)
    first.chmod(0o755)  # Previous standalone releases were not made mode 0700.
    copied = scratch / "upgrade"
    shutil.copytree(bundle, copied)
    build_marker = copied / "licenses/fixture-release.txt"
    build_marker.write_text("second release\n")
    run(bundle / "install", "--bundle", copied)
    substituted = current.resolve(strict=True)
    build_marker.write_text("third release\n")
    run(bundle / "install", "--bundle", copied)
    active = current.resolve(strict=True)
    assert 3 == len({first, substituted, active})

    profile = private_dir(data_home / "antimatter-next")
    other_app = private_dir(data_home / "antimatter")
    preserved = {
        profile / "desktop.json": b'{"version":1,"windowStyle":"native"}',
        private_dir(profile / "models") / "fixture.gguf": b"synthetic model",
        private_dir(scratch / "workspace") / "notes.txt": b"private workspace",
        private_dir(other_app / "models") / "v55-model": b"v55 installation data",
        bin_home / "antimatter": b"v55 launcher",
        registration.with_name("co.antimatter.app.desktop"): b"v55 menu entry",
        private_dir(releases / "unrelated") / "notes.txt": b"unrelated release entry",
        substituted / "licenses/fixture-release.txt": b"locally modified, preserve this copy",
    }
    for name, content in preserved.items():
        put_private(name, content)
    linked = releases / ("0" * 64)
    linked.symlink_to(scratch / "workspace", target_is_directory=True)

    original_target = current.readlink()
    original_registration = registration.read_bytes()
    original_command = command.read_bytes()
    install_lock = root / ".install.lock"
    with install_lock.open("a") as lock:
        fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
        assert "in progress" in run(command, "--uninstall", expected=1).stderr
    assert current.readlink() == original_target and registration.read_bytes() == original_registration

    port = unused_port()
    with launch([command, "--serve"], scratch, environment | {"ANTIMATTER_PORT": str(port)}):
        until(lambda: request(port, "GET", "/")[0] == 200, "the installed server is running")
        with (root / ".launch.lock").open("a") as lease:
            try:
                fcntl.flock(lease, fcntl.LOCK_EX | fcntl.LOCK_NB)
            except BlockingIOError:
                pass
            else:
                raise AssertionError("The managed launcher did not retain its shared launch lock.")
        assert "before uninstalling" in run(command, "--uninstall", expected=1).stderr
        assert current.resolve(strict=True) == active and command.read_bytes() == original_command
    require_port_closed(port)

    port = unused_port()
    content = active / "share/antimatter"
    legacy_env = environment | {"ANTIMATTER_PORT": str(port), "ANTIMATTER_STATE_DIR": str(profile),
                                "ANTIMATTER_RENDERER_DIR": str(content / "renderer")}
    with launch([active / "bin/nilinterpreter", "--no-ai", content / "server.nil"], scratch, legacy_env):
        until(lambda: request(port, "GET", "/")[0] == 200, "the unmanaged legacy launcher process is running")
        assert "before uninstalling" in run(command, "--uninstall", expected=1).stderr
    require_port_closed(port)

    current.unlink()
    current.symlink_to(scratch / "workspace")
    assert "Another file occupies" in run(bundle / "install", "--uninstall", expected=1).stderr
    assert current.is_symlink() and current.resolve() == scratch / "workspace"
    current.unlink()
    current.symlink_to(original_target)

    active_marker = active / "licenses/fixture-release.txt"
    active_content = active_marker.read_bytes()
    active_marker.write_bytes(b"substituted active release")
    assert "active Antimatter Next release changed" in run(bundle / "install", "--uninstall", expected=1).stderr
    assert current.resolve(strict=True) == active and registration.read_bytes() == original_registration
    active_marker.write_bytes(active_content)

    changed_registration = original_registration + b"Comment=User-supplied replacement\n"
    registration.write_bytes(changed_registration)
    result = run(command, "--uninstall")
    assert "Keeping unverified release entry" in result.stderr
    assert not command.exists() and not current.is_symlink() and not first.exists() and not active.exists()
    assert registration.read_bytes() == changed_registration and linked.is_symlink()
    for name, content in preserved.items():
        assert name.read_bytes() == content

    run(bundle / "install")
    assert command.read_bytes() == original_command and registration.read_bytes() == original_registration
    assert current.resolve(strict=True).is_dir()
    changed_command = original_command + b"# User-supplied replacement\n"
    command.write_bytes(changed_command)
    # Entries installed by an older standalone bundle have no StartupWMClass.
    registration.write_bytes(original_registration.replace(b"StartupWMClass=co.antimatter.next\n", b""))
    run(bundle / "install", "--uninstall")
    assert command.read_bytes() == changed_command and not registration.exists() and not current.is_symlink()
    assert profile.is_dir() and linked.is_symlink() and substituted.is_dir()
    run(bundle / "install", "--uninstall")


if __name__ == "__main__":
    parser = ArgumentParser(description=__doc__)
    parser.add_argument("--package", type=Path, required=True)
    args = parser.parse_args()
    with TemporaryDirectory(prefix="antimatter-uninstall-") as temporary:
        verify(args.package.resolve(strict=True), Path(temporary))
    print("Verified per-user uninstall, live launch and install lock refusal, changed entry preservation, and reinstall.")
