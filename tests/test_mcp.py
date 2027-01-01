import base64
import ctypes
from datetime import datetime
import http.client
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
import io
import json
import math
import os
from pathlib import Path
from queue import Queue, Empty
import subprocess
import sys
import tempfile
import threading
import unittest
from unittest.mock import Mock, patch

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "mcp"))
import app  # noqa: E402
import connect  # noqa: E402
import controller  # noqa: E402
import reader  # noqa: E402
from controller import Controller, OFF, OWN, Refused, SCHEMAS, TOOLS  # noqa: E402
from keys import ESC, INJECTED, KeyEvent, Keys  # noqa: E402
from protocol import handle  # noqa: E402
from web import make_server  # noqa: E402
from tray import Tray  # noqa: E402

PNG = base64.b64encode(b"picture").decode()


class FakeDesktop:
    """Two monitors: 2560x1440 in the middle and 1920x1080 to its left."""

    def __init__(self):
        self.VK_MAP = {"enter": 13, "tab": 9, "ctrl": 17, "shift": 16}
        self.at, self.log, self.path = (100, 100), [], []

    front = 1000, 200, 1800, 700

    def front_handles(self):
        return [7]

    def monitor_area(self, index):
        if index > 1:
            raise ValueError("out of range")
        left, width, height = ((0, 2560, 1440), (-1920, 1920, 1080))[index]
        return {"left": left, "top": 0, "width": width, "height": height}

    def front_window(self):
        return self.front

    def capture_screenshot(self, index, limit, area=None):
        if index > 1:
            raise ValueError("out of range")
        left, width, height = ((0, 2560, 1440), (-1920, 1920, 1080))[index]
        if area:
            return {
                "image_b64": PNG, "cropped": True, "width": area[2] - area[0], "height": area[3] - area[1],
                "display_bounds": {"left": area[0], "top": area[1], "width": area[2] - area[0], "height": area[3] - area[1]},
            }
        scale = limit / width
        return {
            "image_b64": PNG, "cropped": False, "width": int(width * scale), "height": int(height * scale),
            "display_bounds": {"left": left, "top": 0, "width": width, "height": height},
        }

    def get_cursor_position(self):
        return self.at

    def set_cursor_position(self, x, y):
        self.at = (x, y)
        self.path.append(self.at)

    def mouse_button(self, button, down):
        self.log.append(("down" if down else "up", button, self.at))

    def mouse_scroll(self, amount):
        self.log.append(("scroll", amount))

    def type_text(self, text):
        self.log.append(("type", text))

    def press_hotkeys(self, keys):
        self.log.append(("keys", keys))

    def list_windows(self):
        return [{"hwnd": 7, "title": "Notes"}]

    def focus_window(self, target):
        return target == "Notes", "No such window"


def row(kind, name, box, **more):
    return {"kind": kind, "name": name, "box": box, "value": "", "secret": False, "enabled": True, "checked": False, "selected": False, **more}


