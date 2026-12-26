"""Exercise Remote pairing and device credentials offline with disposable TLS identities."""
from argparse import ArgumentParser
import os
from pathlib import Path
import subprocess
import sys
from tempfile import TemporaryDirectory

from elf_package import private_env
from keyring import keyring_daemon

ROOT = Path(__file__).resolve().parents[1]
FIXTURES = {
    "remote_pairing_offers": {"tls.json"},
    "remote_devices": {"tls.json", "pairing.json"},
}


def verify(sdk, stdlib, workspace):
    assert Path(os.environ["XDG_DATA_HOME"]).is_relative_to(workspace)
    with keyring_daemon():
        for fixture, expected_files in FIXTURES.items():
            source = ROOT / "tests/fixtures" / f"{fixture}.matrix"
            for mode, options in (("text", []), ("binary", ["--emit-binary-nil"])):
                case = f"{fixture}-{mode}"
                artifact = workspace / f"{case}.nil"
                profile = workspace / case
                profile.mkdir(mode=0o700)
                subprocess.run([sdk / "bin/nilcompiler", "--quiet", "--no-bundle", *options,
                                "-I", stdlib, "-I", ROOT / "backend", "-o", artifact, source], check=True, timeout=30)
                result = subprocess.run([sdk / "bin/nilinterpreter", "--no-ai", artifact, "--", profile],
                                        capture_output=True, timeout=15)
                # The fixture handles bearer material only in memory. Never echo process output.
                assert not result.stdout and not result.stderr, f"The {case} fixture produced unexpected output"
                assert result.returncode == 0, (case, result.returncode)
                assert {path.name for path in (profile / "remote").iterdir()} == expected_files
                assert all(path.stat().st_mode & 0o777 == 0o600 for path in (profile / "remote").iterdir())


def main():
    parser = ArgumentParser(description=__doc__)
    parser.add_argument("--sdk", type=Path, default=ROOT / "build/nil-sdk")
    parser.add_argument("--stdlib", type=Path, default=ROOT / "build/deps/nil/nilstd/src")
    parser.add_argument("--isolated", type=Path)
    args = parser.parse_args()
    sdk, stdlib = args.sdk.resolve(), args.stdlib.resolve()
    if args.isolated:
        verify(sdk, stdlib, args.isolated)
        return
    with TemporaryDirectory(prefix="antimatter-pairing-offers-") as temporary:
        workspace = Path(temporary)
        subprocess.run(["dbus-run-session", "--", sys.executable, str(Path(__file__).resolve()), "--sdk", sdk,
                        "--stdlib", stdlib, "--isolated", workspace], env=private_env(workspace / "environment"),
                       check=True, timeout=90)
    print("Offline Remote offers, durable device credentials, access checks, reopen, revocation and tamper rejection passed.")


if __name__ == "__main__":
    main()
