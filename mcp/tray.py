"""Optional Windows notification-area control. All desktop actions stay on the Tk thread."""

import threading

from PIL import Image, ImageDraw


def status_image(on):
    image = Image.new("RGBA", (32, 32))
    draw = ImageDraw.Draw(image)
    draw.ellipse((4, 4, 27, 27), fill="#1f6feb" if on else "#5b6270", outline="#e4e8ec", width=2)
    if on:
        draw.ellipse((12, 12, 19, 19), fill="white")
    return image


class Tray:
    def __init__(self, events, backend, request_switch):
        self.events = events
        self.state = (False, False, False)  # access on, floating button hidden, Esc watching
        self.rendered = None
        self.ready = threading.Event()
        self.closing = threading.Event()
        item = backend.MenuItem
        self.icon = backend.Icon(
            "agents-desktop", status_image(False), "Agents off",
            menu=backend.Menu(
                item(lambda _: "Show floating button" if self.state[1] else "Hide floating button",
                     lambda *_: self.events.put(("visibility",)), default=True),
                item("Turn Agents on", lambda *_: request_switch(True), visible=lambda _: not self.state[0]),
                item("Turn Agents off", lambda *_: request_switch(False), visible=lambda _: self.state[0]),
                item("Quit Agents", lambda *_: self.events.put(("quit",))),
            ),
        )

    def start(self):
        def setup(icon):
            if self.closing.is_set():
                icon.stop()
                return
            icon.visible = True
            self.ready.set()
            if self.closing.is_set():
                icon.stop()
            else:
                self.events.put(("tray_ready",))

        def run():
            try:
                self.icon.run(setup=setup)
            finally:
                self.ready.clear()
                if not self.closing.is_set():
                    self.events.put(("tray_failed",))

        threading.Thread(target=run, daemon=True, name="agents-tray").start()

    def refresh(self, on, hidden, stoppable):
        state = (on, hidden, stoppable)
        self.state = state
        if self.ready.is_set() and self.rendered != state:
            if self.rendered is None or self.rendered[0] != on:
                self.icon.icon = status_image(on)
            self.icon.title = "Agents off" if not on else "Agents on - Esc to stop" if stoppable else "Agents on"
            self.icon.update_menu()
            self.rendered = state

    def close(self):
        self.closing.set()
        if self.ready.is_set():
            self.icon.stop()
