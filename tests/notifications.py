#!/usr/bin/env python3
"""Verify turn alerts and tones using a private bus with a fake notification service."""

from contextlib import contextmanager
import json
import os
from pathlib import Path
import select
import subprocess
import sys
import tempfile
from time import monotonic, sleep
import wave

from smoke import bridge, request, serve


TOKEN = "42" * 24
DEFAULTS = {
    "desktop": True, "sound": True, "soundId": "chime", "volume": 0.6,
    "onlyWhenUnfocused": True, "customSound": None,
}
QUIET = {"desktop": None, "sound": None}


def fake_service(directory):
    import dbus
    import dbus.service
    from dbus.mainloop.glib import DBusGMainLoop
    from gi.repository import GLib

    DBusGMainLoop(set_as_default=True)
    bus = dbus.SessionBus()
    name = dbus.service.BusName("org.freedesktop.Notifications", bus=bus)

    class Notifications(dbus.service.Object):
        next_id = 37

        @dbus.service.method("org.freedesktop.Notifications", out_signature="as")
        def GetCapabilities(self):
            return ["body", "actions"]

        @dbus.service.method("org.freedesktop.Notifications", out_signature="ssss")
        def GetServerInformation(self):
            return ("Fixture notifications", "Antimatter QA", "1.0", "1.2")

        @dbus.service.signal("org.freedesktop.Notifications", signature="us")
        def ActionInvoked(self, identity, action):
            pass

        @dbus.service.signal("org.freedesktop.Notifications", signature="uu")
        def NotificationClosed(self, identity, reason):
            pass

        @dbus.service.method("org.antimatter.NotificationsFixture", in_signature="us")
        def Click(self, identity, action):
            self.ActionInvoked(identity, action)

        @dbus.service.method("org.antimatter.NotificationsFixture", in_signature="u")
        def Expire(self, identity):
            self.NotificationClosed(identity, dbus.UInt32(1))

        @dbus.service.method("org.freedesktop.Notifications", in_signature="susssasa{sv}i", out_signature="u")
        def Notify(self, app, replaces, icon, title, body, actions, hints, timeout):
            if (directory / "fail").exists():
                raise dbus.exceptions.DBusException("Fixture refused the notification")
            identity = dbus.UInt32(self.next_id)
            self.next_id += 1
            journal = os.environ.get("ANTIMATTER_FIXTURE_JOURNAL")
            if journal:
                with (directory / "journal.jsonl").open("a", encoding="utf-8") as output:
                    output.write(json.dumps(json.loads(Path(journal).read_bytes())) + "\n")
            with (directory / "alerts.jsonl").open("a", encoding="utf-8") as output:
                output.write(json.dumps({
                    "app": str(app), "title": str(title), "body": str(body), "actions": list(actions),
                    "silent": bool(hints.get("suppress-sound")), "urgency": int(hints.get("urgency", 0)),
                    "id": int(identity), "expires": int(timeout),
                }) + "\n")
            if not (directory / "hold").exists():
                GLib.timeout_add(50, lambda: self.NotificationClosed(identity, dbus.UInt32(2)))
            return identity

    service = Notifications(name, "/org/freedesktop/Notifications")
    (directory / "ready").touch()
    GLib.MainLoop().run()
    return service


@contextmanager
def notification_bus(root, *, journal=None):
    directory = root / "bus"
    directory.mkdir(mode=0o700)
    configuration = directory / "bus.conf"
    configuration.write_text(
        f"<busconfig><type>session</type><listen>unix:path={directory / 'socket'}</listen>"
        "<auth>EXTERNAL</auth><policy context='default'><allow send_destination='*'/>"
        "<allow receive_sender='*'/><allow own='*'/></policy></busconfig>", encoding="utf-8",
    )
    with subprocess.Popen(["/usr/bin/dbus-daemon", "--nofork", "--print-address=1", f"--config-file={configuration}"],
                          stdout=subprocess.PIPE, text=True) as bus:
        try:
            assert select.select([bus.stdout], [], [], 4)[0], "Private bus did not start"
            address = bus.stdout.readline().strip()
            assert address.startswith(f"unix:path={directory / 'socket'}"), address
            env = {"DBUS_SESSION_BUS_ADDRESS": address}
            child_env = os.environ | env
            if journal is not None:
                child_env["ANTIMATTER_FIXTURE_JOURNAL"] = str(journal)
            with subprocess.Popen(["/usr/bin/python3", __file__, "--fake-service", str(directory)],
                                  env=child_env) as service:
                try:
                    deadline = monotonic() + 3
                    while not (directory / "ready").exists() and service.poll() is None and monotonic() < deadline:
                        sleep(0.02)
                    assert (directory / "ready").exists(), f"Fake notification service status {service.poll()}"
                    yield directory, env
                finally:
                    service.terminate()
                    service.wait(timeout=4)
        finally:
            bus.terminate()
            bus.wait(timeout=4)


