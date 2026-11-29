import os
import unittest

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

from PyQt6.QtWidgets import QApplication

from subvision.overlay_ui import SubtitleOverlayWindow


class TestOverlayPosition(unittest.TestCase):
    def test_tall_region_keeps_the_box_where_it_was_drawn(self):
        app = QApplication.instance() or QApplication([])
        screen = app.primaryScreen().geometry()
        top, height = screen.height() // 5, screen.height() * 3 // 5  # no room above or below
        overlay = SubtitleOverlayWindow()
        overlay.overlay_mode = "above"
        overlay.align_to_roi({"left": 100, "top": top, "width": 300, "height": height})
        self.assertEqual(overlay._canvas_rect.top() + overlay._local_roi_rect.top(), top)
        self.assertEqual(overlay._local_roi_rect.height(), height)


if __name__ == "__main__":
    unittest.main()
