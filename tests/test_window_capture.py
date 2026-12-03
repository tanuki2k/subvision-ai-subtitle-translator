import os
import sys
import time
import unittest
from types import SimpleNamespace
from unittest import mock

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

from PyQt6.QtCore import QRect, QSize
from PyQt6.QtWidgets import QApplication

import main as studio_main
from subvision.portal_capture import PortalCapture
from subvision.portal_capture_helper import crop_rows
from subvision.region_picker import map_to_frame

FAKE = os.path.join(os.path.dirname(os.path.abspath(__file__)), "fake_portal_helper.py")


class TestHelperCrop(unittest.TestCase):
    def test_only_the_box_is_returned_and_outside_is_black(self):
        frame = bytes(range(4 * 3 * 4))  # 4 × 3 pixels

        def read(offset, size):
            return frame[offset : offset + size]

        self.assertEqual(crop_rows(read, 4, 3, (1, 1, 2, 1)), frame[20:28])
        out = crop_rows(read, 4, 3, (3, 2, 2, 2))
        self.assertEqual(out, frame[44:48] + bytes(4) + bytes(8))


class TestPortalClient(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.app = QApplication.instance() or QApplication([])

    def start(self, mode):
        capture = PortalCapture((0, 0, 64, 32), command=[sys.executable, FAKE, mode])
        self.events = []
        capture.first_frame.connect(lambda: self.events.append("first"))
        capture.cancelled.connect(lambda: self.events.append("cancelled"))
        capture.resized.connect(lambda: self.events.append("resized"))
        capture.failed.connect(lambda message: self.events.append("failed"))
        capture.start()
        self.addCleanup(capture.stop)
        return capture

    def wait_for(self, event):
        deadline = time.monotonic() + 5
        while event not in self.events and time.monotonic() < deadline:
            self.app.processEvents()
            time.sleep(0.01)
        self.assertIn(event, self.events)

    def test_window_frames_are_cropped_in_window_coordinates(self):
        capture = self.start("window")
        self.wait_for("first")
        self.assertTrue(capture.is_window)
        self.assertEqual(capture.monitors[0], {"left": 0, "top": 0, "width": 64, "height": 32})
        out = capture.grab({"left": 5, "top": 3, "width": 4, "height": 2})
        self.assertEqual(out.shape, (2, 4, 4))
        self.assertEqual(tuple(out[1, 2][:2]), (7, 4))

    def test_screen_share_is_recognised(self):
        capture = self.start("monitor")
        self.wait_for("first")
        self.assertFalse(capture.is_window)

    def test_cancelling_the_prompt_is_not_an_error(self):
        self.start("cancel")
        self.wait_for("cancelled")
        self.assertNotIn("failed", self.events)

    def test_helper_ending_is_reported_and_gives_black(self):
        capture = self.start("die")
        self.wait_for("first")
        out = capture.grab({"left": 0, "top": 0, "width": 4, "height": 2})
        self.wait_for("failed")
        self.assertFalse(out.any())

    def test_a_resized_window_is_reported(self):
        capture = self.start("resize")
        self.wait_for("first")
        capture.grab({"left": 0, "top": 0, "width": 4, "height": 2})
        self.wait_for("resized")
        self.assertEqual(capture.frame_size, (80, 40))


class TestRegionPickerMaths(unittest.TestCase):
    def test_box_on_the_scaled_picture_maps_to_window_pixels(self):
        roi = map_to_frame(QRect(100, 50, 200, 100), QSize(960, 540), (1920, 1080))
        self.assertEqual(roi, {"left": 200, "top": 100, "width": 400, "height": 200})

    def test_box_is_kept_inside_the_window(self):
        roi = map_to_frame(QRect(900, 500, 200, 100), QSize(960, 540), (1920, 1080))
        self.assertEqual(roi, {"left": 1800, "top": 1000, "width": 120, "height": 80})


class TestWindowModeInTheApp(unittest.TestCase):
    def setUp(self):
        self.window = mock.MagicMock()
        self.window.screen_capture = SimpleNamespace(is_window=True, has_frame=True, frame_size=(800, 600))

    def test_saved_window_region_must_match_the_window_size(self):
        fits = studio_main.MainWindow._window_roi_fits
        self.window.window_roi = {"left": 1, "top": 1, "width": 50, "height": 30, "frame": [800, 600]}
        self.assertTrue(fits(self.window))
        self.window.window_roi["frame"] = [640, 480]
        self.assertFalse(fits(self.window))
        self.window.window_roi = None
        self.assertFalse(fits(self.window))

    def test_window_selection_uses_the_picture_not_the_screen(self):
        self.window.roi_selector.isVisible.return_value = False
        self.window._select_region_after_share = False
        self.window._ensure_screen_capture.return_value = self.window.screen_capture
        with mock.patch.object(studio_main.QApplication, "activeModalWidget", return_value=None):
            studio_main.MainWindow.open_roi_selector(self.window)
        self.window._pick_window_region.assert_called_once()
        self.window.roi_selector.show_selector.assert_not_called()
        self.window.overlay.align_to_roi.assert_not_called()


if __name__ == "__main__":
    unittest.main()
