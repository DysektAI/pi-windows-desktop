"""Keyboard control for the user: a hotkey that flips the switch, and Esc to stop an agent.

Esc is only watched while an agent controls the desktop and shortly after. Nothing but Esc is
looked at, and nothing is stored.
"""

import ctypes
from ctypes import wintypes
import sys
import threading

user32 = ctypes.WinDLL("user32", use_last_error=True)
kernel32 = ctypes.WinDLL("kernel32", use_last_error=True)
HOOK = ctypes.WINFUNCTYPE(ctypes.c_ssize_t, ctypes.c_int, wintypes.WPARAM, wintypes.LPARAM)
user32.SetWindowsHookExW.restype = wintypes.HHOOK
user32.SetWindowsHookExW.argtypes = [ctypes.c_int, HOOK, wintypes.HINSTANCE, wintypes.DWORD]
user32.UnhookWindowsHookEx.argtypes = [wintypes.HHOOK]
user32.CallNextHookEx.restype = ctypes.c_ssize_t
user32.CallNextHookEx.argtypes = [wintypes.HHOOK, ctypes.c_int, wintypes.WPARAM, wintypes.LPARAM]
user32.PostThreadMessageW.argtypes = [wintypes.DWORD, wintypes.UINT, wintypes.WPARAM, wintypes.LPARAM]
kernel32.GetModuleHandleW.restype = wintypes.HMODULE
kernel32.GetModuleHandleW.argtypes = [wintypes.LPCWSTR]

ESC, INJECTED = 0x1B, 0x10
KEY_DOWN = (0x100, 0x104)
WM_HOTKEY, WATCH = 0x312, 0x8000


class KeyEvent(ctypes.Structure):
    _fields_ = [("code", wintypes.DWORD), ("scan", wintypes.DWORD), ("flags", wintypes.DWORD),
                ("time", wintypes.DWORD), ("extra", ctypes.c_void_p)]


class Keys(threading.Thread):
    """Runs the message loop Windows needs. `stop` runs inside the key press, so it must be quick."""

    def __init__(self, stop, toggle):
        super().__init__(daemon=True)
        self.stop, self.toggle = stop, toggle
        self.holding = False  # Your Esc is still down, so it must not reach the program below.
        self.watching = False
        self._ready = threading.Event()
        self._hook, self._proc = None, HOOK(self._key)

    def run(self):
        self._thread = kernel32.GetCurrentThreadId()
        message = wintypes.MSG()
        user32.PeekMessageW(ctypes.byref(message), None, 0, 0, 0)  # Creates the message queue.
        self._ready.set()
        if not user32.RegisterHotKey(None, 1, 0x4000 | 0x1 | 0x2, 0x23):  # NOREPEAT, ALT, CTRL, End
            print("Ctrl+Alt+End is taken by another program. Use the button.", file=sys.stderr, flush=True)
        while user32.GetMessageW(ctypes.byref(message), None, 0, 0) > 0:
            if message.message == WM_HOTKEY:
                self.toggle()
            elif message.message == WATCH:
                self._set(bool(message.wParam))

    def watch(self, on):
        if on != self.watching:
            self._ready.wait()
            self.watching = on
            user32.PostThreadMessageW(self._thread, WATCH, int(on), 0)

    def _set(self, on):
        if on and not self._hook:
            self._hook = user32.SetWindowsHookExW(13, self._proc, kernel32.GetModuleHandleW(None), 0)
            if not self._hook:
                print(f"Esc cannot be watched (error {ctypes.get_last_error()}); desktop access stopped.", file=sys.stderr, flush=True)
                self.stop()
        elif not on and self._hook:
            user32.UnhookWindowsHookEx(self._hook)
            self._hook = None

    def _key(self, code, kind, address):
        if code == 0:
            event = KeyEvent.from_address(address)
            # An agent may press Esc to close a dialog. Only a key from a real keyboard counts.
            if event.code == ESC and not event.flags & INJECTED:
                down = kind in KEY_DOWN
                if (down and self.stop()) or self.holding:
                    self.holding = down
                    return 1
        return user32.CallNextHookEx(self._hook, code, kind, address)
