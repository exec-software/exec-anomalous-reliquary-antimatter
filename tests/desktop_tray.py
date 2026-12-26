#!/usr/bin/env python3
"""Drive the packaged Linux desktop tray on Xvfb using a private D-Bus host."""

import argparse
from contextlib import contextmanager
import json
import os
from pathlib import Path
import queue
import select
import subprocess
import tempfile
import threading

from gi.repository import Gio, GLib

from desktop_about_window import windows_named, xprop
from desktop_preview_page import fixture as preview_fixture, preview_command, preview_page
from desktop_window_actions import authority, until
from elf_package import DEFAULT_PACKAGE, bridge, launch, private_env, request, require_port_closed, unused_port


WATCHER = "org.kde.StatusNotifierWatcher"
WATCHER_PATH = "/StatusNotifierWatcher"
ITEM_PATH = "/StatusNotifierItem"
BUS = "org.freedesktop.DBus"
BUS_PATH = "/org/freedesktop/DBus"
PROPERTIES = "org.freedesktop.DBus.Properties"
MENU = "com.canonical.dbusmenu"
WATCHER_XML = """<node><interface name="org.kde.StatusNotifierWatcher">
    <method name="RegisterStatusNotifierItem"><arg type="s" direction="in"/></method>
    <method name="RegisterStatusNotifierHost"><arg type="s" direction="in"/></method>
    <property name="RegisteredStatusNotifierItems" type="as" access="read"/>
    <property name="IsStatusNotifierHostRegistered" type="b" access="read"/>
    <property name="ProtocolVersion" type="i" access="read"/>
    <signal name="StatusNotifierItemRegistered"><arg type="s"/></signal>
    <signal name="StatusNotifierItemUnregistered"><arg type="s"/></signal>
    <signal name="StatusNotifierHostRegistered"/>
    <signal name="StatusNotifierHostUnregistered"/>
</interface></node>"""


@contextmanager
def private_bus(root):
    command = ["dbus-daemon", "--session", "--nofork", "--nopidfile", "--print-address=1",
               f"--address=unix:path={root / 'bus'}"]
    with subprocess.Popen(command, env=private_env(root / "dbus"), stdout=subprocess.PIPE,
                          stderr=subprocess.PIPE, text=True) as daemon:
        try:
            assert select.select([daemon.stdout], [], [], 5)[0], "Private D-Bus did not publish its address"
            address = daemon.stdout.readline().strip()
            assert address.startswith("unix:"), address
            yield address
        finally:
            if daemon.poll() is None:
                daemon.terminate()
            daemon.wait(timeout=5)


def connect(address):
    flags = Gio.DBusConnectionFlags.AUTHENTICATION_CLIENT | Gio.DBusConnectionFlags.MESSAGE_BUS_CONNECTION
    return Gio.DBusConnection.new_for_address_sync(address, flags, None, None)


def call(connection, name, path, interface, method, arguments=None, result=None):
    signature = GLib.VariantType.new(result) if result else None
    return connection.call_sync(name, path, interface, method, arguments, signature,
                                Gio.DBusCallFlags.NO_AUTO_START, 4000, None).unpack()


def own_name(connection, name):
    reply = call(connection, BUS, BUS_PATH, BUS, "RequestName", GLib.Variant("(su)", (name, 4)), "(u)")
    assert reply == (1,), (name, reply)


def properties(connection, service, path, interface):
    return call(connection, service, path, PROPERTIES, "GetAll", GLib.Variant("(s)", (interface,)), "(a{sv})")[0]