def alerts(directory):
    log = directory / "alerts.jsonl"
    return [json.loads(line) for line in log.read_text().splitlines()] if log.exists() else []


def notify_event(variables, method, *arguments):
    subprocess.run([
        "/usr/bin/gdbus", "call", "--address", variables["DBUS_SESSION_BUS_ADDRESS"],
        "--dest", "org.freedesktop.Notifications", "--object-path", "/org/freedesktop/Notifications",
        "--method", f"org.antimatter.NotificationsFixture.{method}", *(str(item) for item in arguments),
    ], check=True, capture_output=True, timeout=4)


def wait_activation(port):
    deadline = monotonic() + 3
    while monotonic() < deadline:
        event = bridge(port, "notifications:pollActivate", TOKEN)
        if event is not None:
            return event
        sleep(0.03)
    raise AssertionError("A native notification click did not reach the main renderer")


def verify_activation(root, exchange, bus, variables):
    (bus / "hold").touch()
    profile = root / "activation-profile"
    with serve(profile, variables | {"ANTIMATTER_FOLDER_EXCHANGE": str(exchange)}) as port:
        bridge(port, "conversations:save", {
            "version": 1, "threads": [
                {"id": identifier, "title": identifier, "createdAt": 1, "messages": []}
                for identifier in ("visible-chat", "first-chat", "second-chat")
            ],
            "activeThreadId": "visible-chat",
        })
        bridge(port, "notifications:pollActivate", status=403)
        bridge(port, "notifications:pollActivate", "invalid", status=403)
        started = monotonic()
        assert turn(port, threadId="first-chat", title="First chat")["desktop"]["title"] == "First chat"
        assert turn(port, threadId="second-chat", title="Second chat")["desktop"]["title"] == "Second chat"
        assert monotonic() - started < 2, "Returning the tone plans waited for user interaction"
        first, second = (item["id"] for item in alerts(bus)[-2:])
        assert bridge(port, "notifications:pollActivate", TOKEN) is None
        notify_event(variables, "Click", second, "default")
        assert wait_activation(port) == {"threadId": "second-chat"}
        notify_event(variables, "Click", first, "default")
        assert wait_activation(port) == {"threadId": "first-chat"}
        assert bridge(port, "notifications:pollActivate", TOKEN) is None
        presented = json.loads((exchange / "window-present").read_text())
        assert presented["authority"] == TOKEN and presented["deadline"] > 0 and "threadId" not in presented

        turn(port, threadId="missing-chat")
        notify_event(variables, "Click", alerts(bus)[-1]["id"], "default")
        sleep(0.20)
        assert bridge(port, "notifications:pollActivate", TOKEN) is None
        assert json.loads((exchange / "window-present").read_text()) == presented

        turn(port, threadId="first-chat")
        different = alerts(bus)[-1]["id"]
        notify_event(variables, "Click", different, "different")
        notify_event(variables, "Expire", different)
        sleep(0.20)
        assert bridge(port, "notifications:pollActivate", TOKEN) is None

        turn(port, threadId="first-chat")
        expired = alerts(bus)[-1]["id"]
        notify_event(variables, "Expire", expired)
        sleep(0.20)
        notify_event(variables, "Click", expired, "default")
        assert bridge(port, "notifications:pollActivate", TOKEN) is None

        turn(port, threadId="second-chat")
        pending = alerts(bus)[-1]["id"]
        private_file(exchange / "window-authority", "31" * 24)
        notify_event(variables, "Click", pending, "default")
        sleep(0.20)
        assert bridge(port, "notifications:pollActivate", "31" * 24) is None
        private_file(exchange / "window-authority", TOKEN)
        assert bridge(port, "notifications:pollActivate", TOKEN) is None
        turn(port, threadId="first-chat")


def turn(port, focused=False, native=True, **patch):
    return bridge(port, "notifications:turnFinished", {
        "threadId": "notification-fixture", "title": "  Chat\tλ\nready  ", "failed": False,
        "stopped": False, "elapsedMs": 125100, "onScreen": False, **patch,
    }, focused, *((TOKEN,) if native else ()))


