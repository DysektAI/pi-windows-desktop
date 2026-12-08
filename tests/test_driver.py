import importlib.util
from pathlib import Path
from types import SimpleNamespace
import unittest
from unittest.mock import MagicMock, patch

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
