import json
import os
import tempfile
import unittest
from unittest import mock

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

from PyQt6.QtCore import QThread
from PyQt6.QtWidgets import QApplication

import main as studio_main


class TestShortcutLabels(unittest.TestCase):
    """On-screen text names the keys the user chose, not the defaults."""

    def setUp(self):
        self.app = QApplication.instance() or QApplication([])
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        config = os.path.join(folder.name, "settings.json")
        with open(config, "w", encoding="utf-8") as f:
            json.dump({"hotkeys": {"roi": "F2", "toggle": "F3", "sample": "F4"}}, f)
        for patcher in (
            mock.patch.object(studio_main, "CONFIG_PATH", config),
            mock.patch.object(QThread, "start", lambda *a, **k: None),  # no model loading
        ):
            patcher.start()
            self.addCleanup(patcher.stop)
        self.window = studio_main.MainWindow()
        self.addCleanup(self.window.deleteLater)

    def shown_text(self):
        w = self.window
        return " | ".join(
            (w.btn_toggle.text(), w.btn_test.text(), w.btn_select_roi.toolTip(), w.lbl_en_preview.text(),
             w.lbl_tr_preview.text())
        )

    def assert_keys(self, roi, toggle, sample):
        text = self.shown_text()
        for key in (roi, toggle, sample):
            self.assertIn(key, text)
        for default in ("F7", "F8", "F9"):
            self.assertNotIn(default, text)

    def test_saved_keys_are_shown_at_startup(self):
        self.assert_keys("F2", "F3", "F4")

    def test_message_after_selecting_a_region_names_the_start_key(self):
        shown = []
        self.window.overlay.set_subtitle = lambda text, *a, **k: shown.append(text)
        self.window._on_roi_selected({"left": 10, "top": 10, "width": 300, "height": 80})
        self.assertIn("F3", shown[-1])
        self.assertNotIn("F8", shown[-1])

    def test_changing_a_key_updates_the_text(self):
        for name, key in (("roi", "F5"), ("toggle", "F6"), ("sample", "F11")):
            combo = self.window._hk_combos[name]
            combo.setCurrentIndex(combo.findData(key))
        self.assert_keys("F5", "F6", "F11")


if __name__ == "__main__":
    unittest.main()
