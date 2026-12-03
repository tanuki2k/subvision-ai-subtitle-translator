import unittest
from types import SimpleNamespace
from unittest import mock

import main as studio_main


class TestShareBeforeRegion(unittest.TestCase):
    """The screen sharing prompt comes first, then the region selector."""

    def setUp(self):
        self.window = mock.MagicMock()
        self.window.roi_selector.isVisible.return_value = False
        self.window.worker = self.window.audio_worker = None
        self.window._select_region_after_share = False
        self.window.screen_capture = None
        self.capture = SimpleNamespace(has_frame=False, is_window=False)

        def ensure():
            self.window.screen_capture = self.capture
            return self.capture

        self.window._ensure_screen_capture.side_effect = ensure
        patcher = mock.patch.object(studio_main.QApplication, "activeModalWidget", return_value=None)
        patcher.start()
        self.addCleanup(patcher.stop)

    def open_selector(self):
        studio_main.MainWindow.open_roi_selector(self.window)

    def test_selector_waits_for_screen_sharing(self):
        self.open_selector()
        self.window.roi_selector.show_selector.assert_not_called()
        self.window.hide.assert_not_called()
        self.assertTrue(self.window._select_region_after_share)

    def test_selector_opens_once_sharing_starts(self):
        self.open_selector()
        self.capture.has_frame = True
        self.window.open_roi_selector.side_effect = self.open_selector
        studio_main.MainWindow._on_screen_share_started(self.window)
        self.window.roi_selector.show_selector.assert_called_once()
        self.assertFalse(self.window._select_region_after_share)

    def test_trying_again_asks_for_sharing_again(self):
        # A cancelled prompt may report nothing, so a second click starts over.
        self.open_selector()
        self.open_selector()
        self.window._release_screen_capture.assert_called_once()

    def test_no_sharing_step_without_wayland(self):
        self.window._ensure_screen_capture.side_effect = lambda: None
        self.open_selector()
        self.window.roi_selector.show_selector.assert_called_once()


if __name__ == "__main__":
    unittest.main()