def private_file(path, content):
    path.write_text(content, encoding="utf-8")
    path.chmod(0o600)


def fixture_sound(path, total_bytes=768):
    with wave.open(str(path), "wb") as audio:
        audio.setnchannels(1)
        audio.setsampwidth(2)
        audio.setframerate(16000)
        audio.writeframes(b"\x00\x20" * ((total_bytes - 44) // 2))
    return path.read_bytes()


def reply_to_picker(exchange, receipt, path):
    private_file(exchange / "folder-reply", json.dumps({
        "id": receipt, "path": str(path) if path is not None else None, "error": "",
    }))


def sound_bytes(port):
    return request(port, "POST", "/api/bridge", {
        "Origin": f"http://127.0.0.1:{port}", "Content-Type": "application/json",
    }, json.dumps({"channel": "notifications:soundData", "args": []}))


def pick(port, exchange, path, *, status=200):
    receipt = bridge(port, "notifications:chooseSound", TOKEN)
    intent = json.loads((exchange / "folder-request").read_text())
    assert intent["id"] == receipt and intent["title"] == "Choose a notification sound"
    assert bridge(port, "notifications:pollSound", receipt, TOKEN) == {"done": False}
    bridge(port, "workspace:poll-file", receipt, TOKEN, status=422)
    bridge(port, "workspace:poll-pick", receipt, status=422)
    reply_to_picker(exchange, receipt, path)
    result = bridge(port, "notifications:pollSound", receipt, TOKEN, status=status)
    bridge(port, "notifications:pollSound", receipt, TOKEN, status=422)
    return result


def main():
    with tempfile.TemporaryDirectory(prefix="antimatter-notification-") as temporary:
        root = Path(temporary)
        profile = root / "profile"
        exchange = root / "exchange"
        exchange.mkdir(mode=0o700)
        private_file(exchange / "window-authority", TOKEN)
        with notification_bus(root) as (bus, variables):
            with serve(profile, variables | {"ANTIMATTER_FOLDER_EXCHANGE": str(exchange)}) as port:
                assert bridge(port, "notifications:get") == DEFAULTS
                assert bridge(port, "notifications:availability", TOKEN) == {"desktopUnavailable": None, "customSoundUnavailable": None}
                assert "desktop window" in bridge(port, "notifications:availability")["desktopUnavailable"]
                for patch in ({"volume": 1.01}, {"sound": "yes"}, {"customSound": {}},
                              {"desktop": False, "unknown": None}, {"soundId": "unknown"},
                              {"volume": True}, {"sound": None}, []):
                    bridge(port, "notifications:update", patch, status=422)
                assert bridge(port, "notifications:get") == DEFAULTS
                assert bridge(port, "notifications:soundData") is None
                bridge(port, "notifications:chooseSound", status=403)
                bridge(port, "notifications:turnFinished", {"threadId": "valid"}, False, "invalid", status=403)
                bridge(port, "notifications:turnFinished", {}, False, TOKEN, status=422)
                assert turn(port, focused=True, onScreen=True) == QUIET
                assert turn(port, stopped=True) == QUIET
                assert alerts(bus) == []
                browser = turn(port, native=False)
                assert browser["desktop"] is None and "desktop window" in browser["desktopUnavailable"]
                assert browser["sound"] == {"kind": "builtin", "id": "chime", "volume": 0.6}
                assert alerts(bus) == []

                first = turn(port, focused=True)
                assert first == {
                    "desktop": {"title": "Chat λ ready", "body": "Reply ready after 2m 5s."},
                    "sound": {"kind": "builtin", "id": "chime", "volume": 0.6},
                }, first
                assert alerts(bus) == [{
                    "app": "Antimatter", "title": "Chat λ ready", "body": "Reply ready after 2m 5s.",
                    "actions": ["default", "Open conversation"], "silent": True, "urgency": 1,
                    "id": 37, "expires": 90000,
                }]
                private_file(exchange / "window-state", json.dumps({"minimized": True}))
                result = turn(port, focused=True, failed=True, onScreen=True, title="--urgency=critical", elapsedMs=3660249)
                assert result["desktop"] == {"title": "--urgency=critical", "body": "The turn failed after 1h 1m."}, result
                assert alerts(bus)[-1]["urgency"] == 1

                (bus / "fail").touch()
                failed = turn(port, elapsedMs=999)
                assert failed["desktop"] is None and "could not show" in failed["desktopUnavailable"]
                assert failed["sound"]["id"] == "chime"
                (bus / "fail").unlink()
                settings = bridge(port, "notifications:update", {
                    "desktop": False, "onlyWhenUnfocused": False, "soundId": "rise", "volume": 0.346,
                })
                assert settings == {**DEFAULTS, "desktop": False, "onlyWhenUnfocused": False, "soundId": "rise", "volume": 0.35}, settings
                assert turn(port, focused=True, onScreen=True) == {"desktop": None, "sound": {"kind": "builtin", "id": "rise", "volume": 0.35}}
                assert len(alerts(bus)) == 2
                bridge(port, "notifications:update", {"volume": 0, "soundId": "knock"})
                assert turn(port) == QUIET
                assert bridge(port, "notifications:clearSound")["soundId"] == "knock"

                origin = root / "Chosen λ incorrect.extension"
                contents = fixture_sound(origin, total_bytes=2 * 1024 * 1024)
                forbidden_link = root / "link.wav"
                forbidden_link.symlink_to(origin)
                unexpected = root / "text.wav"
                unexpected.write_text("not a sound", encoding="utf-8")
                oversized = root / "large.wav"
                fixture_sound(oversized, total_bytes=2 * 1024 * 1024 + 2)
                bridge(port, "notifications:chooseSound", str(origin), TOKEN, status=403)
                outstanding = bridge(port, "notifications:chooseSound", TOKEN)
                new_authority = "56" * 24
                private_file(exchange / "window-authority", new_authority)
                bridge(port, "notifications:pollSound", outstanding, new_authority, status=422)
                private_file(exchange / "window-authority", TOKEN)
                reply_to_picker(exchange, outstanding, None)
                assert bridge(port, "notifications:pollSound", outstanding, TOKEN) == {"done": True, "settings": None}
                assert pick(port, exchange, None) == {"done": True, "settings": None}
                for invalid in (forbidden_link, unexpected, oversized):
                    pick(port, exchange, invalid, status=422)
                unopened = bridge(port, "workspace:choose-file", None, TOKEN)
                bridge(port, "notifications:pollSound", unopened, TOKEN, status=422)
                reply_to_picker(exchange, unopened, None)
                assert bridge(port, "workspace:poll-file", unopened, TOKEN) == {"done": True, "path": None}
                saved = pick(port, exchange, origin)["settings"]
                assert saved["soundId"] == "custom"
                assert saved["customSound"]["name"] == origin.name and saved["customSound"]["mime"] == "audio/wav"
                assert saved["customSound"]["bytes"] == len(contents)
                copy = profile / saved["customSound"]["path"]
                assert copy.is_file() and copy.stat().st_mode & 0o777 == 0o600
                origin.unlink()
                assert sound_bytes(port) == (200, contents)
                bridge(port, "notifications:update", {"volume": 0.51})
                assert turn(port)["sound"] == {"kind": "custom", "volume": 0.51}
            with serve(profile, variables | {"ANTIMATTER_FOLDER_EXCHANGE": str(exchange)}) as port:
                assert bridge(port, "notifications:get") == {**saved, "volume": 0.51}
                assert sound_bytes(port) == (200, contents)
                revised = root / "Replacement.wav"
                replacement = fixture_sound(revised)
                replaced = pick(port, exchange, revised)["settings"]
                assert replaced["customSound"]["name"] == revised.name and not copy.exists()
                revised_copy = profile / replaced["customSound"]["path"]
                assert sound_bytes(port) == (200, replacement)
                modified = bytearray(replacement)
                modified[-1] ^= 1
                revised_copy.write_bytes(modified)
                assert bridge(port, "notifications:soundData") is None
                cleared = bridge(port, "notifications:clearSound")
                assert cleared["customSound"] is None and cleared["soundId"] == "chime"
                assert not revised_copy.exists()
            assert (profile / "notifications.json").stat().st_mode & 0o777 == 0o600
            assert len(alerts(bus)) == 2
            verify_activation(root, exchange, bus, variables)
    print("Notification settings, foreground suppression, silent D-Bus alerts, click activation and copied custom audio passed.")


if __name__ == "__main__":
    if len(sys.argv) == 3 and sys.argv[1] == "--fake-service":
        fake_service(Path(sys.argv[2]))
    else:
        main()
