import json
import os
import tempfile
import unittest
from unittest import mock

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

from PyQt6.QtCore import QThread
from PyQt6.QtWidgets import QApplication

import main as studio_main


class TestChatLogSwitches(unittest.TestCase):
    def setUp(self):
        self.app = QApplication.instance() or QApplication([])
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.config = os.path.join(folder.name, "settings.json")
        with open(self.config, "w", encoding="utf-8") as f:
            json.dump({}, f)
        for patcher in (
            mock.patch.object(studio_main, "CONFIG_PATH", self.config),
            mock.patch.object(QThread, "start", lambda *a, **k: None),
            mock.patch.object(studio_main, "unavailable_reason", lambda *a: None),
            mock.patch.object(studio_main, "Narrator"),
        ):
            patcher.start()
            self.addCleanup(patcher.stop)
        self.window = studio_main.MainWindow()
        self.addCleanup(self.window.deleteLater)

    def checked(self):
        return {key for key, box in self.window._chat_read_switches.items() if box.isChecked()}

    def test_only_choices_are_on_by_default_and_switches_need_chat_log_mode(self):
        self.assertEqual(self.checked(), {"choices"})
        self.window.chk_dialogue_panel.setChecked(False)
        self.assertFalse(any(s.isEnabled() for s in self.window._chat_read_switches.values()))
        self.window.chk_dialogue_panel.setChecked(True)
        self.assertTrue(all(s.isEnabled() for s in self.window._chat_read_switches.values()))

    def test_a_switch_reaches_the_narrator_and_is_saved(self):
        self.window.chk_dialogue_panel.setChecked(True)
        self.window._chat_read_switches["names"].setChecked(True)
        self.assertEqual(self.window.narrator.read_kinds, {"names", "choices"})
        with open(self.config, encoding="utf-8") as f:
            self.assertEqual(json.load(f)["chat_log_read"], ["names", "choices"])

    def test_profiles_keep_the_switches(self):
        w = self.window
        w._chat_read_switches["checks"].setChecked(True)
        w._chat_read_switches["choices"].setChecked(False)
        saved = w._narration_settings()
        self.assertEqual(saved["chat_log_read"], ["checks"])
        w._chat_read_switches["checks"].setChecked(False)
        w._apply_narration_settings(saved)
        self.assertEqual(self.checked(), {"checks"})
        w._apply_narration_settings({})  # an older profile leaves them alone
        self.assertEqual(self.checked(), {"checks"})

    def test_the_reads_sorted_lines_reach_the_narrator(self):
        self.window.chk_narrate.setChecked(True)
        entries = [("name", "VISKEN"), ("body", "Hello.")]
        self.window._on_subtitle_updated("VISKEN Hello.", "", 1.0, 0.0, False, 0, {"entries": entries})
        self.window.narrator.say.assert_called_with("VISKEN Hello.", entries)


if __name__ == "__main__":
    unittest.main()
