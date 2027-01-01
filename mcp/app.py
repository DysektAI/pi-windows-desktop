"""The desktop app: the Agents button, the outline, the keys, and the server agents talk to."""

import ctypes
from ctypes import wintypes
import json
import os
from pathlib import Path
import queue
import secrets
import sys
import threading
import time
import traceback

sys.path[:0] = [str(Path(__file__).resolve().parent), str(Path(__file__).resolve().parents[1] / "extensions/windows-desktop")]
from connect import HOME  # noqa: E402

try:
    import tkinter as tk
    import driver  # Sets DPI awareness, so it must come before any window.
except Exception:
    # There is no console, and connect.py sends people to this file. Added to it, as another app may be using it.
    HOME.mkdir(parents=True, exist_ok=True)
    with open(HOME / "app.log", "a", encoding="utf-8") as log:
        log.write("The app could not start. Did you install requirements.txt?\n" + traceback.format_exc())
    raise
from controller import Controller  # noqa: E402
from keys import Keys  # noqa: E402
from reader import read  # noqa: E402
from web import make_server  # noqa: E402
from tray import Tray  # noqa: E402

user32 = ctypes.WinDLL("user32", use_last_error=True)
kernel32 = ctypes.WinDLL("kernel32", use_last_error=True)
user32.GetAncestor.restype = wintypes.HWND
user32.GetAncestor.argtypes = [wintypes.HWND, wintypes.UINT]
user32.GetWindowLongPtrW.restype = ctypes.c_ssize_t
user32.GetWindowLongPtrW.argtypes = [wintypes.HWND, ctypes.c_int]
user32.SetWindowLongPtrW.restype = ctypes.c_ssize_t
user32.SetWindowLongPtrW.argtypes = [wintypes.HWND, ctypes.c_int, ctypes.c_ssize_t]
user32.WindowFromPoint.restype = wintypes.HWND
user32.WindowFromPoint.argtypes = [wintypes.POINT]
user32.GetWindowThreadProcessId.argtypes = [wintypes.HWND, ctypes.POINTER(wintypes.DWORD)]
user32.SetWindowDisplayAffinity.argtypes = [wintypes.HWND, wintypes.DWORD]
kernel32.CreateMutexW.restype = wintypes.HANDLE

BLUE, DEEP, GREY = "#4c9dff", "#1f6feb", "#5b6270"
EDGE = {"look": 3, "control": 5}  # Outline thickness in pixels.
# Seconds the outline stays after an action. Agents think between steps, often for 10 to 20 seconds.
# Esc keeps working for as long as the outline of a controlling agent is there.
HOLD = {"look": 20, "control": 45}
RING = 56  # Size of the ring around the pointer.
CLEAR = "#010203"  # Drawn as see-through.


def style(window, click_through):
    """Keeps a window from taking focus. The outline also lets clicks through and stays out of screenshots."""
    window.update_idletasks()
    hwnd = user32.GetAncestor(window.winfo_id(), 2)
    extra = 0x08000000 | 0x80  # NOACTIVATE, TOOLWINDOW
    if click_through:
        extra |= 0x80000 | 0x20  # LAYERED, TRANSPARENT
        user32.SetWindowDisplayAffinity(hwnd, 0x11)  # EXCLUDEFROMCAPTURE
    user32.SetWindowLongPtrW(hwnd, -20, user32.GetWindowLongPtrW(hwnd, -20) | extra)


def own_window_at(x, y):
    """Whether the button or a menu of this app is there. Clicks pass through the outline, so that does not count."""
    owner = wintypes.DWORD()
    user32.GetWindowThreadProcessId(user32.WindowFromPoint(wintypes.POINT(x, y)), ctypes.byref(owner))
    return owner.value == os.getpid()


def monitors():
    with driver.mss.MSS() as screen:
        return sorted(screen.monitors[1:], key=lambda m: not m.get("is_primary", False))


