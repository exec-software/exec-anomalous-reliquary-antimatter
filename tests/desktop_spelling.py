#!/usr/bin/env python3
"""Exercise native spelling and edit history in the packaged composer and Prompt Studio."""

import argparse
from contextlib import contextmanager
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
import json
import os
from pathlib import Path
import stat
import subprocess
import tempfile
from threading import Thread
import time

from PIL import ImageGrab

from desktop_about_window import windows_named, xprop
from desktop_client_chrome import geometry, mouse
from desktop_snitch_records import activate
from desktop_window_actions import authority, until
from elf_package import DEFAULT_PACKAGE, bridge, launch, packaged_server, private_env, require_port_closed, unused_port


THREAD = "native-spelling-fixture"
MODEL = "native-spelling-model"
TYPO = "Before spelingg after"
CORRECTION = "Before spelling after"
COMPOSER_WORD = "koddexxvzz"
STUDIO_WORD = "qzxykkv"


@contextmanager
def source_fixture():
    class Handler(BaseHTTPRequestHandler):
        def do_GET(self):
            if self.path != "/v1/models":
                self.send_error(404)
                return
            body = json.dumps({"data": [{"id": MODEL}]}).encode()
            self.send_response(200)
            self.send_header("Content-Type", "application/json")
            self.send_header("Content-Length", str(len(body)))
            self.end_headers()
            self.wfile.write(body)

    with ThreadingHTTPServer(("127.0.0.1", 0), Handler) as server:
        worker = Thread(target=server.serve_forever, daemon=True)
        worker.start()
        try:
            yield f"http://127.0.0.1:{server.server_port}/v1"
        finally:
            server.shutdown()
            worker.join(timeout=5)


def clipboard(point):
    subprocess.run(["xsel", "--clipboard", "--clear"], check=True, timeout=4)
    mouse("mousemove", *point, "click", 1, "key", "ctrl+a", "ctrl+c")
    time.sleep(.08)
    return subprocess.run(["xsel", "--clipboard", "--output"], capture_output=True, text=True, timeout=4).stdout


def draft_text(port):
    return bridge(port, "conversations:load")["drafts"].get(THREAD, {}).get("text")


def expect_spelling_mark(point, label, present=True):
    x, y = point

    def observed():
        crop = ImageGrab.grab(bbox=(x - 35, y - 8, x + 132, y + 26)).convert("RGB")
        count = sum(red >= 115 and red > green + 45 and abs(green - blue) < 24
                    for red, green, blue in crop.getdata())
        return count >= 12 if present else count < 4

    until(observed, label, timeout=8)


def type_into_editor(window, point, value, label):
    keys = ["space" if character == " " else f"shift+{character.lower()}" if character.isupper() else character
            for character in value]

    def staged():
        activate(window)
        mouse("mousemove", *point, "click", 1, "sleep", ".35", "key", "ctrl+a", "sleep", ".25")
        mouse("key", "--clearmodifiers", "--delay", "65", *keys)
        time.sleep(.35)
        return clipboard(point) == value

    until(staged, label, timeout=20)


def choose_edit_history(point, redo=False):
    # Target an ordinary word so the menu starts with WebKit history actions.
    mouse("mousemove", *point, "click", 3, "sleep", ".25", "key", "Home")
    if redo:
        mouse("key", "Down")
    mouse("key", "Return")


