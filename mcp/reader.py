"""Reads the buttons, fields and text of windows through Windows UI Automation, with only ctypes.

The numbers in _call are positions in the COM interfaces of UIAutomationClient.h, which never change.
"""

import ctypes
from ctypes import wintypes
import time

PTR = ctypes.POINTER(ctypes.c_void_p)
INT = ctypes.POINTER(ctypes.c_int)
ole32, oleaut32 = ctypes.OleDLL("ole32"), ctypes.WinDLL("oleaut32")
oleaut32.SysFreeString.argtypes = [ctypes.c_void_p]
user32 = ctypes.WinDLL("user32")

KINDS = {
    50000: "button", 50002: "checkbox", 50003: "combobox", 50004: "field", 50005: "link", 50007: "item", 50011: "menu item",
    50013: "radio button", 50015: "slider", 50016: "spinner", 50019: "tab", 50020: "text", 50024: "tree item", 50029: "row",
    50030: "document", 50031: "button", 50035: "column",
}
VALUES = ("field", "combobox", "document", "slider", "spinner")
NAME, VALUE, TOGGLE, SELECTED = 30005, 30045, 30086, 30079
CACHED = (30001, 30003, NAME, 30010, 30019, 30022, VALUE, TOGGLE, SELECTED)  # Also box, type, enabled, password, offscreen.
ANSWER_MS = 3000  # A window that hangs must not hold up the agent.
_warm = set()  # Browser windows that were read before.


class Guid(ctypes.Structure):
    _fields_ = [("data", ctypes.c_ubyte * 16)]

    def __init__(self, text):
        super().__init__()
        ole32.CLSIDFromString(ctypes.c_wchar_p(text), ctypes.byref(self))


class Variant(ctypes.Structure):
    _fields_ = [("kind", wintypes.WORD), ("pad", wintypes.WORD * 3), ("value", ctypes.c_void_p), ("more", ctypes.c_void_p)]


def _method(this, index, result, *types):
    table = ctypes.cast(ctypes.cast(this, PTR)[0], PTR)
    return ctypes.WINFUNCTYPE(result, ctypes.c_void_p, *types)(table[index])


def _call(this, index, *args, types=()):
    return _method(this, index, ctypes.HRESULT, *types)(this, *args)


def _get(this, index, *args, types=()):
    found = ctypes.c_void_p()
    _call(this, index, *args, ctypes.byref(found), types=(*types, PTR))
    return found


def _free(this):
    if this:
        _method(this, 2, wintypes.ULONG)(this)


def _int(this, index):
    found = ctypes.c_int()
    _call(this, index, ctypes.byref(found), types=(INT,))
    return found.value


def _property(element, which):
    found = Variant()
    _call(element, 12, which, ctypes.byref(found), types=(ctypes.c_int, ctypes.POINTER(Variant)))
    try:
        if found.kind == 8:
            return ctypes.wstring_at(found.value) if found.value else ""
        return (found.value or 0) & 0xFFFF if found.kind in (3, 11) else None
    finally:
        oleaut32.VariantClear(ctypes.byref(found))


def _row(element):
    box = wintypes.RECT()
    _call(element, 75, ctypes.byref(box), types=(ctypes.POINTER(wintypes.RECT),))
    kind, secret = KINDS.get(_int(element, 53)), bool(_int(element, 67))
    if not kind or _int(element, 70) or box.right - box.left < 3 or box.bottom - box.top < 3:
        return None
    return {
        "kind": kind, "name": _property(element, NAME) or "", "box": (box.left, box.top, box.right, box.bottom),
        # A password must never leave this function, whatever the program itself offers.
        "value": "" if secret or kind not in VALUES else _property(element, VALUE) or "",
        "secret": secret, "enabled": bool(_int(element, 60)),
        "checked": kind == "checkbox" and _property(element, TOGGLE) == 1, "selected": bool(_property(element, SELECTED)),
    }


def _read(automation, handle):
    request = condition = root = found = None
    try:
        request, condition = _get(automation, 20), _get(automation, 18)  # The control view leaves out pure layout.
        for which in CACHED:
            _call(request, 3, which, types=(ctypes.c_int,))
        root = _get(automation, 6, handle, types=(wintypes.HWND,))
        # 7 is the element and all below it. One call brings everything, instead of one per property.
        found = _get(root, 8, 7, condition, request, types=(ctypes.c_int, ctypes.c_void_p, ctypes.c_void_p))
        rows = []
        for i in range(_int(found, 3)):
            element = _get(found, 4, i, types=(ctypes.c_int,))
            try:
                rows.append(_row(element))
            finally:
                _free(element)
        return [row for row in rows if row]
    finally:
        for item in (found, root, condition, request):
            _free(item)


def read(handles):
    """The visible controls of these windows, in order. Raises OSError if Windows cannot read them."""
    ole32.CoInitializeEx(None, 0)
    automation = ctypes.c_void_p()
    try:
        ole32.CoCreateInstance(ctypes.byref(Guid("{e22ad333-b25f-460c-83d0-0581107395c9}")), None, 1,
                               ctypes.byref(Guid("{34723aff-0c9d-49d0-9896-7ab52df8cd8a}")), ctypes.byref(automation))
        _call(automation, 63, ANSWER_MS, types=(wintypes.DWORD,))
        rows = []
        for handle in handles:
            name = ctypes.create_unicode_buffer(64)
            user32.GetClassNameW(wintypes.HWND(handle), name, 64)
            if name.value.startswith(("Chrome_WidgetWin", "Mozilla")) and handle not in _warm:
                _read(automation, handle)  # Browsers, and apps built on them, describe a page only once somebody asks.
                _warm.add(handle)
                time.sleep(0.7)
            rows += [row for row in _read(automation, handle) if row not in rows]
        return rows
    finally:
        _free(automation)
        ole32.CoUninitialize()