class Outline:
    """Four thin bars around the monitor, a small label and a ring around the pointer.

    They stay while the agent works on a task, also while it thinks, and only the label changes.
    """

    def __init__(self, root):
        self.root, self.windows, self.tags, self.timer = root, [], [], None
        self.kind = self.monitor = self.halo = None
        self.pressed = 0.0

    def show(self, kind, monitor, label):
        if kind == "end":
            return self.hide()
        if kind == "press":
            self.pressed = time.monotonic()
            return
        if kind == "done":
            if self.kind:
                self._say("Thinking")
                self._hide_after(HOLD[self.kind])
            return
        self._hide_after(None)
        # Looking is part of controlling once that has started. Without a monitor, stay where you are.
        kind = "control" if self.kind == "control" else kind
        monitor = monitor or self.monitor
        if (kind, monitor) != (self.kind, self.monitor) or not self.kind:
            self.hide()
            self.kind, self.monitor = kind, monitor
            screens = monitors()
            for screen in screens if monitor is None else screens[monitor - 1 : monitor]:
                self._frame(screen, EDGE[kind], BLUE if kind == "look" else DEEP)
            if kind == "control":
                self._ring()
        self._say(label)

    def _hide_after(self, seconds):
        if self.timer:
            self.root.after_cancel(self.timer)
        self.timer = self.root.after(int(seconds * 1000), self.hide) if seconds else None

    def _window(self, color, x, y, w=None, h=None):
        window = tk.Toplevel(self.root, bg=color)
        window.withdraw()
        window.overrideredirect(True)
        window.attributes("-topmost", True, "-alpha", 0.85)
        window.geometry(f"+{x}+{y}" if w is None else f"{w}x{h}+{x}+{y}")
        self.windows.append(window)
        return window

    def _frame(self, screen, edge, color):
        x, y, w, h = screen["left"], screen["top"], screen["width"], screen["height"]
        bars = [(x, y, w, edge), (x, y + h - edge, w, edge), (x, y, edge, h), (x + w - edge, y, edge, h)]
        for window in [self._window(color, *bar) for bar in bars]:
            style(window, click_through=True)
            window.deiconify()
        tag = self._window(color, x, y)
        text = tk.Label(tag, bg=color, fg="white", font=("Segoe UI", 9), padx=10, pady=2)
        text.pack()
        style(tag, click_through=True)
        self.tags.append((tag, text, x + w // 2, y + edge))

    def _say(self, label):
        for tag, text, middle, top in self.tags:
            text.config(text=f"{label}  ·  Esc to stop" if self.kind == "control" else label)
            tag.update_idletasks()
            tag.geometry(f"+{middle - tag.winfo_reqwidth() // 2}+{top}")
            tag.deiconify()

    def _ring(self):
        self.halo = self._window(CLEAR, 0, 0, RING, RING)
        self.halo.attributes("-transparentcolor", CLEAR)
        self.canvas = tk.Canvas(self.halo, width=RING, height=RING, bg=CLEAR, highlightthickness=0)
        self.canvas.pack()
        self.circle = self.canvas.create_oval(6, 6, RING - 6, RING - 6, outline=DEEP, width=4)
        self.follow()
        style(self.halo, click_through=True)
        self.halo.deiconify()

    def follow(self):
        """Keeps the ring on the pointer. It closes in on the pointer for a moment at each click."""
        if self.halo:
            x, y = driver.get_cursor_position()
            self.halo.geometry(f"+{x - RING // 2}+{y - RING // 2}")
            inset = 18 if time.monotonic() - self.pressed < 0.25 else 6
            self.canvas.coords(self.circle, inset, inset, RING - inset, RING - inset)

    def hide(self):
        self._hide_after(None)
        windows, self.windows, self.tags = self.windows, [], []
        self.kind = self.monitor = self.halo = None
        for window in windows:
            window.destroy()


class Button:
    """The switch. Click to change it, drag to move it, right-click to quit."""

    def __init__(self, root, controller, quit_app):
        self.root, self.controller, self.place = root, controller, HOME / "button.json"
        self.stoppable, self.hidden, self.tray_ready = False, False, False
        self.request = None  # What letting go of the mouse will ask for. Set only by a press on the button.
        root.withdraw()  # Shown only once it can no longer take the focus from what you are doing.
        root.overrideredirect(True)
        root.attributes("-topmost", True)
        self.label = tk.Label(root, fg="white", font=("Segoe UI Semibold", 10), padx=14, pady=6, cursor="hand2")
        self.label.pack()
        self.label.bind("<ButtonPress-1>", self._press)
        self.label.bind("<B1-Motion>", self._drag)
        self.label.bind("<ButtonRelease-1>", self._release)
        self.menu = tk.Menu(root, tearoff=False)
        self.menu.add_command(label="Hide to tray", command=self.toggle_visibility, state="disabled")
        self.menu.add_command(label="Quit", command=quit_app)
        self.label.bind("<Button-3>", lambda e: self.menu.tk_popup(e.x_root, e.y_root))
        self.refresh()
        root.update_idletasks()
        root.geometry("+{}+{}".format(*self._start()))
        style(root, click_through=False)
        root.deiconify()

    def _start(self):
        screens = monitors()
        try:
            x, y = map(int, json.loads(self.place.read_text("utf-8")))
            if any(s["left"] <= x < s["left"] + s["width"] - 20 and s["top"] <= y < s["top"] + s["height"] - 20 for s in screens):
                return x, y
        except (OSError, ValueError, TypeError):
            pass
        main = screens[0]
        return main["left"] + main["width"] - self.root.winfo_reqwidth() - 24, main["top"] + main["height"] - 110

    def _press(self, event):
        # Taken now, so an Esc before the mouse is let go wins.
        self.request = self.controller.switch_request()
        self.grip, self.moved = (event.x_root - self.root.winfo_x(), event.y_root - self.root.winfo_y()), False
        self.origin = event.x_root, event.y_root

    def _drag(self, event):
        if self.moved or abs(event.x_root - self.origin[0]) + abs(event.y_root - self.origin[1]) > 6:
            self.moved = True
            self.root.geometry(f"+{event.x_root - self.grip[0]}+{event.y_root - self.grip[1]}")

    def _release(self, event):
        request, self.request = self.request, None
        if request is None:
            return  # Pressed somewhere else.
        if self.moved:
            self.place.write_text(json.dumps([self.root.winfo_x(), self.root.winfo_y()]), "utf-8")
        else:
            self.controller.apply_switch_request(*request)
            self.refresh()

    def set_tray_ready(self, ready):
        self.tray_ready = ready
        self.menu.entryconfigure(0, state="normal" if ready else "disabled")
        if not ready and self.hidden:
            self.root.deiconify()
            self.hidden = False

    def toggle_visibility(self):
        if self.hidden:
            self.root.deiconify()
            self.hidden = False
        elif self.tray_ready:
            self.root.withdraw()
            self.hidden = True

    def refresh(self):
        on = self.controller.on
        self.label.config(text="○ Agents off" if not on else "● Esc to stop" if self.stoppable else "● Agents on", bg=DEEP if on else GREY)
        self.root.config(bg=DEEP if on else GREY)


def guarded(step, stop, again, seen):
    """Runs one round of the main loop, and always plans the next.

    A fault switches access off: the outline and the keys that stop an agent may not have worked.
    """
    try:
        step()
    except Exception as fault:
        stop()
        if repr(fault) not in seen:  # The same one can come back every round.
            seen.add(repr(fault))
            traceback.print_exc()
    finally:
        again()


def main():
    HOME.mkdir(parents=True, exist_ok=True)
    # Kept until the process ends. A second start finds it and leaves the first one alone.
    lock = kernel32.CreateMutexW(None, False, "Local\\agent-desktop-" + str(HOME).lower().replace("\\", "/"))
    if not lock or ctypes.get_last_error() == 183:
        return
    quit_marker = HOME / "quit.requested"
    # A delayed auto-launch must never undo a deliberate Quit.
    if "--from-connector" in sys.argv and quit_marker.exists():
        return
    sys.stdout = sys.stderr = open(HOME / "app.log", "w", encoding="utf-8", buffering=1)  # There is no console.

    events = queue.Queue()
    controller = Controller(driver, HOME / "screens", lambda *event: events.put(("show", *event)), read=read, own=own_window_at)
    token = secrets.token_urlsafe(32)
    server = make_server(controller, token)
    threading.Thread(target=server.serve_forever, daemon=True).start()

    root = tk.Tk()
    outline = Outline(root)
    state = HOME / "server.json"
    tray = None
    quitting = False

    def quit_app():
        nonlocal quitting
        controller.switch(False)
        button.refresh()
        # Persist the user’s choice before removing the endpoint. A failed write
        # leaves the existing app safely off instead of relaunching unexpectedly.
        quit_marker.touch()
        state.unlink(missing_ok=True)
        if tray is not None:
            try:
                tray.close()
            except Exception:
                traceback.print_exc()
        quitting = True
        root.destroy()

    button = Button(root, controller, quit_app)
    # If the tray cannot start, keep the original floating control available.
    try:
        import pystray
        tray = Tray(events, pystray, lambda desired: events.put(("switch", *controller.switch_request(desired))))
        tray.start()
    except Exception:
        traceback.print_exc()
        tray = None

    def stop():
        """Esc was pressed. Returns whether there was anything to stop."""
        if not controller.stop():
            return False
        events.put(("off",))
        return True

    keys = Keys(stop, lambda: events.put(("switch", *controller.switch_request())))
    keys.start()

    def step():
        try:
            while True:
                kind, *event = events.get_nowait()
                if kind == "switch":
                    controller.apply_switch_request(*event)
                    button.refresh()
                elif kind == "off":
                    button.refresh()
                elif kind == "tray_ready":
                    button.set_tray_ready(True)
                elif kind == "tray_failed":
                    button.set_tray_ready(False)
                elif kind == "visibility":
                    button.toggle_visibility()
                elif kind == "quit":
                    quit_app()
                    return
                else:
                    outline.show(*event)
        except queue.Empty:
            pass
        if not controller.on and outline.kind:
            outline.hide()
        stoppable = outline.kind == "control"
        keys.watch(stoppable or keys.holding)
        if stoppable != button.stoppable:
            button.stoppable = stoppable
            button.refresh()
        if tray is not None:
            tray.refresh(controller.on, button.hidden, stoppable)
        outline.follow()

    faults = set()

    def pump():
        guarded(step, stop, lambda: root.after(15 if outline.halo else 40, pump) if not quitting else None, faults)

    # Written last and in one step, so a client never reads half of it.
    draft = HOME / "server.json.new"
    draft.write_text(json.dumps({"port": server.server_address[1], "token": token, "pid": os.getpid()}), "utf-8")
    draft.replace(state)
    # Only an explicit launch clears a deliberate Quit.
    if "--from-connector" not in sys.argv:
        quit_marker.unlink(missing_ok=True)
    pump()
    root.mainloop()


if __name__ == "__main__":
    main()
