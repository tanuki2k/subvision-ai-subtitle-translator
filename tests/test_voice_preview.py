import json
import os
import tempfile
import unittest
from unittest import mock

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

from PyQt6.QtCore import QThread
from PyQt6.QtWidgets import QApplication

import main as studio_main
from subvision.dialogue import PREVIEW_LINES, READ_OPTIONS


class TestVoicePreview(unittest.TestCase):
    def setUp(self):
        self.app = QApplication.instance() or QApplication([])
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        config = os.path.join(folder.name, "settings.json")
        with open(config, "w", encoding="utf-8") as f:
            json.dump({"dialogue_panel": True}, f)
        self.played = []  # (voice, text, handle)

        def speaker(_engines, voice):
            def speak(text):
                handle = mock.MagicMock()
                self.played.append((voice, text, handle))
                return handle

            return speak

        for patcher in (
            mock.patch.object(studio_main, "CONFIG_PATH", config),
            mock.patch.object(QThread, "start", lambda *a, **k: None),
            mock.patch.object(studio_main, "unavailable_reason", lambda *a: None),
            mock.patch.object(studio_main, "Narrator"),
            mock.patch.object(studio_main.VoiceEngines, "speaker", speaker),
        ):
            patcher.start()
            self.addCleanup(patcher.stop)
        self.window = studio_main.MainWindow()
        self.addCleanup(self.window.deleteLater)

    def test_every_type_has_its_own_example(self):
        self.assertEqual(set(PREVIEW_LINES), {None, *READ_OPTIONS})
        self.assertEqual(len(set(PREVIEW_LINES.values())), len(PREVIEW_LINES))

    def test_main_preview_uses_the_narrator_voice(self):
        self.window.btn_preview_voice.click()
        self.assertEqual(self.played[-1][:2], ("bm_george", PREVIEW_LINES[None]))

    def test_a_row_previews_its_own_voice_or_the_narrator(self):
        w = self.window
        w.chk_separate_voices.setChecked(True)
        combo = w._chat_voice_combos["choices"]
        w._chat_preview_buttons["choices"].click()
        self.assertEqual(self.played[-1][:2], ("bm_george", PREVIEW_LINES["choices"]))
        combo.setCurrentIndex(combo.findData("am_michael"))
        w._chat_preview_buttons["choices"].click()
        self.assertEqual(self.played[-1][:2], ("am_michael", PREVIEW_LINES["choices"]))

    def test_a_preview_works_with_narrate_and_the_read_switch_off(self):
        w = self.window
        self.assertFalse(w.chk_narrate.isChecked())
        w.chk_separate_voices.setChecked(True)
        self.assertFalse(w._chat_read_switches["names"].isChecked())
        w._chat_preview_buttons["names"].click()
        self.assertEqual(self.played[-1][1], PREVIEW_LINES["names"])

    def test_a_new_preview_or_stop_ends_the_one_playing(self):
        w = self.window
        w.btn_preview_voice.click()
        first = self.played[-1][2]
        w.btn_preview_voice.click()
        first.kill.assert_called_once()
        second = self.played[-1][2]
        w.stop_translation(reset_ui=False)
        second.kill.assert_called_once()

    def test_preview_silences_narration_that_is_speaking(self):
        self.window.btn_preview_voice.click()
        self.window.narrator.stop.assert_called()

    def pick_by_hand(self, combo, voice):
        """What Qt does when the user chooses from a menu: change, then `activated`."""
        index = combo.findData(voice)
        combo.setCurrentIndex(index)
        combo.activated.emit(index)

    def test_choosing_a_voice_plays_it(self):
        w = self.window
        w.chk_separate_voices.setChecked(True)
        w.chk_skill_voices.setChecked(True)
        self.pick_by_hand(w.combo_voice, "am_michael")
        self.assertEqual(self.played[-1][:2], ("am_michael", PREVIEW_LINES[None]))
        self.pick_by_hand(w._chat_voice_combos["choices"], "bf_emma")
        self.assertEqual(self.played[-1][:2], ("bf_emma", PREVIEW_LINES["choices"]))
        self.pick_by_hand(w._skill_voice_combos["wisdom"], "af_heart")
        self.assertEqual(self.played[-1][0], "af_heart")
        self.assertTrue(self.played[-1][1].startswith("Wisdom, difficulty"))
        self.assertEqual(len(self.played), 3)

    def test_changes_made_by_the_app_stay_silent(self):
        w = self.window
        w.combo_voice.setCurrentIndex(w.combo_voice.findData("am_michael"))
        w._apply_narration_settings(
            {"voice": "bf_emma", "chat_log_voices": {"names": "am_adam"}, "skill_voices": {"strength": "am_onyx"}}
        )
        self.assertEqual(self.played, [])

    def test_row_buttons_follow_the_voice_menus(self):
        w = self.window
        buttons = w._chat_preview_buttons.values()
        self.assertTrue(all(b.isHidden() for b in buttons))
        w.chk_separate_voices.setChecked(True)
        self.assertFalse(any(b.isHidden() for b in buttons))
        self.assertTrue(all(b.isEnabled() for b in buttons))
        w.chk_dialogue_panel.setChecked(False)
        self.assertFalse(any(b.isEnabled() for b in buttons))
        self.assertTrue(w.btn_preview_voice.isEnabled())


if __name__ == "__main__":
    unittest.main()
