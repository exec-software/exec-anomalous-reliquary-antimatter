"""Check provider credentials against an isolated, real Linux Secret Service."""

import contextlib
import hashlib
import json
import os
from pathlib import Path
import secrets
import shutil
import subprocess
import sys
import tempfile
import time

from hosted_chat import KEY, ROTATED, add_hosted, hosted_fixture
from smoke import bridge, serve

NAMESPACE = "exec-antimatter-next"


@contextlib.contextmanager
def keyring_daemon():
    with subprocess.Popen(
        ["gnome-keyring-daemon", "--foreground", "--unlock", "--components=secrets"],
        stdin=subprocess.PIPE, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL,
    ) as daemon:
        try:
            daemon.stdin.write(secrets.token_hex(24).encode())
            daemon.stdin.close()
            for _ in range(50):
                response = subprocess.run([
                    "gdbus", "call", "--session", "--dest", "org.freedesktop.secrets",
                    "--object-path", "/org/freedesktop/secrets",
                    "--method", "org.freedesktop.Secret.Service.ReadAlias", "default",
                ], capture_output=True, timeout=2)
                if response.returncode == 0 and b"/collection/login" in response.stdout:
                    break
                time.sleep(0.1)
            else:
                raise AssertionError("The isolated default keyring did not start")
            yield
        finally:
            if daemon.poll() is None:
                daemon.terminate()
                daemon.wait(timeout=5)


def keyring_secret(account):
    completed = subprocess.run(
        ["secret-tool", "lookup", "application", NAMESPACE, "account", account],
        capture_output=True, timeout=2,
    )
    return completed.stdout.strip().decode()


def stored_account(profile, source):
    file = profile / "local-providers.json"
    stored = file.read_text(encoding="utf-8")
    assert KEY not in stored and ROTATED not in stored
    private = next(item for item in json.loads(stored)["sources"] if item["id"] == source["id"])
    reference = private["credentialRef"]
    assert isinstance(reference, str) and len(reference) == 32 and reference not in json.dumps(source)
    parts = [str(profile), source["id"], source["baseUrl"], source["protocol"], reference]
    return hashlib.sha256("\n".join(parts).encode()).hexdigest()


def await_removal(account):
    deadline = time.monotonic() + 8
    while time.monotonic() < deadline:
        if not keyring_secret(account):
            return
        time.sleep(0.1)
    raise AssertionError("A retired credential remained in the isolated keyring")


def verify(root):
    profile = root / "profile"
    with keyring_daemon(), hosted_fixture(root) as (endpoint, calls, _):
        url = f"https://localhost:{endpoint}/chat/v1"
        settings = {"ANTIMATTER_KEYRING": "auto", "ANTIMATTER_CA_FILE": str(root / "root.pem")}
        with serve(profile, settings) as app:
            assert bridge(app, "providers:storeInfo")["credentialStorage"] == "keyring"
            saved = add_hosted(app, url, "openai-chat", "keyring-fixture")
            assert saved["credentialStorage"] == "keyring"
            first_account = stored_account(profile, saved)
            assert keyring_secret(first_account) == KEY

        copied_profile = root / "copied-profile"
        copied_profile.mkdir(mode=0o700)
        shutil.copy2(profile / "local-providers.json", copied_profile / "local-providers.json")
        with serve(copied_profile, settings) as app:
            shared_source = bridge(app, "providers:list")[0]
            assert not shared_source["credentialConfigured"]
        assert keyring_secret(first_account) == KEY

        with serve(profile, settings) as app:
            loaded = bridge(app, "providers:list")[0]
            assert loaded["credentialConfigured"] and loaded["credentialStorage"] == "keyring"
            assert bridge(app, "providers:test", saved["id"])["ok"]
            assert calls[-1][1] == f"Bearer {KEY}"
            rotated = bridge(app, "providers:credential-replace", {"id": saved["id"], "apiKey": ROTATED})
            assert rotated["credentialConfigured"] and rotated["credentialStorage"] == "keyring"
            second_account = stored_account(profile, rotated)
            assert second_account != first_account and keyring_secret(second_account) == ROTATED
            await_removal(first_account)

        with serve(profile, settings) as app:
            assert bridge(app, "providers:list")[0]["credentialConfigured"]
            assert bridge(app, "providers:test", saved["id"])["ok"]
            assert calls[-1][1] == f"Bearer {ROTATED}"
            assert bridge(app, "providers:delete", saved["id"])
            assert bridge(app, "providers:list") == []
            await_removal(second_account)

        session_profile = root / "fallback-profile"
        settings["DBUS_SESSION_BUS_ADDRESS"] = "unix:path=" + str(root / "missing-bus")
        with serve(session_profile, settings) as app:
            assert bridge(app, "providers:storeInfo")["credentialStorage"] == "session"
            session = add_hosted(app, url, "openai-chat", "fallback-fixture")
            assert session["credentialConfigured"] and session["credentialStorage"] == "session"
            assert KEY not in (session_profile / "local-providers.json").read_text(encoding="utf-8")
        with serve(session_profile, settings) as app:
            current = bridge(app, "providers:list")[0]
            assert not current["credentialConfigured"] and current["credentialStorage"] == "session"
    print("OS keyring add, restart, rotation, deletion and unavailable-service fallback passed.")


def main():
    if len(sys.argv) == 3 and sys.argv[1] == "--isolated-session":
        root = Path(sys.argv[2])
        assert os.environ.get("ANTIMATTER_TEST_KEYRING_ROOT") == str(root)
        assert os.environ.get("XDG_RUNTIME_DIR") == str(root / "runtime")
        assert os.environ.get("XDG_DATA_HOME") == str(root / "data")
        verify(root)
        return
    with tempfile.TemporaryDirectory(prefix="antimatter-isolated-credentials-") as folder:
        root = Path(folder)
        for directory in ("data", "config", "runtime"):
            (root / directory).mkdir(mode=0o700)
        env = os.environ | {
            "ANTIMATTER_TEST_KEYRING_ROOT": folder,
            "XDG_DATA_HOME": str(root / "data"),
            "XDG_CONFIG_HOME": str(root / "config"),
            "XDG_RUNTIME_DIR": str(root / "runtime"),
        }
        env.pop("GNOME_KEYRING_CONTROL", None)
        subprocess.run(
            ["dbus-run-session", "--", sys.executable, __file__, "--isolated-session", folder],
            env=env, check=True, timeout=80,
        )


if __name__ == "__main__":
    main()