def correct(port, window, offset, field, redo):
    x, y, _, _ = geometry(window)
    point = (x + offset[0], y + offset[1])
    type_into_editor(window, point, TYPO, f"{field} accepts typed text")
    mouse("key", "End")
    expect_spelling_mark(point, f"{field} underlines the misspelled word")
    # Collapse the clipboard selection before right-clicking the misspelling.
    # Home inside the native popover selects the first spelling suggestion.
    mouse("key", "Home", "sleep", ".15", "mousemove", *point, "click", 3, "sleep", ".25", "key", "Home", "Return")
    until(lambda: clipboard(point) == CORRECTION, f"{field} accepts its native spelling suggestion")
    until(lambda: draft_text(port) == CORRECTION, f"{field} saves the native correction")
    mouse("key", "End")
    expect_spelling_mark(point, f"{field} removes the underline after correction", present=False)
    history_point = (point[0] - 46, point[1])
    choose_edit_history(history_point)
    until(lambda: clipboard(point) == TYPO, f"{field} undo restores the exact draft")
    until(lambda: draft_text(port) == TYPO, f"{field} saves the restored draft")
    mouse("key", "End")
    expect_spelling_mark(point, f"{field} restores the underline after undo")
    choose_edit_history(history_point, redo=True)
    until(lambda: clipboard(point) == CORRECTION, f"{field} redo restores the correction")
    until(lambda: draft_text(port) == CORRECTION, f"{field} saves the redone correction")
    mouse("key", "End", "sleep", ".15", "type", "--clearmodifiers", "!")
    time.sleep(.25)
    until(lambda: clipboard(point) == CORRECTION + "!", f"{field} accepts a second ordinary edit")
    mouse("key", "ctrl+z")
    until(lambda: clipboard(point) == CORRECTION, f"{field} undoes a later edit independently")
    mouse("key", "ctrl+z")
    until(lambda: clipboard(point) == TYPO, f"{field} keeps the correction in its native history")
    mouse("key", redo)
    until(lambda: clipboard(point) == CORRECTION, f"{field} redoes the correction after a later edit")
    mouse("key", redo)
    until(lambda: clipboard(point) == CORRECTION + "!", f"{field} redoes the later edit independently")
    until(lambda: draft_text(port) == CORRECTION + "!", f"{field} saves the later edit")


def first_word_action(window, offset, word, *, cut=False):
    x, y, _, _ = geometry(window)
    point = (x + offset[0], y + offset[1])
    type_into_editor(window, point, word, "the dictionary fixture word is selected")
    mouse("mousemove", *point, "click", 3, "sleep", ".25", "key", "Home")
    if cut:
        mouse("key", "Down")
    mouse("key", "Return")
    return point


def learn_word(window, offset, word, dictionary, expected):
    point = first_word_action(window, offset, word)
    until(lambda: dictionary.is_file() and dictionary.read_text(encoding="utf-8") == expected,
          "native Add to dictionary saved the selected word")
    assert stat.S_IMODE(dictionary.stat().st_mode) == 0o600
    until(lambda: clipboard(point) == word, "adding to the dictionary left the word in the editor")
    mouse("key", "End")
    expect_spelling_mark(point, "the learned word has no underline", present=False)


def known_word(window, offset, word):
    # The learned word offers history and standard editing actions. Redo is
    # disabled after typing, so Cut follows Undo as the next active item.
    point = first_word_action(window, offset, word, cut=True)
    time.sleep(.3)
    assert clipboard(point) == "", "the learned word still had spelling actions"


def open_prompt_studio(window):
    x, y, _, _ = geometry(window)
    mouse("mousemove", x + 85, y + 313, "click", 1)
    time.sleep(.75)


def setup_editor(bundle, root, source):
    env = private_env(root / "native")
    env.update({name: os.environ[name] for name in ("DISPLAY", "XAUTHORITY", "DBUS_SESSION_BUS_ADDRESS", "XDG_RUNTIME_DIR")
                if name in os.environ})
    env.update({"ANTIMATTER_STATE_DIR": str(root / "profile"), "LANG": "C.UTF-8", "GDK_BACKEND": "x11",
                "GSK_RENDERER": "cairo", "GIO_USE_VFS": "local",
                "GTK_USE_PORTAL": "0", "GTK_A11Y": "none", "NO_AT_BRIDGE": "1"})
    workspace = root / "workspace"
    workspace.mkdir()
    with packaged_server(bundle, root, env) as port:
        bridge(port, "setup:complete")
        bridge(port, "desktop:update", {"windowStyle": "custom"})
        bridge(port, "providers:add", {"id": MODEL, "name": "Native spelling fixture", "kind": "openai-compatible",
               "protocol": "openai-chat", "baseUrl": source, "apiKey": "",
               "models": [{"id": MODEL, "name": MODEL}]})
        bridge(port, "model:set", MODEL, MODEL)
        bridge(port, "conversations:save", {"version": 1, "activeThreadId": THREAD, "threads": [
            {"id": THREAD, "title": "Native spelling fixture", "createdAt": 1, "providerId": MODEL, "modelId": MODEL,
             "messages": [{"id": "seed", "role": "user", "content": "Disposable conversation"}]}], "drafts": {}})
        ticket = bridge(port, "workspace:begin-pick", THREAD)
        assert bridge(port, "workspace:finish-pick", ticket["id"], str(workspace)) == str(workspace)
    return env


