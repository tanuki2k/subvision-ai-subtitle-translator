import os
import unittest

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

from PyQt6.QtCore import QPoint, QPointF, Qt
from PyQt6.QtGui import QWheelEvent
from PyQt6.QtWidgets import QApplication, QWidget

from subvision.ui_widgets import FlatComboBox


class TestMenuScrolling(unittest.TestCase):
    """Scrolling the Settings page must not change a menu the pointer passes over."""

    def setUp(self):
        self.app = QApplication.instance() or QApplication([])
        window = QWidget()
        self.addCleanup(window.close)
        self.combo = FlatComboBox(window)
        self.combo.addItems(["Screen Subtitles", "Live Audio", "Third"])
        self.combo.setCurrentIndex(1)
        window.show()
        self.chosen = []
        self.combo.activated.connect(self.chosen.append)

    def scroll(self, notch):
        where = QPointF(self.combo.rect().center())
        event = QWheelEvent(
            where, QPointF(self.combo.mapToGlobal(where.toPoint())), QPoint(0, 0), QPoint(0, notch),
            Qt.MouseButton.NoButton, Qt.KeyboardModifier.NoModifier, Qt.ScrollPhase.NoScrollPhase, False,
        )
        self.app.sendEvent(self.combo, event)
        return event

    def test_scrolling_leaves_the_choice_alone(self):
        for focused in (False, True):
            if focused:
                self.combo.setFocus()
            for notch in (-120, 120):
                self.scroll(notch)
        self.assertEqual(self.combo.currentText(), "Live Audio")
        self.assertEqual(self.chosen, [])

    def test_the_scroll_is_left_for_the_page(self):
        # An unaccepted wheel event is what Qt passes up to the scroll area for real input.
        # Simulated events aren't passed up, so the page itself can't be checked here.
        self.assertFalse(self.scroll(-120).isAccepted())


if __name__ == "__main__":
    unittest.main()
