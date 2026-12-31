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
import tkinter as tk

sys.path[:0] = [str(Path(__file__).resolve().parent), str(Path(__file__).resolve().parents[1] / "extensions/windows-desktop")]
import driver  # noqa: E402  Sets DPI awareness, so it must come before any window.
from connect import HOME  # noqa: E402
from controller import Controller  # noqa: E402
from keys import Keys  # noqa: E402
from web import make_server  # noqa: E402

user32 = ctypes.WinDLL("user32", use_last_error=True)
kernel32 = ctypes.WinDLL("kernel32", use_last_error=True)
user32.GetAncestor.restype = wintypes.HWND
user32.GetAncestor.argtypes = [wintypes.HWND, wintypes.UINT]
user32.GetWindowLongPtrW.restype = ctypes.c_ssize_t
user32.GetWindowLongPtrW.argtypes = [wintypes.HWND, ctypes.c_int]
user32.SetWindowLongPtrW.restype = ctypes.c_ssize_t
user32.SetWindowLongPtrW.argtypes = [wintypes.HWND, ctypes.c_int, ctypes.c_ssize_t]
user32.SetWindowDisplayAffinity.argtypes = [wintypes.HWND, wintypes.DWORD]
kernel32.CreateMutexW.restype = wintypes.HANDLE

BLUE, DEEP, GREY = "#4c9dff", "#1f6feb", "#5b6270"
EDGE = {"look": 3, "control": 5}  # Outline thickness in pixels.
LINGER = 1200  # Milliseconds the outline stays after an action, so it does not flicker between steps.
STOPPABLE = 30  # Seconds Esc keeps working after an action, because agents think between steps.


def style(window, click_through):
    """Keeps a window from taking focus. The outline also lets clicks through and stays out of screenshots."""
    window.update_idletasks()
    hwnd = user32.GetAncestor(window.winfo_id(), 2)
    extra = 0x08000000 | 0x80  # NOACTIVATE, TOOLWINDOW
    if click_through:
        extra |= 0x80000 | 0x20  # LAYERED, TRANSPARENT
        user32.SetWindowDisplayAffinity(hwnd, 0x11)  # EXCLUDEFROMCAPTURE
    user32.SetWindowLongPtrW(hwnd, -20, user32.GetWindowLongPtrW(hwnd, -20) | extra)


def monitors():
    with driver.mss.MSS() as screen:
        return sorted(screen.monitors[1:], key=lambda m: not m.get("is_primary", False))


class Outline:
    """Four thin bars around each monitor and a small label. No tint over your work."""

    def __init__(self, root):
        self.root, self.windows, self.shown, self.timer = root, [], None, None

    def show(self, kind, monitor, label):
        if self.timer:
            self.root.after_cancel(self.timer)
            self.timer = None
        if kind == "done":
            self.timer = self.root.after(LINGER, self.hide)
        elif self.shown != (kind, monitor, label):
            self.hide()
            self.shown = (kind, monitor, label)
            screens = monitors()
            for screen in screens if monitor is None else screens[monitor - 1 : monitor]:
                self._frame(screen, EDGE[kind], BLUE if kind == "look" else DEEP, label)

    def _window(self, color, x, y, w=None, h=None):
        window = tk.Toplevel(self.root, bg=color)
        window.withdraw()
        window.overrideredirect(True)
        window.attributes("-topmost", True, "-alpha", 0.85)
        window.geometry(f"+{x}+{y}" if w is None else f"{w}x{h}+{x}+{y}")
        self.windows.append(window)
        return window

    def _frame(self, screen, edge, color, label):
        x, y, w, h = screen["left"], screen["top"], screen["width"], screen["height"]
        bars = [(x, y, w, edge), (x, y + h - edge, w, edge), (x, y, edge, h), (x + w - edge, y, edge, h)]
        new = [self._window(color, *bar) for bar in bars]
        tag = self._window(color, x, y)
        tk.Label(tag, text=f"{label}  ·  Esc to stop" if edge == EDGE["control"] else label, bg=color, fg="white", font=("Segoe UI", 9), padx=10, pady=2).pack()
        tag.update_idletasks()
        tag.geometry(f"+{x + (w - tag.winfo_reqwidth()) // 2}+{y + edge}")
        for window in (*new, tag):
            style(window, click_through=True)
            window.deiconify()

    def hide(self):
        for window in self.windows:
            window.destroy()
        self.windows, self.shown, self.timer = [], None, None