class StatusNotifierWatcher:
    def __init__(self, connection, accept_items):
        self.connection = connection
        self.accept_items = accept_items
        self.attempted = threading.Event()
        self.readiness_checked = threading.Event()
        self.hosts = {}
        self.items = {}
        info = Gio.DBusNodeInfo.new_for_xml(WATCHER_XML)
        self.object_id = connection.register_object(WATCHER_PATH, info.interfaces[0], self.register, self.get_property, None)
        self.subscription = connection.signal_subscribe(
            BUS, BUS, "NameOwnerChanged", BUS_PATH, None, Gio.DBusSignalFlags.NONE, self.name_changed)
        own_name(connection, WATCHER)

    def register(self, connection, sender, _path, _interface, method, arguments, reply):
        item = method == "RegisterStatusNotifierItem"
        if item and not self.accept_items:
            reply.return_dbus_error(f"{WATCHER}.RegistrationFailed", "Fixture rejected the tray item")
            self.attempted.set()
            return
        entry = arguments.unpack()[0]
        service, path = (sender, entry) if item and entry.startswith("/") else (entry, ITEM_PATH)
        try:
            owner = call(connection, BUS, BUS_PATH, BUS, "GetNameOwner", GLib.Variant("(s)", (service,)), "(s)")[0]
        except GLib.Error as error:
            reply.return_dbus_error(f"{WATCHER}.InvalidService", str(error))
            return
        if owner != sender:
            reply.return_dbus_error(f"{WATCHER}.InvalidService", "Registration must name the caller's service")
            return
        if item:
            reference = service + path
            if reference not in self.items:
                self.items[reference] = (service, owner)
                self.emit("StatusNotifierItemRegistered", GLib.Variant("(s)", (reference,)))
                self.changed("RegisteredStatusNotifierItems")
        else:
            had_host = bool(self.hosts)
            self.hosts[service] = owner
            if not had_host:
                self.emit("StatusNotifierHostRegistered", None)
                self.changed("IsStatusNotifierHostRegistered")
        reply.return_value(None)
        if item:
            self.attempted.set()

    def get_property(self, _connection, _sender, _path, _interface, name):
        if name == "RegisteredStatusNotifierItems":
            return GLib.Variant("as", list(self.items))
        if name == "IsStatusNotifierHostRegistered":
            self.readiness_checked.set()
            return GLib.Variant("b", bool(self.hosts))
        if name == "ProtocolVersion":
            return GLib.Variant("i", 0)
        return None

    def emit(self, name, arguments):
        self.connection.emit_signal(None, WATCHER_PATH, WATCHER, name, arguments)

    def changed(self, name):
        value = self.get_property(None, None, None, None, name)
        self.connection.emit_signal(None, WATCHER_PATH, PROPERTIES, "PropertiesChanged",
                                    GLib.Variant("(sa{sv}as)", (WATCHER, {name: value}, [])))

    def name_changed(self, _connection, _sender, _path, _interface, _signal, arguments):
        name, previous, current = arguments.unpack()
        if not previous or previous == current:
            return
        had_host = bool(self.hosts)
        self.hosts = {service: owner for service, owner in self.hosts.items() if name not in (service, owner)}
        if had_host and not self.hosts:
            self.emit("StatusNotifierHostUnregistered", None)
            self.changed("IsStatusNotifierHostRegistered")
        removed = [reference for reference, registration in self.items.items() if name in registration]
        for reference in removed:
            del self.items[reference]
            self.emit("StatusNotifierItemUnregistered", GLib.Variant("(s)", (reference,)))
        if removed:
            self.changed("RegisteredStatusNotifierItems")

    def close(self):
        self.connection.signal_unsubscribe(self.subscription)
        self.connection.unregister_object(self.object_id)


@contextmanager
def watcher(address, *, accept_items=True):
    context = GLib.MainContext.new()
    loop = GLib.MainLoop.new(context, False)
    ready = queue.Queue()

    def serve():
        context.push_thread_default()
        try:
            connection = connect(address)
            try:
                server = StatusNotifierWatcher(connection, accept_items)
                try:
                    def ready_after_start(*_):
                        ready.put(server)
                        return GLib.SOURCE_REMOVE

                    ready_source = GLib.idle_source_new()
                    ready_source.set_callback(ready_after_start)
                    ready_source.attach(context)
                    loop.run()
                finally:
                    server.close()
            finally:
                connection.close_sync(None)
        except Exception as error:
            ready.put(error)
        finally:
            context.pop_thread_default()

    thread = threading.Thread(target=serve, name="test-tray-watcher", daemon=True)
    thread.start()
    try:
        server = ready.get(timeout=5)
        if isinstance(server, Exception):
            raise server
        yield server
    finally:
        loop.quit()
        thread.join(timeout=5)
        assert not thread.is_alive(), "Private tray watcher did not stop"


