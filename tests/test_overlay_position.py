import os
import unittest

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

from PyQt6.QtCore import QRect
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


class TestAlignmentFrame(unittest.TestCase):
    """The dashed frame surrounds the area being read, wherever the translation goes."""

    def setUp(self):
        self.app = QApplication.instance() or QApplication([])
        screen = self.app.primaryScreen().geometry()
        # A subtitle strip near the bottom: the translation is placed above it.
        self.roi = QRect(100, screen.height() - 150, 400, 100)
        self.overlay = SubtitleOverlayWindow()
        self.addCleanup(self.overlay.close)
        self.overlay.set_guide_border(True)
        self.overlay.align_to_roi(
            {"left": self.roi.x(), "top": self.roi.y(), "width": self.roi.width(), "height": self.roi.height()}
        )
        self.overlay.show()

    def test_frame_surrounds_the_selection(self):
        frame = self.overlay.guide
        margin = frame.MARGIN
        self.assertTrue(frame.isVisible())
        self.assertEqual(frame.geometry().adjusted(margin, margin, -margin, -margin), self.roi)

    def test_nothing_is_painted_inside_the_area_being_read(self):
        frame = self.overlay.guide
        image = frame.grab().toImage()
        margin = frame.MARGIN
        inside = [
            image.pixelColor(x, y).alpha()
            for x in range(margin, image.width() - margin, 3)
            for y in range(margin, image.height() - margin, 3)
        ]
        self.assertEqual(max(inside), 0)
        self.assertGreater(max(image.pixelColor(x, 1).alpha() for x in range(image.width())), 0)

    def test_frame_hides_with_the_overlay_and_when_switched_off(self):
        self.overlay.hide()
        self.assertFalse(self.overlay.guide.isVisible())
        self.overlay.show()
        self.assertTrue(self.overlay.guide.isVisible())
        self.overlay.set_guide_border(False)
        self.assertFalse(self.overlay.guide.isVisible())


if __name__ == "__main__":
    unittest.main()