class Button:
    """The switch. Click to change it, drag to move it, right-click to quit."""

    def __init__(self, root, controller, quit_app):
        self.root, self.controller, self.place = root, controller, HOME / "button.json"
        self.stoppable = False
        root.withdraw()  # Shown only once it can no longer take the focus from what you are doing.
        root.overrideredirect(True)
        root.attributes("-topmost", True)
        self.label = tk.Label(root, fg="white", font=("Segoe UI Semibold", 10), padx=14, pady=6, cursor="hand2")
        self.label.pack()
        self.label.bind("<ButtonPress-1>", self._press)
        self.label.bind("<B1-Motion>", self._drag)
        self.label.bind("<ButtonRelease-1>", self._release)
        menu = tk.Menu(root, tearoff=False)
        menu.add_command(label="Quit", command=quit_app)
        self.label.bind("<Button-3>", lambda e: menu.tk_popup(e.x_root, e.y_root))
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
        self.grip, self.moved = (event.x_root - self.root.winfo_x(), event.y_root - self.root.winfo_y()), False
        self.origin = event.x_root, event.y_root

    def _drag(self, event):
        if self.moved or abs(event.x_root - self.origin[0]) + abs(event.y_root - self.origin[1]) > 6:
            self.moved = True
            self.root.geometry(f"+{event.x_root - self.grip[0]}+{event.y_root - self.grip[1]}")

    def _release(self, event):
        if self.moved:
            self.place.write_text(json.dumps([self.root.winfo_x(), self.root.winfo_y()]), "utf-8")
        else:
            self.toggle()

    def toggle(self):
        self.controller.switch(not self.controller.on)
        self.refresh()

    def refresh(self):
        on = self.controller.on
        self.label.config(text="○ Agents off" if not on else "● Esc to stop" if self.stoppable else "● Agents on", bg=DEEP if on else GREY)
        self.root.config(bg=DEEP if on else GREY)


def main():
    HOME.mkdir(parents=True, exist_ok=True)
    # Kept until the process ends. A second start finds it and leaves the first one alone.
    lock = kernel32.CreateMutexW(None, False, "Local\\agent-desktop-" + str(HOME).lower().replace("\\", "/"))
    if not lock or ctypes.get_last_error() == 183:
        return
    sys.stdout = sys.stderr = open(HOME / "app.log", "w", encoding="utf-8", buffering=1)  # There is no console.

    events = queue.Queue()
    controller = Controller(driver, HOME / "screens", lambda *event: events.put(("show", *event)))
    token = secrets.token_urlsafe(32)
    server = make_server(controller, token)
    threading.Thread(target=server.serve_forever, daemon=True).start()

    root = tk.Tk()
    outline = Outline(root)
    state = HOME / "server.json"

    def quit_app():
        controller.switch(False)
        state.unlink(missing_ok=True)
        root.destroy()

    button = Button(root, controller, quit_app)

    def stop():
        """Esc was pressed. Returns whether there was anything to stop."""
        if not controller.on:
            return False
        controller.switch(False)
        events.put(("off",))
        return True

    keys = Keys(stop, lambda: events.put(("hotkey",)))
    keys.start()
    busy, until = False, 0.0

    def pump():
        nonlocal busy, until
        try:
            while True:
                kind, *event = events.get_nowait()
                if kind == "hotkey":
                    button.toggle()
                elif kind == "off":
                    button.refresh()
                else:
                    outline.show(*event)
                    now = time.monotonic()
                    if event[0] == "control" or busy or now < until:
                        busy, until = event[0] != "done", now + STOPPABLE
        except queue.Empty:
            pass
        if not controller.on and outline.shown and not outline.timer:
            outline.hide()
        if not controller.on:
            busy, until = False, 0.0
        stoppable = busy or time.monotonic() < until
        keys.watch(stoppable or keys.holding)
        if stoppable != button.stoppable:
            button.stoppable = stoppable
            button.refresh()
        root.after(40, pump)

    # Written last and in one step, so a client never reads half of it.
    draft = HOME / "server.json.new"
    draft.write_text(json.dumps({"port": server.server_address[1], "token": token, "pid": os.getpid()}), "utf-8")
    draft.replace(state)
    pump()
    root.mainloop()


if __name__ == "__main__":
    main()
