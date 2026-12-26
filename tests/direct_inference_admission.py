#!/usr/bin/env python3
"""Verify stopped service readiness through a read-only private systemd fixture."""

from argparse import ArgumentParser
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
import socket
import subprocess
from tempfile import TemporaryDirectory

from desktop_window_actions import until
from elf_package import HOST, bridge, packaged_server, private_env, unused_port
from local_inference_units import add_source
from movie_media import private_dir, put_private
from runtime_profile_capture import MODEL, OWNER, ROOT, SOURCE, UNIT, fixture_bundle


MANAGER = r"""#!/bin/sh
set -eu
root='@ROOT@'
printf '%s\n' "$*" >> "$root/manager-trace"
[ "$1" = '--user' ]
case "$2" in
    list-unit-files)
        cat "$root/units"
        ;;
    show)
        if [ "$3" = '@UNIT@' ]; then
            : > "$root/verifying"
            while [ -e "$root/hold" ]; do sleep 0.03; done
        fi
        cat "$root/facts"
        ;;
    *)
        exit 90
        ;;
esac
"""


def verify(args, scratch):
    env = private_env(scratch)
    profile = private_dir(scratch / "profile")
    exchange = private_dir(scratch / "exchange")
    authority = exchange / "window-authority"
    put_private(authority, OWNER.encode())
    env |= {
        "ANTIMATTER_STATE_DIR": str(profile),
        "ANTIMATTER_FOLDER_EXCHANGE": str(exchange),
        "ANTIMATTER_BEHOLDD_PORT": str(unused_port()),
        "HF_HUB_CACHE": str(scratch / "synthetic-cache"),
    }
    unit_dir = Path(env["XDG_CONFIG_HOME"]) / "systemd/user"
    unit_dir.mkdir(parents=True, mode=0o700)
    fragment = unit_dir / UNIT
    weights = scratch / "fixture.gguf"
    weights.write_bytes(b"GGUF synthetic checkpoint")
    executable = scratch / "llama-server"
    subprocess.run(["cc", "-Wall", "-Wextra", "-Werror", "-o", executable,
                    ROOT / "tests/fixtures/runtime_profile_llama.c"], check=True, timeout=8)
    endpoint = unused_port()
    argv = [str(executable), "--host", HOST, "--port", str(endpoint), "--model", str(weights), "--alias", MODEL]
    unit_file = "[Service]\nExecStart=" + " ".join(argv) + "\n"
    fragment.write_text(unit_file)
    executable.chmod(0o700)
    fragment.chmod(0o644)
    weights.chmod(0o600)

    def facts(*, unit=UNIT, activity="inactive", substate="dead", reload="no", command=argv, pid=0):
        return "\n".join([
            f"Id={unit}", "LoadState=loaded", f"ActiveState={activity}", f"SubState={substate}", f"MainPID={pid}",
            f"FragmentPath={unit_dir / unit}", "DropInPaths=", f"NeedDaemonReload={reload}",
            f"ExecStart={{ path={executable} ; argv[]={' '.join(command)} ; ignore_errors=no ; start_time=[n/a] ; stop_time=[n/a] ; pid=0 ; code=(null) ; status=0/0 }}",
            "",
        ])

    unit_list = scratch / "units"
    manager_trace = scratch / "manager-trace"
    facts_file = scratch / "facts"
    verifying = scratch / "verifying"
    hold = scratch / "hold"
    unit_list.write_text(f"{UNIT} disabled enabled\n")
    facts_file.write_text(facts())
    bundle = fixture_bundle(args, scratch, fragment, MANAGER.replace("@UNIT@", UNIT).replace("@ROOT@", str(scratch)), root_overrides={
        "antimatter/direct_inference_admission.matrix": {"/proc": scratch / "absent-proc", "/sys/fs/cgroup": scratch / "absent-cgroups"},
    })

    with packaged_server(bundle, scratch, env, use_fixture_exchange=True) as port:
        add_source(port, endpoint)

        def readiness(owner=OWNER):
            reply = bridge(port, "providers:readiness", SOURCE, owner, timeout=12)
            assert reply["state"] in {"unreachable", "unknown"}, reply
            return reply.get("detail", "")

        def while_verifying(change, *, cancel=False):
            hold.touch()
            verifying.unlink(missing_ok=True)
            with ThreadPoolExecutor(max_workers=1) as worker:
                future = worker.submit(readiness)
                try:
                    until(verifying.is_file, "second manager observation", timeout=6)
                    assert bridge(port, "providers:list"), "the ordinary bridge stays responsive"
                    change()
                    if cancel:
                        return future.result(timeout=5)
                finally:
                    hold.unlink(missing_ok=True)
                return future.result(timeout=12)

        initial = bridge(port, "providers:readiness", SOURCE)
        assert initial["state"] == "unreachable" and "did not answer" in initial["detail"]
        bridge(port, "providers:readiness", SOURCE, "wrong-owner", status=403)
        assert not manager_trace.exists()
        message = readiness()
        assert "service is stopped" in message, (message, manager_trace.read_text() if manager_trace.exists() else "")
        calls = manager_trace.read_text().splitlines()
        assert len(calls) == 3 and calls[0].startswith("--user list-unit-files ")

        facts_file.write_text(facts(activity="failed", substate="failed"))
        assert "previously failed" in readiness()
        facts_file.write_text(facts(reload="yes"))
        assert "No stopped" in readiness()
        facts_file.write_text(facts(activity="active", substate="running", pid=123))
        assert "No stopped" in readiness()
        wrong_host = [*argv[:2], "0.0.0.0", *argv[3:]]
        facts_file.write_text(facts(command=wrong_host))
        assert "not a supported direct" in readiness()
        facts_file.write_text(facts())
        weights.chmod(0o666)
        assert "missing or unsafe" in readiness()
        weights.chmod(0o600)

        alias = "duplicate-llama.service"
        (unit_dir / alias).write_text(unit_file)
        unit_list.write_text(f"{UNIT} disabled enabled\n{alias} disabled enabled\n")
        facts_file.write_text(facts() + "\n" + facts(unit=alias))
        assert "More than one stopped" in readiness()
        unit_list.write_text(f"{UNIT} disabled enabled\n")
        facts_file.write_text(facts())

        assert "files changed" in while_verifying(lambda: fragment.write_text(unit_file + "# replacement\n"))
        fragment.write_text(unit_file)
        assert "files changed" in while_verifying(lambda: weights.write_bytes(b"GGUF replaced checkpoint"))
        assert "files changed" in while_verifying(lambda: executable.chmod(0o744))
        facts_file.write_text(facts())
        with socket.socket() as occupied:
            assert "already occupied" in while_verifying(lambda: occupied.bind((HOST, endpoint)))
        owner_replacement = "9" * 48
        assert while_verifying(lambda: put_private(authority, owner_replacement.encode()), cancel=True) == ""
        put_private(authority, OWNER.encode())

        def remove_source():
            assert bridge(port, "providers:delete", SOURCE)

        assert while_verifying(remove_source, cancel=True) == ""
        recorded = manager_trace.read_text().splitlines()
        assert all(line.startswith(("--user list-unit-files ", "--user show ")) for line in recorded)
        assert not (scratch / "http-requests").exists(), "no model requests or executable launch during admission"


if __name__ == "__main__":
    parser = ArgumentParser(description=__doc__)
    for option in ("--package", "--compiler", "--stdlib", "--web"):
        parser.add_argument(option, type=lambda path: Path(path).resolve(), required=True)
    options = parser.parse_args()
    with TemporaryDirectory(prefix="antimatter-direct-llama-check-") as temporary:
        verify(options, Path(temporary))
    print("Verified native-authorized stopped llama.cpp readiness, exact unit/file binding, port collision and owner revocation.")