@contextmanager
def tray_host(address):
    connection = connect(address)
    name = f"org.kde.StatusNotifierHost-fixture-{os.getpid()}"
    try:
        own_name(connection, name)
        call(connection, WATCHER, WATCHER_PATH, WATCHER, "RegisterStatusNotifierHost", GLib.Variant("(s)", (name,)), "()")
        yield connection
    finally:
        if not connection.is_closed():
            connection.close_sync(None)


def app_env(root, address):
    env = private_env(root)
    env.update({key: os.environ[key] for key in ("DISPLAY", "XAUTHORITY", "LD_LIBRARY_PATH", "XDG_DATA_DIRS")
                if key in os.environ})
    return env | {"DBUS_SESSION_BUS_ADDRESS": address, "GDK_BACKEND": "x11"}


@contextmanager
def desktop(bundle, root, address):
    port = unused_port()
    env = app_env(root, address) | {
        "ANTIMATTER_PORT": str(port), "ANTIMATTER_STATE_DIR": str(root / "profile"),
    }
    with launch([bundle / "antimatter"], root, env) as (app, _):
        token = until(lambda: authority(Path(env["TMPDIR"])), "trusted desktop authority")
        window = until(lambda: windows_named("Antimatter"), "native main window")[0]
        until(lambda: bridge(port, "desktop:window-state", token).get("windowActions"), "native window ready")
        yield app, port, token, window
    require_port_closed(port)


def visible(window):
    info = subprocess.run(["xwininfo", "-id", window], capture_output=True, text=True, timeout=5)
    return info.returncode == 0 and "Map State: IsViewable" in info.stdout


def native_close(window):
    subprocess.run(["wmctrl", "-ic", window], check=True, timeout=5)


def expect_hidden(app, port, token, window):
    until(lambda: not visible(window), "native close hid the main window")
    assert app.poll() is None, app.returncode
    assert request(port, "GET", "/healthz")[0] == 200
    assert "close" in bridge(port, "desktop:window-state", token)["windowActions"]


def expect_shown(app, port, token, window):
    until(lambda: visible(window), "tray presented the original native window")
    assert windows_named("Antimatter") == [window]
    assert app.poll() is None, app.returncode
    assert "close" in bridge(port, "desktop:window-state", token)["windowActions"]


def expect_exit(app, window):
    assert app.wait(timeout=12) == 0, app.returncode
    until(lambda: not visible(window), "exiting the launcher removed the native window")


def registered_items(connection):
    return properties(connection, WATCHER, WATCHER_PATH, WATCHER)["RegisteredStatusNotifierItems"]


def tray_menu(connection, *, avatar_available=True):
    entries = until(lambda: registered_items(connection), "native tray item register call", timeout=15)
    assert len(entries) == 1, entries
    service, _, leaf = entries[0].partition("/")
    path = f"/{leaf}" if leaf else ITEM_PATH
    item_interface = "org.kde.StatusNotifierItem"
    details = properties(connection, service, path, item_interface)
    assert details["Title"] == "Antimatter"
    assert details["Status"] == "Active"
    assert not details["ItemIsMenu"]
    assert details["ToolTip"][2] == "Antimatter"
    images = details["IconPixmap"]
    assert images
    for width, height, argb in images:
        assert width > 0 and height > 0 and len(argb) == width * height * 4 and any(argb[::4])
    menu_path = details["Menu"]
    rows = menu_rows(connection, service, menu_path)
    labels = ["Show Antimatter", *(["Show desktop avatar"] if avatar_available else []), "Recovery shell", "", "Quit"]
    expected = [(index, "standard" if label else "separator", label) for index, label in enumerate(labels, 1)]
    assert rows == expected, rows
    return service, path, item_interface, menu_path


def menu_rows(connection, service, menu_path):
    revision, (menu_id, _, children) = call(connection, service, menu_path, MENU, "GetLayout",
                                           GLib.Variant("(iias)", (0, -1, [])), "(u(ia{sv}av))")
    assert menu_id == 0 and revision > 0
    return [(item_id, attributes["type"], attributes.get("label", "")) for item_id, attributes, _ in children]