@contextmanager
def editor_window(bundle, root, env):
    port = unused_port()
    with launch([bundle / "antimatter"], root, env | {"ANTIMATTER_PORT": str(port)}) as (app, _):
        token = until(lambda: authority(Path(env["TMPDIR"])), "trusted main window", timeout=35)
        window = until(lambda: windows_named("Antimatter"), "visible native window", timeout=35)[0]
        until(lambda: bridge(port, "desktop:window-state", token).get("customChrome"),
              "selected client chrome ready", timeout=35)
        activate(window)
        time.sleep(1.5)
        yield port, window
        bridge(port, "desktop:window-action", "close", token)
        assert app.wait(timeout=12) == 0
    require_port_closed(port)


def verify(bundle, root, source):
    env = setup_editor(bundle, root, source)
    dictionary = Path(env["ANTIMATTER_STATE_DIR"]) / "spelling-words.txt"
    expected = f"{COMPOSER_WORD}\n{STUDIO_WORD}\n"
    with editor_window(bundle, root, env) as (port, window):
        correct(port, window, (430, 709), "Message", "ctrl+shift+z")
        learn_word(window, (390, 709), COMPOSER_WORD, dictionary, f"{COMPOSER_WORD}\n")
        open_prompt_studio(window)
        correct(port, window, (620, 244), "Prompt Studio", "ctrl+y")
        learn_word(window, (572, 244), STUDIO_WORD, dictionary, expected)
        conversation = bridge(port, "conversations:load")
        assert conversation["threads"][0]["messages"][0]["id"] == "seed"
        assert len(conversation["threads"][0]["messages"]) == 1

    with editor_window(bundle, root, env) as (_, window):
        known_word(window, (390, 709), COMPOSER_WORD.upper())
        open_prompt_studio(window)
        known_word(window, (572, 244), STUDIO_WORD)
    assert dictionary.read_text(encoding="utf-8") == expected

    second_root = root / "other-profile"
    second_env = setup_editor(bundle, second_root, source)
    second_dictionary = Path(second_env["ANTIMATTER_STATE_DIR"]) / dictionary.name
    assert not second_dictionary.exists()
    with editor_window(bundle, second_root, second_env) as (_, window):
        learn_word(window, (390, 709), COMPOSER_WORD, second_dictionary, f"{COMPOSER_WORD}\n")
    assert dictionary.read_text(encoding="utf-8") == expected


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--package", type=Path, default=DEFAULT_PACKAGE)
    parser.add_argument("--window-manager", type=Path, required=True, help="Window manager for a 1450×1050 private X11 display")
    options = parser.parse_args()
    if not os.environ.get("DISPLAY"):
        parser.error("Use an isolated X11 display.")
    with tempfile.TemporaryDirectory(prefix="antimatter-native-spelling-") as scratch:
        root = Path(scratch)
        env = private_env(root / "manager")
        env.update({name: os.environ[name] for name in ("DISPLAY", "XAUTHORITY", "DBUS_SESSION_BUS_ADDRESS", "XDG_DATA_DIRS")
                    if name in os.environ})
        manager = subprocess.Popen([options.window_manager], env=env, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
        try:
            until(lambda: "window id" in xprop("-root", "_NET_SUPPORTING_WM_CHECK"), "X11 window manager")
            with source_fixture() as source:
                verify(options.package.resolve(), root, source)
        finally:
            manager.terminate()
            manager.wait(timeout=5)
    print("Native spelling and menu undo/redo passed, with learned words retained after restart and isolated by profile.")


if __name__ == "__main__":
    main()