class ControllerTests(unittest.TestCase):
    def setUp(self):
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.folder = Path(folder.name) / "screens"
        self.desktop, self.shown, self.slept = FakeDesktop(), [], 0
        self.on_sleep = lambda: None
        self.control = Controller(self.desktop, self.folder, lambda *e: self.shown.append(e), self._sleep, lambda: self.slept, lambda handles: self.rows)
        self.rows = [row("button", "Save", (1900, 100, 2000, 140))]

    def _sleep(self, seconds):
        self.slept += seconds
        self.on_sleep()

    def run_tool(self, tool, /, **args):
        return self.control.run(tool, args)

    def refused(self, reason, tool, /, **args):
        with self.assertRaises(Refused) as caught:
            self.control.run(tool, args)
        self.assertIn(reason, str(caught.exception))

    def on(self):
        self.control.switch(True)
        self.run_tool("screenshot")

    def test_everything_is_refused_while_off(self):
        self.assertFalse(self.control.on)
        good = {"x": 1, "y": 1, "to_x": 2, "to_y": 2, "amount": 1, "text": "a", "keys": "enter", "window": "Notes",
                "seconds": 1, "steps": [{"tool": "wait", "seconds": 1}], "points": [[1, 1], [2, 2]]}
        for name, schema in SCHEMAS.items():
            with self.subTest(name):
                self.refused(OFF, name, **{k: good[k] for k in schema["required"]})
        self.assertEqual((self.desktop.log, self.desktop.path, self.shown), ([], [], []))

    def test_queued_switch_cannot_undo_stop(self):
        self.control.switch(True)
        delayed_off = self.control.switch_request(False)
        self.assertTrue(self.control.stop())
        self.assertFalse(self.control.apply_switch_request(*delayed_off))
        self.assertFalse(self.control.on)
        delayed_on = self.control.switch_request(True)
        self.control.stop()
        self.assertFalse(self.control.apply_switch_request(*delayed_on))
        self.assertTrue(self.control.apply_switch_request(*self.control.switch_request(True)))
        self.assertTrue(self.control.on)

    def test_agents_cannot_press_the_apps_own_controls(self):
        self.on()
        self.control.own = lambda x, y: (x, y) == self.desktop.at
        for tool, args in (("click", {"x": 5, "y": 5}), ("drag", {"x": 5, "y": 5, "to_x": 50, "to_y": 50}),
                           ("path", {"points": [[5, 5], [6, 5]], "seconds": 20, "hold": True})):
            with self.subTest(tool):
                self.refused(OWN, tool, **args)
        self.assertEqual(self.desktop.log, [])
        self.control.own = lambda x, y: False
        self.run_tool("click", x=5, y=5)
        self.assertEqual([entry[0] for entry in self.desktop.log], ["down", "up"])

    def test_agents_cannot_press_the_switch_hotkey(self):
        self.on()
        self.desktop.VK_MAP.update(dict.fromkeys(("control", "lctrl", "alt", "ralt", "end"), 1))
        for keys in ("ctrl+alt+end", "End+RAlt+LCtrl", "control+alt+shift+end"):
            with self.subTest(keys):
                self.refused(OWN, "press_keys", keys=keys)
        self.assertEqual(self.desktop.log, [])
        self.run_tool("press_keys", keys="ctrl+end")
        self.assertEqual(self.desktop.log, [("keys", ["ctrl", "end"])])

    def test_overlong_path_is_refused_before_any_motion(self):
        self.on()
        points = [[0, 0], [1599, 899]] * 100
        self.refused("duration limit", "path", points=points, smooth=False, seconds=20, hold=True)
        self.assertEqual(self.desktop.log, [])
        self.assertEqual(self.desktop.path, [])

    def test_shifted_key_keeps_modifier_after_cached_lookup(self):
        self.on()
        with patch.object(ctypes.windll.user32, "VkKeyScanW", return_value=0x1BF):
            self.run_tool("press_keys", keys="?")
            self.run_tool("press_keys", keys="?")
        self.assertEqual(self.desktop.log, [("keys", ["shift", "?"]), ("keys", ["shift", "?"])])

    def test_independent_text_is_not_suppressed_by_substring_match(self):
        area = {"left": 0, "top": 0, "width": 100, "height": 100}
        lines = controller._lines([row("text", "$10", (0,0,20,10)), row("text", "$1", (25,0,45,10))], area)
        self.assertEqual(lines, ["10,5 text $10", "35,5 text $1"])

    def test_click_lands_where_the_picture_shows_it(self):
        self.on()
        self.run_tool("click", x=800, y=450)
        self.assertEqual(self.desktop.log, [("down", "left", (1280, 720)), ("up", "left", (1280, 720))])
        self.run_tool("screenshot", monitor=2)
        self.run_tool("click", x=0, y=0, monitor=2, button="right", clicks=2)
        self.assertEqual(self.desktop.log[2:], [("down", "right", (-1920, 0)), ("up", "right", (-1920, 0))] * 2)

    def test_positions_need_a_screenshot_of_that_monitor(self):
        self.control.switch(True)
        self.refused("Take a screenshot of monitor 1 first", "click", x=1, y=1)
        self.on()
        self.refused("Take a screenshot of monitor 2 first", "click", x=1, y=1, monitor=2)
        self.refused("outside", "click", x=1600, y=1)
        self.refused("must be a number", "click", x=float("nan"), y=1)
        self.refused("must be a number", "click", x=True, y=1)
        self.refused("There is no monitor 3", "screenshot", monitor=3)
        self.refused("no input named", "click", x=1, y=1, screen=2)
        self.assertEqual(self.desktop.log, [])

    def test_pointer_moves_slowly_enough_to_follow(self):
        self.on()
        self.run_tool("move", x=1500, y=800)
        self.assertGreater(len(self.desktop.path), 60)
        self.assertGreater(self.slept, 0.8)

    def circle(self, count=12):
        points = [[800 + 300 * math.cos(i * math.tau / count), 450 + 300 * math.sin(i * math.tau / count)] for i in range(count)]
        return [*points, points[0]]

    def test_a_path_is_one_round_even_motion(self):
        self.on()
        self.run_tool("move", x=1100, y=450)
        self.desktop.path.clear()
        self.slept = 0
        self.run_tool("path", points=self.circle(), seconds=2)
        path = self.desktop.path
        self.assertAlmostEqual(self.slept, 2.2, delta=0.1)  # No pause anywhere, only the way to its start.
        for x, y in path:
            self.assertAlmostEqual(math.dist((x, y), (1280, 720)), 480, delta=3)
        steps = [math.dist(a, b) for a, b in zip(path, path[1:])]
        middle = steps[len(steps) // 4 : -len(steps) // 4]
        self.assertLess(max(middle) - min(middle), 3)
        self.assertLess(max(steps), 20)
        self.assertEqual(self.desktop.log, [])

    def test_a_slow_moment_does_not_change_the_speed(self):
        self.on()
        self.control.clock = lambda: self.slept * 2  # Every wait takes twice as long as asked.
        self.run_tool("path", points=self.circle(), seconds=4)
        self.assertLess(self.slept, 3)

    def test_a_path_cannot_be_too_fast_to_follow(self):
        self.on()
        self.run_tool("move", x=1100, y=450)
        self.slept = 0
        self.run_tool("path", points=self.circle(), seconds=0.01)
        self.assertGreater(self.slept, 0.7)

    def test_a_path_can_have_corners(self):
        self.on()
        self.run_tool("path", points=[[100, 100], [900, 100], [900, 500]], smooth=False, hold=True)
        self.assertLessEqual(max(x for x, _ in self.desktop.path), 1441)
        self.assertEqual([e[0] for e in self.desktop.log], ["down", "up"])
        self.assertEqual(self.desktop.log[1][2], (1440, 800))

    def test_a_bad_path_moves_nothing(self):
        self.on()
        self.refused("a list of 2 to", "path", points=[[1, 1]])
        self.refused("must look like [x, y]", "path", points=[[1, 1], [2]])
        self.refused("must be a number", "path", points=[[1, 1], [2, "a"]])
        self.refused("outside", "path", points=[[1, 1], [9999, 1]])
        self.refused("true or false", "path", points=[[1, 1], [2, 2]], hold="yes")
        self.refused("at most 20", "path", points=[[1, 1], [2, 2]], seconds=21)
        self.assertEqual((self.desktop.path, self.desktop.log), ([], []))

    def test_a_path_that_stands_still_ends(self):
        self.on()
        self.run_tool("path", points=[[5, 5], [5, 5]], seconds=1)
        self.assertEqual(self.desktop.at, (8, 8))

    def test_switching_off_or_grabbing_the_mouse_ends_a_path(self):
        self.on()

        def off():
            if self.desktop.log and self.slept > 2 and self.control.on:
                self.control.switch(False)
                self.moved = len(self.desktop.path)

        self.on_sleep = off
        self.refused("turned desktop access off", "path", points=self.circle(), seconds=5, hold=True)
        self.assertEqual(len(self.desktop.path), self.moved)
        self.assertEqual([e[0] for e in self.desktop.log], ["down", "up"])
        self.on_sleep = lambda: None
        self.on()
        count = len(self.desktop.path)

        def grab():
            if len(self.desktop.path) == count + 60:
                self.desktop.at = (5, 900)

        self.on_sleep = grab
        self.refused("the user is moving the mouse", "path", points=self.circle(), seconds=5)

    def test_moving_the_mouse_stops_the_agent(self):
        self.on()

        def grab():
            if len(self.desktop.path) == 10:
                self.desktop.at = (5, 900)

        self.on_sleep = grab
        self.refused("the user is moving the mouse", "click", x=1500, y=800)
        self.assertEqual(self.desktop.log, [])

    def test_moving_the_mouse_just_before_the_click_stops_it(self):
        self.on()
        target = (1280, 720)

        def grab():
            if self.desktop.at == target:
                self.desktop.at = (1300, 720)

        self.on_sleep = grab
        self.refused("the user is moving the mouse", "click", x=800, y=450)
        self.assertEqual(self.desktop.log, [])

    def test_a_stopped_drag_lets_go_of_the_button(self):
        self.on()

        def off():
            if self.desktop.log and len(self.desktop.path) > 40:
                self.control.switch(False)

        self.on_sleep = off
        self.refused("Stopped", "drag", x=10, y=10, to_x=1500, to_y=800)
        self.assertEqual([entry[0] for entry in self.desktop.log], ["down", "up"])

    def test_switching_off_stops_typing_even_if_switched_on_again(self):
        self.on()

        def flick():
            if len(self.desktop.log) == 3:
                self.control.switch(False)
                self.control.switch(True)

        self.on_sleep = flick
        self.refused("Stopped", "type_text", text="abcdefgh")
        self.assertEqual(len(self.desktop.log), 3)

    def test_a_picture_taken_while_switching_off_is_not_handed_over(self):
        self.control.switch(True)
        real = self.desktop.capture_screenshot

        def capture(*args):
            self.control.switch(False)
            return real(*args)

        self.desktop.capture_screenshot = capture
        self.refused("Stopped", "screenshot", **{"as": "file"})
        self.assertEqual(list(self.folder.glob("*")), [])

    def test_typing_presses_real_enter_and_tab(self):
        self.on()
        self.run_tool("type_text", text="a\tb\r\n")
        self.assertEqual(self.desktop.log, [("type", "a"), ("keys", ["tab"]), ("type", "b"), ("keys", ["enter"])])

    def test_unknown_keys_press_nothing(self):
        self.on()
        self.refused('no key named "bogus"', "press_keys", keys="ctrl+bogus")
        self.assertEqual(self.desktop.log, [])
        self.run_tool("press_keys", keys="Ctrl+Shift+T")
        self.assertEqual(self.desktop.log, [("keys", ["ctrl", "shift", "t"])])

    @patch.object(controller, "KEEP_FILES", 5)
    @patch.object(controller, "datetime")
    def test_only_the_newest_pictures_stay(self, clock):
        clock.now.return_value = datetime(2027, 1, 1)  # Same clock tick for every screenshot.
        self.control.switch(True)
        for _ in range(8):
            item, link = self.run_tool("screenshot", **{"as": "file"})
        files = sorted(self.folder.glob("*"))
        self.assertEqual(len(files), 5)
        self.assertIn(str(files[-1]), item["text"])
        self.assertEqual(files[-1].read_bytes(), b"picture")
        self.assertEqual((link["type"], link["uri"]), ("resource_link", files[-1].as_uri()))
        # A chat may still show them.
        self.control.switch(False)
        self.assertEqual(sorted(self.folder.glob("*")), files)

    def test_a_picture_saved_while_switching_off_is_removed(self):
        self.control.switch(True)
        real = Path.write_bytes

        def write(path, data):
            self.control.switch(False)
            return real(path, data)

        with patch.object(Path, "write_bytes", write):
            self.refused("Stopped", "screenshot", **{"as": "file"})
        self.assertEqual(list(self.folder.glob("*")), [])

    def test_no_click_after_switching_off_in_the_last_wait(self):
        self.on()
        self.on_sleep = lambda: self.desktop.at == (1280, 720) and self.control.switch(False)
        self.refused("Stopped", "click", x=800, y=450)
        self.assertEqual(self.desktop.log, [])

    def test_switching_off_stops_the_second_click(self):
        self.on()
        self.on_sleep = lambda: len(self.desktop.log) == 2 and self.control.switch(False)
        self.refused("Stopped", "click", x=800, y=450, clicks=2)
        self.assertEqual([e[0] for e in self.desktop.log], ["down", "up"])

    def test_an_action_that_waited_through_off_and_on_does_not_run(self):
        self.on()
        self.control._busy.acquire()
        result = []

        def ask():
            try:
                self.run_tool("press_keys", keys="enter")
            except Refused as reason:
                result.append(str(reason))

        waiting = threading.Thread(target=ask)
        real = self.control._busy
        reached = threading.Event()

        class Lock:
            def __enter__(self):
                reached.set()
                real.acquire()

            def __exit__(self, *_):
                real.release()

        self.control._busy = Lock()
        waiting.start()
        reached.wait(5)
        self.control.switch(False)
        self.control.switch(True)
        real.release()
        waiting.join(5)
        self.assertIn("Stopped", result[0])
        self.assertEqual(self.desktop.log, [])

    def test_look_returns_the_result_with_the_action(self):
        self.on()
        content = self.run_tool("press_keys", keys="enter", look="image")
        self.assertEqual([c["type"] for c in content], ["text", "image", "text"])

    def test_outline_always_ends(self):
        self.on()
        self.refused("outside", "click", x=9999, y=1)
        self.run_tool("click", x=5, y=5)
        self.assertEqual([e[0] for e in self.shown], ["look", "done", "done", "control", "press", "done"])
        self.run_tool("finish")
        self.assertEqual([e[0] for e in self.shown[-2:]], ["end", "done"])

    def test_steps_run_in_order_and_return_what_they_saw(self):
        self.on()
        content = self.run_tool("steps", steps=[
            {"tool": "click", "x": 800, "y": 450}, {"tool": "wait", "seconds": 1}, {"tool": "type_text", "text": "a", "look": "image"},
        ])
        self.assertEqual([e[:2] for e in self.desktop.log], [("down", "left"), ("up", "left"), ("type", "a")])
        self.assertEqual([c["type"] for c in content], ["text", "text", "text", "image", "text"])

    def test_a_window_picture_moves_the_origin_for_the_next_call(self):
        self.on()
        text = self.run_tool("click", x=800, y=450, look="image", area="window")[-1]["text"]
        self.assertIn("Only the window in front, on monitor 1, 800x500", text)
        self.run_tool("click", x=10, y=20)
        self.assertEqual(self.desktop.log[-1][2], (1010, 220))
        self.refused("outside the 800x500", "click", x=900, y=20)
        self.assertNotIn("Only", self.run_tool("screenshot")[-1]["text"])
        self.run_tool("click", x=800, y=450)
        self.assertEqual(self.desktop.log[-1][2], (1280, 720))

    def test_positions_in_one_call_are_all_from_the_picture_before_it(self):
        self.on()
        click = {"tool": "click", "x": 800, "y": 450}
        self.run_tool("steps", steps=[{**click, "look": "image", "area": "window"}, click])
        self.assertEqual([e[2] for e in self.desktop.log if e[0] == "down"], [(1280, 720)] * 2)
        self.run_tool("click", x=10, y=20)
        self.assertEqual(self.desktop.log[-1][2], (1010, 220))

    def test_a_picture_the_agent_never_got_changes_nothing(self):
        self.on()
        self.refused("Stopped at step 2", "steps", steps=[
            {"tool": "screenshot", "area": "window"}, {"tool": "focus_window", "window": "Nothing"},
        ])
        self.run_tool("list_windows")  # Nor may a later call that works bring it back.
        self.run_tool("click", x=800, y=450)
        self.assertEqual(self.desktop.log[-1][2], (1280, 720))

    def test_reading_gives_positions_that_can_be_clicked(self):
        self.on()
        text = self.run_tool("click", x=800, y=450, look="text")[-1]["text"]
        self.assertIn("\n1950,120 button Save", text)
        self.run_tool("click", x=1950, y=120)
        self.assertEqual(self.desktop.log[-1][2], (1950, 120))
        self.rows = [row("button", "Left", (-1920, 10, -1900, 30))]
        self.assertIn("\n10,20 button Left", self.run_tool("screenshot", monitor=2, **{"as": "text"})[0]["text"])
        self.run_tool("click", x=10, y=20, monitor=2)
        self.assertEqual(self.desktop.log[-1][2], (-1910, 20))

    def test_nothing_to_read_keeps_the_earlier_positions(self):
        self.on()
        def fail(handles):
            raise OSError("hangs")
        for self.control.read in (lambda handles: [], lambda handles: [row("button", "Far", (5000, 0, 5100, 50))], fail):
            self.assertIn("Take a screenshot instead", self.run_tool("screenshot", **{"as": "text"})[0]["text"])
        self.run_tool("click", x=800, y=450)
        self.assertEqual(self.desktop.log[-1][2], (1280, 720))

    def test_text_read_while_switching_off_is_not_handed_over(self):
        self.on()
        def read(handles):
            self.control.switch(False)
            return self.rows
        self.control.read = read
        self.refused("Stopped", "screenshot", **{"as": "text"})

    def test_lines_are_short_and_say_what_state_things_are_in(self):
        area, box = {"left": 0, "top": 0, "width": 100, "height": 100}, (0, 0, 20, 10)
        lines = controller._lines([
            row("tab", "Notes. Modified.", box, selected=True), row("text", "Notes", box), row("text", "", box),
            row("field", "Name", box, value="a\nb" + "c" * 400), row("field", "", box, secret=True),
            row("checkbox", "Agree", box, checked=True, enabled=False),
        ], area)
        self.assertEqual(lines[0], "10,5 tab Notes. Modified. (selected)")
        self.assertTrue(lines[1].startswith('10,5 field Name = "a\\nbc') and lines[1].endswith('c…"') and len(lines[1]) < 340)
        self.assertEqual(lines[2:], ["10,5 field (password)", "10,5 checkbox Agree (checked, disabled)"])
        self.rows = [row("button", f"B{i}", box) for i in range(controller.MAX_LINES + 5)]
        self.on()
        text = self.run_tool("screenshot", **{"as": "text"})[0]["text"]
        self.assertTrue(text.endswith("\n5 more are not shown."))
        self.assertEqual(text.count(" button "), controller.MAX_LINES)

    def test_a_password_is_never_read(self):
        for secret in (1, 0):
            numbers = {53: 50004, 60: 1, 67: secret, 70: 0}
            def call(element, index, box, types=()):
                box._obj.right = box._obj.bottom = 50
            with patch.object(reader, "_int", lambda e, i: numbers[i]), patch.object(reader, "_call", call), \
                    patch.object(reader, "_property", lambda e, p: {reader.NAME: "Key", reader.VALUE: "hunter2"}.get(p, 0)):
                self.assertEqual(reader._row(None)["value"], "" if secret else "hunter2")

    def test_the_start_of_each_description_names_every_input(self):
        for tool in TOOLS:
            with self.subTest(tool["name"]):
                start = tool["description"][:160].partition(")")[0]
                names = [part.split("=")[0].rstrip("?") for part in start.lstrip("(").split(", ") if part]
                self.assertEqual(names, list(tool["inputSchema"]["properties"]))

    def test_a_mistake_in_any_step_does_nothing(self):
        self.on()
        good = {"tool": "type_text", "text": "a"}
        self.refused("no input named speed", "steps", steps=[good, {"tool": "wait", "seconds": 1, "speed": 2}])
        self.refused("no tool named fly", "steps", steps=[good, {"tool": "fly"}])
        self.refused("must look like", "steps", steps=[good, {"tool": "steps", "steps": [good]}])
        self.refused("list of 1 to", "steps", steps=[])
        self.refused("list of 1 to", "steps", steps=[good] * (controller.MAX_STEPS + 1))
        self.assertEqual(self.desktop.log, [])

    def test_steps_stop_where_one_fails(self):
        self.on()
        typed = {"tool": "type_text", "text": "a"}
        self.refused("Stopped at step 2 of 3 (click)", "steps", steps=[typed, {"tool": "click", "x": 9999, "y": 1}, typed])
        self.assertEqual(self.desktop.log, [("type", "a")])

    def test_steps_end_before_the_client_gives_up(self):
        self.on()
        self.refused("in a new one", "steps", steps=[{"tool": "wait", "seconds": 10}] * 20)
        self.assertLess(self.slept, 80)

    def test_switching_off_stops_the_remaining_steps(self):
        self.on()
        self.on_sleep = lambda: self.control.switch(False)
        self.refused("turned desktop access off", "steps", steps=[{"tool": "type_text", "text": "ab"}, {"tool": "type_text", "text": "c"}])
        self.assertEqual(self.desktop.log, [("type", "a")])


class OutlineTests(unittest.TestCase):
    """What the outline does over a task, without drawing it."""

    def setUp(self):
        self.timers, self.drawn, self.said = {}, [], []
        root = Mock()
        root.after.side_effect = lambda ms, run: self.timers.update({len(self.drawn) + ms: run}) or len(self.drawn) + ms
        root.after_cancel.side_effect = self.timers.pop
        self.outline = app.Outline(root)
        for name in ("_frame", "_ring"):
            setattr(self.outline, name, lambda *a, n=name: self.drawn.append(n))
        self.outline._say = self.said.append
        screens = patch("app.monitors", lambda: ["main", "left"])
        screens.start()
        self.addCleanup(screens.stop)

    def test_it_stays_while_the_agent_thinks(self):
        self.outline.show("control", 1, "Clicking")
        drawn = list(self.drawn)
        for event in (("press", None, ""), ("done", None, ""), ("look", 1, "Looking"), ("done", None, ""), ("control", None, "Typing")):
            self.outline.show(*event)
            self.assertEqual(self.outline.kind, "control")
        self.assertEqual(self.drawn, drawn)
        self.assertEqual(self.said, ["Clicking", "Thinking", "Looking", "Thinking", "Typing"])
        self.assertEqual(self.timers, {})

    def test_it_goes_away_when_the_agent_finishes_or_is_gone(self):
        self.outline.show("control", 1, "Clicking")
        self.outline.show("done", None, "")
        self.assertEqual(len(self.timers), 1)
        next(iter(self.timers.values()))()
        self.assertIsNone(self.outline.kind)
        self.outline.show("control", 1, "Clicking")
        self.outline.show("end", None, "")
        self.outline.show("done", None, "")
        self.assertIsNone(self.outline.kind)
        self.assertEqual(self.timers, {})


class AppTests(unittest.TestCase):
    def test_a_fault_switches_access_off_and_the_loop_goes_on(self):
        stop, again, seen = Mock(), Mock(), set()
        app.guarded(lambda: None, stop, again, seen)
        self.assertEqual((stop.call_count, again.call_count), (0, 1))
        with patch("sys.stderr", io.StringIO()) as log:
            for _ in range(3):
                app.guarded(Mock(side_effect=OSError("no window")), stop, again, seen)
        self.assertEqual((stop.call_count, again.call_count), (3, 4))
        self.assertEqual(log.getvalue().count("Traceback"), 1)

    def test_a_window_that_will_not_close_does_not_stay_known(self):
        outline = app.Outline(Mock())
        outline.windows, outline.kind = [Mock(destroy=Mock(side_effect=RuntimeError))], "control"
        with self.assertRaises(RuntimeError):
            outline.hide()
        self.assertEqual((outline.windows, outline.kind), ([], None))

    def test_a_start_without_the_requirements_leaves_a_log(self):
        with tempfile.TemporaryDirectory() as folder:
            Path(folder, "mss.py").write_text("raise ImportError('mss is missing')", "utf-8")
            home = Path(folder, "home")
            done = subprocess.run(
                [sys.executable, "-B", app.__file__], capture_output=True, timeout=30,
                env={**os.environ, "PYTHONPATH": folder, "AGENT_DESKTOP_HOME": str(home)},
            )
            self.assertNotEqual(done.returncode, 0)
            self.assertIn("mss is missing", (home / "app.log").read_text("utf-8") if home.exists() else "no log")


class ButtonTests(unittest.TestCase):
    def setUp(self):
        self.control = Controller(FakeDesktop(), "unused")
        self.button = app.Button.__new__(app.Button)
        self.button.root, self.button.label, self.button.place = Mock(), Mock(), Mock()
        self.button.root.winfo_x.return_value = self.button.root.winfo_y.return_value = 0
        self.button.controller, self.button.stoppable, self.button.request = self.control, False, None
        self.at = Mock(x_root=5, y_root=5)

    def test_a_click_flips_the_switch(self):
        for on in (True, False):
            self.button._press(self.at)
            self.button._release(self.at)
            self.assertEqual(self.control.on, on)

    def test_letting_go_after_esc_keeps_access_off(self):
        self.control.switch(True)
        self.button._press(self.at)
        self.assertTrue(self.control.stop())
        self.button._release(self.at)
        self.assertFalse(self.control.on)

    def test_letting_go_without_a_press_on_the_button_changes_nothing(self):
        self.button.moved = False
        self.button._release(self.at)
        self.assertFalse(self.control.on)

    def test_dragging_moves_the_button_only(self):
        self.button._press(self.at)
        self.button._drag(Mock(x_root=50, y_root=50))
        self.button._release(self.at)
        self.assertFalse(self.control.on)
        self.button.place.write_text.assert_called_once()


class OwnWindowTests(unittest.TestCase):
    def test_the_button_counts_and_the_click_through_ring_does_not(self):
        root = app.tk.Tk()
        self.addCleanup(root.destroy)
        root.overrideredirect(True)
        root.attributes("-topmost", True)
        screen = app.monitors()[0]
        x, y = screen["left"] + 200, screen["top"] + 200
        root.geometry(f"60x60+{x}+{y}")
        app.style(root, click_through=False)
        root.update()
        self.assertTrue(app.own_window_at(x + 30, y + 30))
        root.withdraw()
        ring = app.Outline(root)._window("red", x, y, 60, 60)
        app.style(ring, click_through=True)
        ring.deiconify()
        root.update()
        self.assertTrue(ring.winfo_viewable())
        self.assertFalse(app.own_window_at(x + 30, y + 30))


class EscTests(unittest.TestCase):
    def setUp(self):
        self.on, self.stops = True, 0
        self.keys = Keys(self.stop, lambda: None)

    def stop(self):
        was, self.on = self.on, False
        self.stops += was
        return was

    def press(self, kind=0x100, code=ESC, flags=0):
        """Returns whether the key was kept from the program below."""
        event = KeyEvent(code=code, flags=flags)
        with patch("keys.user32") as user32:
            user32.CallNextHookEx.return_value = 0
            return self.keys._key(0, kind, ctypes.addressof(event)) == 1

    def test_your_esc_stops_the_agent_and_goes_no_further(self):
        self.assertTrue(self.press())
        self.assertEqual(self.stops, 1)
        self.assertTrue(self.press())  # Held down: Windows repeats it.
        self.assertTrue(self.press(0x101))
        self.assertFalse(self.press())  # The next one is an ordinary Esc again.
        self.assertEqual(self.stops, 1)

    def test_failed_esc_hook_stops_access(self):
        with patch("keys.user32") as user32, patch("keys.kernel32") as kernel32, patch("sys.stderr", io.StringIO()):
            user32.SetWindowsHookExW.return_value = None
            self.keys._set(True)
        self.assertFalse(self.on)
        self.assertEqual(self.stops, 1)

    def test_other_keys_and_the_agents_own_esc_pass(self):
        self.assertFalse(self.press(flags=INJECTED))
        self.assertFalse(self.press(code=0x41))
        self.assertFalse(self.press(0x101))
        self.assertEqual(self.stops, 0)


class TrayTests(unittest.TestCase):
    def test_menu_routes_visibility_toggle_and_quit_to_tk(self):
        events = Queue()
        backend = Mock()
        tray = Tray(events, backend, lambda desired: events.put(("switch", desired)))
        menu_items = backend.Menu.call_args.args
        self.assertEqual(len(menu_items), 4)
        tray.ready.set()
        tray.refresh(True, False, True)
        self.assertEqual(tray.icon.title, "Agents on - Esc to stop")
        self.assertEqual(backend.MenuItem.call_args_list[0].args[0](None), "Hide floating button")
        backend.MenuItem.call_args_list[0].args[1]()
        self.assertEqual(events.get_nowait(), ("visibility",))
        tray.refresh(True, True, False)
        self.assertEqual(backend.MenuItem.call_args_list[0].args[0](None), "Show floating button")
        self.assertEqual(backend.MenuItem.call_args_list[2].args[0], "Turn Agents off")
        self.assertTrue(backend.MenuItem.call_args_list[2].kwargs["visible"](None))
        self.assertFalse(backend.MenuItem.call_args_list[1].kwargs["visible"](None))
        backend.MenuItem.call_args_list[2].args[1]()
        self.assertEqual(events.get_nowait(), ("switch", False))
        backend.MenuItem.call_args_list[3].args[1]()
        self.assertEqual(events.get_nowait(), ("quit",))
        tray.refresh(False, True, False)
        self.assertEqual(tray.icon.title, "Agents off")
        tray.close()
        tray.icon.stop.assert_called_once()

    def test_hidden_button_does_not_change_access_and_recovers_on_tray_failure(self):
        button = app.Button.__new__(app.Button)
        button.root, button.menu, button.controller = Mock(), Mock(), Mock()
        button.hidden, button.tray_ready = False, False
        button.toggle_visibility()
        button.root.withdraw.assert_not_called()
        button.set_tray_ready(True)
        button.toggle_visibility()
        self.assertTrue(button.hidden)
        button.root.withdraw.assert_called_once()
        button.set_tray_ready(False)
        self.assertFalse(button.hidden)
        button.root.deiconify.assert_called_once()
        button.controller.switch.assert_not_called()


class ConnectTests(unittest.TestCase):
    def test_deliberate_quit_does_not_restart_on_any_client_request(self):
        with tempfile.TemporaryDirectory() as folder, patch("connect.HOME", Path(folder)):
            Path(folder, "quit.requested").touch()
            with patch("connect.running") as running, patch("connect.subprocess.Popen") as start:
                self.assertFalse(connect.ensure_app())
                running.assert_not_called()
                start.assert_not_called()
            out = io.BytesIO()
            request = b'{"id":1,"method":"ping"}\n'
            with patch("sys.stdin", Mock(buffer=[request])), patch("sys.stdout", Mock(buffer=out)):
                connect.main()
            self.assertIn("user quit Agents", json.loads(out.getvalue())["error"]["message"])

    def test_delayed_auto_start_cannot_clear_the_quit_marker(self):
        with tempfile.TemporaryDirectory() as folder:
            marker = Path(folder, "quit.requested")
            marker.touch()
            done = subprocess.run([sys.executable, "-B", app.__file__, "--from-connector"],
                capture_output=True, timeout=10, env={**os.environ, "AGENT_DESKTOP_HOME": folder})
            self.assertEqual(done.returncode, 0)
            self.assertTrue(marker.exists())
            self.assertFalse(Path(folder, "server.json").exists())

    def test_clients_are_told_once_to_ask_for_the_tools_again(self):
        ask = ["initialize", "tools/list", "tools/list", "tools/call"]
        lines = [json.dumps({"jsonrpc": "2.0", "id": i, "method": m}).encode() + b"\n" for i, m in enumerate(ask)]
        out = io.BytesIO()
        answer = lambda line: json.dumps({"id": json.loads(line)["id"]}).encode()  # noqa: E731
        with patch("connect.send", answer), patch("connect.ensure_app", lambda: True), \
                patch("sys.stdin", Mock(buffer=lines)), patch("sys.stdout", Mock(buffer=out)):
            connect.main()
        got = [json.loads(line) for line in out.getvalue().splitlines()]
        self.assertEqual([m.get("id", m.get("method")) for m in got], [0, 1, "notifications/tools/list_changed", 2, 3])


class GreetingTests(unittest.TestCase):
    """The connector talks only to the app that wrote server.json."""

    PING = b'{"jsonrpc":"2.0","id":1,"method":"ping"}'

    def setUp(self):
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        home = patch("connect.HOME", Path(folder.name))
        home.start()
        self.addCleanup(home.stop)

    def serve(self, server):
        Path(connect.HOME, "server.json").write_text(json.dumps({"port": server.server_address[1], "token": "secret"}), "utf-8")
        threading.Thread(target=server.serve_forever, daemon=True).start()
        self.addCleanup(server.server_close)
        self.addCleanup(server.shutdown)

    def stranger(self, answer):
        """Another program on the port. Collects everything it is sent, and says yes to every message."""
        got = []

        class Handler(BaseHTTPRequestHandler):
            protocol_version = "HTTP/1.1"

            def log_message(self, *args):
                pass

            def do_GET(self):
                got.append((self.command, str(self.headers), b""))
                status, body, close = answer(self.headers.get("X-Desktop-Nonce", ""))
                self.send_response(status)
                self.send_header("Content-Length", str(len(body)))
                self.end_headers()
                self.wfile.write(body)
                self.close_connection = close

            def do_POST(self):
                got.append((self.command, str(self.headers), self.rfile.read(int(self.headers["Content-Length"]))))
                self.send_response(200)
                self.send_header("Content-Length", "2")
                self.end_headers()
                self.wfile.write(b"{}")

        server = ThreadingHTTPServer(("127.0.0.1", 0), Handler)
        server.daemon_threads = True
        self.serve(server)
        return got

    def test_the_real_app_is_reached(self):
        self.serve(make_server(Controller(FakeDesktop(), "unused"), "secret"))
        self.assertEqual(json.loads(connect.send(self.PING, timeout=5))["result"], {})
        self.assertTrue(connect.running())

    def test_a_stranger_gets_neither_the_message_nor_the_token(self):
        for name, answer in (("guess", lambda nonce: (200, b"0" * 64, False)), ("echo", lambda nonce: (200, nonce.encode(), False)),
                             ("other token", lambda nonce: (200, connect.proof("other", nonce).encode(), False)),
                             ("empty", lambda nonce: (200, b"", False)), ("refusal", lambda nonce: (403, b"", False))):
            with self.subTest(name):
                got = self.stranger(answer)
                with self.assertRaises(OSError):
                    connect.send(self.PING, timeout=5)
                self.assertFalse(connect.running())
                self.assertEqual({command for command, _, _ in got}, {"GET"})
                self.assertNotIn("secret", "".join(headers for _, headers, _ in got))

    def test_the_message_never_goes_over_a_second_connection(self):
        # The app answers and goes away. Whoever has the port next has proved nothing.
        got = self.stranger(lambda nonce: (200, connect.proof("secret", nonce).encode(), True))
        greet = connect.greet
        with patch("connect.greet", lambda link, token: (greet(link, token), link.close())), self.assertRaises(http.client.NotConnected):
            connect.send(self.PING, timeout=5)
        self.assertEqual([command for command, _, _ in got], ["GET"])

    def test_the_app_answers_only_a_proper_greeting(self):
        server = make_server(Controller(FakeDesktop(), "unused"), "secret")
        self.serve(server)
        nonce = "a" * 64
        for path, headers, status in (("/hello", {"X-Desktop-Nonce": nonce}, 200), ("/hello", {}, 405), ("/hello", {"X-Desktop-Nonce": "short"}, 405),
                                      ("/hello", {"X-Desktop-Nonce": nonce, "Origin": "http://127.0.0.1"}, 405), ("/mcp", {"X-Desktop-Nonce": nonce}, 405)):
            with self.subTest(path=path, headers=headers):
                link = http.client.HTTPConnection(*server.server_address, timeout=5)
                link.request("GET", path, headers=headers)
                reply = link.getresponse()
                body = reply.read()
                self.assertEqual((reply.status, body), (status, connect.proof("secret", nonce).encode() if status == 200 else b""))
                self.assertNotIn(b"secret", body)
                link.close()


class ProtocolTests(unittest.TestCase):
    def setUp(self):
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.control = Controller(FakeDesktop(), folder.name, sleep=lambda s: None)

    def ask(self, method, **params):
        return handle(self.control, {"jsonrpc": "2.0", "id": 1, "method": method, "params": params})

    def test_handshake_and_tools(self):
        self.assertEqual(self.ask("initialize", protocolVersion="2025-06-18")["result"]["protocolVersion"], "2025-06-18")
        self.assertEqual(self.ask("initialize", protocolVersion="1999")["result"]["protocolVersion"], "2025-11-25")
        self.assertEqual(self.ask("tools/list")["result"]["tools"], TOOLS)
        self.assertIsNone(handle(self.control, {"jsonrpc": "2.0", "method": "notifications/initialized"}))
        self.assertEqual(self.ask("nope")["error"]["code"], -32601)

    def test_invalid_empty_params_or_arguments_do_not_dispatch(self):
        self.control.switch(True)
        for bad in ([], False, 0, "", None):
            response = handle(self.control, {"id": 1, "method": "ping", "params": bad})
            self.assertEqual(response["error"]["code"], -32602)
            response = self.ask("tools/call", name="screenshot", arguments=bad)
            self.assertEqual(response["error"]["code"], -32602)
        self.assertEqual(self.control._client_views, {})

    def test_no_tool_can_turn_access_on(self):
        for name in ("switch", "on", "_look", "run", "enable"):
            self.assertTrue(self.ask("tools/call", name=name, arguments={})["result"]["isError"])
        self.assertFalse(self.control.on)

    def test_off_is_a_readable_result(self):
        result = self.ask("tools/call", name="screenshot", arguments={})["result"]
        self.assertTrue(result["isError"])
        self.assertIn("Agents button", result["content"][0]["text"])

    def test_two_connectors_keep_their_own_coordinates_and_off_clears_both(self):
        server = make_server(self.control, "secret")
        threading.Thread(target=server.serve_forever, daemon=True).start()
        self.addCleanup(server.server_close)
        self.addCleanup(server.shutdown)
        a, b = "a" * 32, "b" * 32

        def call(client, name, **args):
            link = http.client.HTTPConnection(*server.server_address, timeout=5)
            try:
                headers = {"Authorization": "Bearer secret"}
                if client:
                    headers["X-Desktop-Client"] = client
                link.request("POST", "/mcp", json.dumps({"jsonrpc": "2.0", "id": 1,
                    "method": "tools/call", "params": {"name": name, "arguments": args}}), headers)
                reply = link.getresponse()
                self.assertEqual(reply.status, 200)
                return json.loads(reply.read())
            finally:
                link.close()

        self.control.switch(True)
        self.assertIn("error", call(None, "screenshot"))
        self.assertIn("error", call("invalid", "screenshot"))
        self.assertFalse(call(a, "screenshot")["result"].get("isError"))
        self.assertTrue(call(b, "click", x=100, y=100)["result"]["isError"])
        self.assertFalse(call(b, "screenshot", area="window")["result"].get("isError"))
        self.assertFalse(call(a, "click", x=100, y=100)["result"].get("isError"))
        self.assertEqual(self.control.driver.log[0], ("down", "left", (160, 160)))
        self.assertFalse(call(b, "click", x=100, y=100)["result"].get("isError"))
        self.assertEqual(self.control.driver.log[2], ("down", "left", (1100, 300)))
        self.control.switch(False)
        self.assertTrue(call(a, "screenshot")["result"]["isError"])
        self.control.switch(True)
        for client in (a, b):
            self.assertTrue(call(client, "click", x=100, y=100)["result"]["isError"])
        self.assertEqual(len(self.control.driver.log), 4)

    def test_separate_connector_processes_use_independent_coordinates(self):
        self.control.switch(True)
        server = make_server(self.control, "secret")
        threading.Thread(target=server.serve_forever, daemon=True).start()
        self.addCleanup(server.server_close)
        self.addCleanup(server.shutdown)
        with tempfile.TemporaryDirectory() as folder:
            Path(folder, "server.json").write_text(json.dumps(
                {"port": server.server_address[1], "token": "secret"}))
            env = {**os.environ, "AGENT_DESKTOP_HOME": folder}
            command = [sys.executable, "-B", str(Path(connect.__file__).resolve())]
            clients = [subprocess.Popen(command, stdin=subprocess.PIPE, stdout=subprocess.PIPE,
                       stderr=subprocess.DEVNULL, env=env) for _ in range(2)]
            try:
                def call(client, name, **args):
                    client.stdin.write(json.dumps({"jsonrpc": "2.0", "id": 1, "method": "tools/call",
                        "params": {"name": name, "arguments": args}}).encode() + b"\n")
                    client.stdin.flush()
                    replies = Queue()
                    def read_reply():
                        while line := client.stdout.readline():
                            response = json.loads(line)
                            if response.get("id") == 1:
                                replies.put(response)
                                return
                        replies.put(None)
                    threading.Thread(target=read_reply, daemon=True).start()
                    try:
                        response = replies.get(timeout=10)
                    except Empty:
                        self.fail("Connector did not respond within 10 seconds")
                    self.assertIsNotNone(response, "Connector closed without a response")
                    return response["result"]

                a, b = clients
                self.assertFalse(call(a, "screenshot").get("isError"))
                self.assertFalse(call(b, "screenshot", area="window").get("isError"))
                self.assertFalse(call(a, "click", x=100, y=100).get("isError"))
                self.assertEqual(self.control.driver.log[0], ("down", "left", (160, 160)))
                self.assertFalse(call(b, "click", x=100, y=100).get("isError"))
                self.assertEqual(self.control.driver.log[2], ("down", "left", (1100, 300)))
            finally:
                for client in clients:
                    client.terminate()
                    client.communicate(timeout=5)

    def test_idle_client_views_are_bounded_and_eviction_needs_a_new_picture(self):
        self.control.switch(True)
        with patch.object(controller, "MAX_CLIENT_VIEWS", 2):
            for client in ("a", "b", "c"):
                self.control.run("screenshot", {}, client)
            self.assertEqual(len(self.control._client_views), 2)
            with self.assertRaises(Refused):
                self.control.run("click", {"x": 100, "y": 100}, "a")
            self.assertEqual(self.control.driver.log, [])

    def test_the_server_needs_the_token_and_no_browser(self):
        server = make_server(self.control, "secret")
        threading.Thread(target=server.serve_forever, daemon=True).start()
        self.addCleanup(server.server_close)
        self.addCleanup(server.shutdown)
        self.assertEqual(server.server_address[0], "127.0.0.1")
        good = {"Authorization": "Bearer secret"}
        for headers, path, status in (
            (good, "/mcp", 200), ({}, "/mcp", 403), ({"Authorization": "Bearer x"}, "/mcp", 403),
            ({**good, "Origin": "http://127.0.0.1"}, "/mcp", 403), (good, "/", 404),
        ):
            with self.subTest(status=status, headers=list(headers)):
                link = http.client.HTTPConnection(*server.server_address, timeout=5)
                link.request("POST", path, json.dumps({"id": 1, "method": "ping"}), headers)
                self.assertEqual(link.getresponse().status, status)
                link.close()


if __name__ == "__main__":
    unittest.main()