def menu_click(connection, tray, item):
    service, _, _, menu_path = tray
    if isinstance(item, str):
        item, = [item_id for item_id, _, label in menu_rows(connection, service, menu_path) if label == item]
    arguments = GLib.Variant("(isvu)", (item, "clicked", GLib.Variant("s", ""), 0))
    call(connection, service, menu_path, MENU, "Event", arguments, "()")


def verify_close_without_tray(bundle, root, address, observation=None):
    with desktop(bundle, root, address) as (app, _, _, window):
        if observation is not None:
            signal, description = observation
            assert signal.wait(timeout=10), description
        native_close(window)
        expect_exit(app, window)


def verify_tray_actions(bundle, root, address, host):
    with desktop(bundle, root, address) as (app, port, token, window):
        tray = tray_menu(host)
        with preview_fixture(port, unused_port()) as (preview_port, requests):
            url = f"http://127.0.0.1:{preview_port}/start"
            preview_command(port, token, "open", url)
            preview_page(port, token, "Preview one")
            fresh_cookie = "/cookie-proof?previous=false"
            until(lambda: requests[fresh_cookie] == 1, "first native Preview session ran")

            native_close(window)
            expect_hidden(app, port, token, window)
            until(lambda: bridge(port, "preview:page:state", token)["url"] == "",
                  "closing to the tray cleared Preview")
            menu_click(host, tray, "Show Antimatter")
            expect_shown(app, port, token, window)

            preview_command(port, token, "open", url)
            preview_page(port, token, "Preview one")
            until(lambda: requests[fresh_cookie] == 2, "reopened Preview had a fresh cookie session")
            assert not requests["/cookie-proof?previous=true"]
            bridge(port, "desktop:window-action", "close", token)
            expect_hidden(app, port, token, window)

        service, path, interface, _ = tray
        call(host, service, path, interface, "Activate", GLib.Variant("(ii)", (0, 0)), "()")
        expect_shown(app, port, token, window)
        native_close(window)
        expect_hidden(app, port, token, window)
        menu_click(host, tray, "Quit")
        expect_exit(app, window)
        until(lambda: not registered_items(host), "the quit process unregistered its tray item")


def verify_tray_avatar(bundle, root, address, host):
    profile = root / "profile" / "desktop-avatar.json"
    with desktop(bundle, root, address) as (app, port, token, window):
        tray = tray_menu(host)
        assert not profile.exists()
        native_close(window)
        expect_hidden(app, port, token, window)

        menu_click(host, tray, "Show desktop avatar")
        state = lambda: bridge(port, "avatar:get", token)
        until(lambda: state()["enabled"] and state()["visible"], "tray showed the desktop avatar")
        widget = until(lambda: windows_named("Antimatter avatar"), "the native avatar window")
        assert len(widget) == 1 and visible(widget[0])
        assert not visible(window)
        stored = json.loads(profile.read_text(encoding="utf-8"))
        assert stored["enabled"] and stored["kind"] == "atom" and profile.stat().st_mode & 0o077 == 0

        menu_click(host, tray, "Show desktop avatar")
        expect_hidden(app, port, token, window)
        assert windows_named("Antimatter avatar") == widget

        menu_click(host, tray, "Quit")
        expect_exit(app, window)
        assert not visible(widget[0])
        until(lambda: not registered_items(host), "tray item closed with the avatar window")

    with desktop(bundle, root, address) as (app, port, token, window):
        tray = tray_menu(host)
        until(lambda: bridge(port, "avatar:get", token)["visible"], "tray-enabled avatar returned after restart")
        menu_click(host, tray, "Quit")
        expect_exit(app, window)
        until(lambda: not registered_items(host), "restarted tray item unregistered")


