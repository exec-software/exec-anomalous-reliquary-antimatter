"""Optional visual evidence for the private X11 pair test."""

from hashlib import sha256
import json
import subprocess
import time


WINDOWS = (22, 1242)
WIDTH, HEIGHT, TOP = 1200, 800, 96
SCREEN = (2464, 920)


class ComparisonScreen:
    def __init__(self, *, guest=None):
        import gi
        gi.require_version("Gtk", "3.0")
        from gi.repository import Gtk, Gdk
        self.gtk, self.gdk = Gtk, Gdk
        self.background = Gtk.Window()
        self.background.set_decorated(False)
        self.background.set_default_size(*SCREEN)
        self.background.move(0, 0)
        css = Gtk.CssProvider()
        css.load_from_data(b"window { background: #10161f; } label { color: #f2f6fc; font: bold 24px Sans; }")
        Gtk.StyleContext.add_provider_for_screen(Gdk.Screen.get_default(), css, Gtk.STYLE_PROVIDER_PRIORITY_APPLICATION)
        board = Gtk.Fixed()
        self.background.add(board)
        self.guest = guest
        right = {
            None: ("A2E", "Signed Reliquary  /  Linux-hosted UI"),
            "smoke": ("A2E guest", "Signed desktop  /  Setup-only HTTP controller"),
            "paired": ("A2E guest", "Signed desktop  /  Linux-hosted server"),
        }[guest]
        for x, (title, note) in zip(WINDOWS, (("Linux ELF", "Mainline reference"), right)):
            label = Gtk.Label()
            label.set_markup(f'{title}    <span size="15000" weight="normal" foreground="#a6b7cb">{note}</span>')
            board.put(label, x, 30)
        self.background.show_all()
        self.settle(.3)

    def settle(self, seconds):
        deadline = time.monotonic() + seconds
        while time.monotonic() < deadline:
            while self.gtk.events_pending():
                self.gtk.main_iteration_do(False)
            time.sleep(.025)

    def position(self, index, title):
        matches = subprocess.check_output(["xdotool", "search", "--onlyvisible", "--name", f"^{title}$"],
                                          text=True, timeout=5)
        window, = matches.splitlines()
        subprocess.run(["xdotool", "windowsize", window, str(WIDTH), str(HEIGHT),
                        "windowmove", window, str(WINDOWS[index]), str(TOP), "windowraise", window],
                       check=True, timeout=5)
        geometry = subprocess.check_output(["xdotool", "getwindowgeometry", "--shell", window],
                                           text=True, timeout=5)
        actual = dict(line.split("=", 1) for line in geometry.splitlines())
        assert tuple(int(actual[k]) for k in ("X", "Y", "WIDTH", "HEIGHT")) == (WINDOWS[index], TOP, WIDTH, HEIGHT)

    def frame(self):
        root = self.gdk.get_default_root_window()
        assert (root.get_width(), root.get_height()) == SCREEN
        return self.gdk.pixbuf_get_from_window(root, 0, 0, *SCREEN)

    def capture(self, output, image_digest, frame=None):
        # Read both windows at once, excluding the labels from pixel counts.
        # The app includes a live clock, so differences are evidence, not a pass threshold.
        if frame is None:
            self.settle(3.5)
            frame = self.frame()
        assert frame.get_n_channels() == 3
        stride, raw = frame.get_rowstride(), frame.get_pixels()

        def pixels(x):
            return b"".join(raw[y * stride + 3*x:y * stride + 3*(x + WIDTH)] for y in range(TOP, TOP + HEIGHT))

        left, right = map(pixels, WINDOWS)
        assert len(left) == len(right) == WIDTH * HEIGHT * 3
        different = sum(left[i:i+3] != right[i:i+3] for i in range(0, len(left), 3))
        delta = max(abs(a-b) for a, b in zip(left, right))
        scope = {
            None: "First-run setup on one private X11 display with a Linux-hosted A2E UI",
            "smoke": ("Running Linux reference beside the last visible ANPG desktop smoke frame. "
                      "The guest uses a restricted Linux HTTP controller."),
            "paired": ("Running Linux reference beside the last visible ANPG desktop frame. "
                       "The signed server edition runs on the Linux NIL interpreter over private loopback."),
        }[self.guest]
        result = {
            "scope": scope,
            "screenshot": output.name, "reliquary_sha256": image_digest,
            "linux_x": WINDOWS[0], "a2e_x": WINDOWS[1], "y": TOP,
            "width": WIDTH, "height": HEIGHT, "pixel_format": "RGB8",
            "linux_pixel_sha256": sha256(left).hexdigest(), "a2e_pixel_sha256": sha256(right).hexdigest(),
            "linux_uniform_frame": left == left[:3] * (WIDTH * HEIGHT),
            "a2e_uniform_frame": right == right[:3] * (WIDTH * HEIGHT),
            "total_pixels": WIDTH * HEIGHT, "different_pixels": different, "max_channel_delta": delta,
        }
        success, image = frame.save_to_bufferv("png", [], [])
        assert success
        with output.open("xb") as stream:
            stream.write(image)
        with output.with_suffix(".json").open("x", encoding="utf-8") as stream:
            json.dump(result, stream, indent=2)
            stream.write("\n")
        print(f"{different} of {WIDTH * HEIGHT} pixels differ. Largest RGB channel difference is {delta}.")
        if result["linux_uniform_frame"] or result["a2e_uniform_frame"]:
            print("A window contains only one color. Check whether the application finished painting.")
