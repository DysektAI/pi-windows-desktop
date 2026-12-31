import base64
import importlib.util
import io
from pathlib import Path
from types import SimpleNamespace
import unittest
from unittest.mock import MagicMock, patch

from PIL import Image, ImageMath

path = Path(__file__).resolve().parents[1] / "extensions/windows-desktop/driver.py"
spec = importlib.util.spec_from_file_location("desktop_driver", path)
driver = importlib.util.module_from_spec(spec)
spec.loader.exec_module(driver)


class WindowsDesktopDriverTests(unittest.TestCase):
    def test_multimonitor_indices_put_the_primary_display_first(self):
        combined = {"left": -2, "top": 0, "width": 4, "height": 2}
        secondary = {"left": -2, "top": 0, "width": 2, "height": 2}
        primary = {"left": 0, "top": 0, "width": 2, "height": 2, "is_primary": True}
        capture = MagicMock()
        capture.monitors = [combined, secondary, primary]
        capture.grab.return_value = SimpleNamespace(size=(2, 2), bgra=bytes(16))
        manager = MagicMock()
        manager.__enter__.return_value = capture

        with patch.object(driver.mss, "mss", return_value=manager), patch.object(
            driver, "get_cursor_position", return_value=(0, 0)
        ):
            self.assertEqual(driver.capture_screenshot(0)["display_bounds"]["left"], 0)
            self.assertEqual(driver.capture_screenshot(1)["display_bounds"]["left"], -2)
            for index in (-1, 2):
                with self.assertRaises(ValueError):
                    driver.capture_screenshot(index)
        self.assertEqual([call.args[0] for call in capture.grab.call_args_list], [primary, secondary])

    def test_focus_restores_only_minimized_windows(self):
        for minimized in (False, True):
            with self.subTest(minimized=minimized), patch.object(driver, "user32") as user32:
                user32.IsIconic.return_value = minimized
                self.assertTrue(driver.focus_window(42)[0])
                self.assertEqual(user32.ShowWindow.called, minimized)
                user32.SetForegroundWindow.assert_called_once_with(42)

    def test_screenshot_uses_raw_pixels_without_image_math(self):
        monitor = {"left": 0, "top": 0, "width": 4, "height": 2}
        capture = MagicMock()
        capture.monitors = [monitor, monitor]
        capture.grab.return_value = SimpleNamespace(size=(4, 2), bgra=bytes([30, 20, 10, 0]) * 8)

        for limit, expected in ((None, (4, 2)), (2, (2, 1))):
            with self.subTest(limit=limit):
                with (
                    patch.object(driver.mss, "mss") as manager,
                    patch.object(driver, "get_cursor_position", return_value=(0, 0)),
                    patch.object(Image, "open") as decode,
                    patch.object(ImageMath, "lambda_eval") as evaluate,
                    patch.object(ImageMath, "unsafe_eval") as unsafe,
                ):
                    manager.return_value.__enter__.return_value = capture
                    result = driver.capture_screenshot(max_dimension=limit)
                    decode.assert_not_called()
                    evaluate.assert_not_called()
                    unsafe.assert_not_called()

                with Image.open(io.BytesIO(base64.b64decode(result["image_b64"]))) as image:
                    self.assertEqual((image.format, image.mode, image.size), ("PNG", "RGB", expected))
                    self.assertEqual(image.getpixel((0, 0)), (10, 20, 30))

    def test_an_area_is_cut_to_the_monitor(self):
        monitor = {"left": -1000, "top": 0, "width": 1000, "height": 800}
        crop = lambda *area: driver._crop(monitor, area)  # noqa: E731
        self.assertEqual(crop(-300, -50, 200, 400), {"left": -300, "top": 0, "width": 300, "height": 400})
        for area in ((10, 0, 500, 500), (-50, 0, 0, 500), (-1000, 0, 0, 780)):  # Elsewhere, a sliver, nearly all.
            with self.subTest(area=area):
                self.assertIs(crop(*area), monitor)

    def test_a_cropped_screenshot_says_so(self):
        monitor = {"left": 0, "top": 0, "width": 1000, "height": 800}
        capture = MagicMock()
        capture.monitors = [monitor, monitor]
        capture.grab.side_effect = lambda box: SimpleNamespace(
            size=(box["width"], box["height"]), bgra=bytes(box["width"] * box["height"] * 4))
        with patch.object(driver.mss, "mss") as manager, patch.object(driver, "get_cursor_position", return_value=(0, 0)):
            manager.return_value.__enter__.return_value = capture
            part = driver.capture_screenshot(0, None, (100, 50, 400, 250))
            whole = driver.capture_screenshot(0, None, (0, 0, 1000, 800))
        self.assertEqual((part["cropped"], part["width"], part["height"]), (True, 300, 200))
        self.assertEqual(part["display_bounds"], {"left": 100, "top": 50, "width": 300, "height": 200})
        self.assertEqual((whole["cropped"], whole["width"]), (False, 1000))

    def test_typing_uses_utf16_unicode_input_events(self):
        sent = []
        with patch.object(driver, "send_inputs", side_effect=sent.extend), patch.object(driver.time, "sleep"):
            driver.type_text("A\U0001f600\u00e9")

        actual = [(entry.u.ki.wScan, entry.u.ki.dwFlags) for entry in sent]
        units = [0x41, 0xD83D, 0xDE00, 0xE9]
        expected = [
            (unit, flags)
            for unit in units
            for flags in (driver.KEYEVENTF_UNICODE, driver.KEYEVENTF_UNICODE | driver.KEYEVENTF_KEYUP)
        ]
        self.assertEqual(actual, expected)


if __name__ == "__main__":
    unittest.main()