def verify_tray_without_avatar(bundle, root, address):
    env = app_env(root, address)
    port = unused_port()
    env.update({"ANTIMATTER_PORT": str(port), "ANTIMATTER_STATE_DIR": str(root / "profile")})
    with watcher(address), tray_host(address) as host, launch([bundle / "antimatter"], root, env) as (app, _):
        token = until(lambda: authority(Path(env["TMPDIR"])), "native desktop without an X11 manager")
        tray = tray_menu(host, avatar_available=False)
        state = bridge(port, "avatar:get", token)
        assert not state["available"] and not state["enabled"], state
        menu_click(host, tray, 3)  # the separator sends no action
        assert not (root / "profile" / "desktop-avatar.json").exists()
        window = subprocess.check_output(["xdotool", "search", "--name", "^Antimatter$"], text=True).splitlines()[0]
        bridge(port, "desktop:window-action", "close", token)
        expect_hidden(app, port, token, window)
        menu_click(host, tray, "Recovery shell")
        def open_diagnostics():
            result = subprocess.run(["xdotool", "search", "--onlyvisible", "--name", "^Antimatter Recovery diagnostics$"],
                                    capture_output=True, text=True, timeout=5)
            ids = result.stdout.splitlines()
            return ids[0] if ids else None

        diagnostics = until(open_diagnostics, "plain tray opened the recovery window")
        assert not visible(window)
        menu_click(host, tray, "Show Antimatter")
        until(lambda: visible(window), "plain tray restored the main window")
        menu_click(host, tray, "Quit")
        expect_exit(app, window)
        assert not visible(diagnostics)
    require_port_closed(port)


def verify_host_loss(bundle, root, address):
    with tray_host(address) as host, desktop(bundle, root, address) as (app, port, token, window):
        tray_menu(host)
        native_close(window)
        expect_hidden(app, port, token, window)
        observer = connect(address)
        try:
            host.close_sync(None)
            until(lambda: not properties(observer, WATCHER, WATCHER_PATH, WATCHER)["IsStatusNotifierHostRegistered"],
                  "watcher observed its host disconnect")
            expect_shown(app, port, token, window)
        finally:
            observer.close_sync(None)
        native_close(window)
        expect_exit(app, window)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--package", type=Path, default=DEFAULT_PACKAGE)
    mode = parser.add_mutually_exclusive_group(required=True)
    mode.add_argument("--window-manager", type=Path)
    mode.add_argument("--without-window-manager", action="store_true", help="Check the plain tray without X11 Avatar support")
    options = parser.parse_args()
    if not os.environ.get("DISPLAY"):
        parser.error("Run on an isolated Xvfb display.")
    if "window id" in xprop("-root", "_NET_SUPPORTING_WM_CHECK"):
        parser.error("Use an isolated display without a running window manager.")

    bundle = options.package.resolve()
    with tempfile.TemporaryDirectory(prefix="antimatter-desktop-tray-") as directory:
        root = Path(directory)
        with private_bus(root) as address:
            if options.without_window_manager:
                verify_tray_without_avatar(bundle, root, address)
                print("The plain tray showed Recovery shell, kept Show and Quit working, and omitted Avatar.")
                return
            manager = subprocess.Popen([options.window_manager], env=app_env(root / "manager", address),
                                       stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
            try:
                until(lambda: "window id" in xprop("-root", "_NET_SUPPORTING_WM_CHECK"), "X11 window manager")
                verify_close_without_tray(bundle, root / "no-watcher", address)
                with watcher(address, accept_items=False) as rejecting:
                    with tray_host(address):
                        verify_close_without_tray(bundle, root / "registration-failed", address,
                                                  (rejecting.attempted, "Native tray did not attempt registration"))
                with watcher(address) as registered:
                    verify_close_without_tray(bundle, root / "no-host", address,
                                              (registered.readiness_checked, "Native tray did not check host readiness"))
                    with tray_host(address) as host:
                        verify_tray_actions(bundle, root / "tray-actions", address, host)
                        verify_tray_avatar(bundle, root / "tray-avatar", address, host)
                    verify_host_loss(bundle, root / "host-lost", address)
            finally:
                manager.terminate()
                manager.wait(timeout=5)
    print("The Linux tray passed registration checks, native hide/Show/Quit, Avatar activation and persistence, Preview disposal, and host-loss recovery.")


if __name__ == "__main__":
    main()
