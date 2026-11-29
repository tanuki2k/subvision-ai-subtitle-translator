import json
import os
import tempfile
import unittest
from unittest import mock

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

from PyQt6.QtCore import QThread
from PyQt6.QtWidgets import QApplication

import main as studio_main
from subvision.dialogue import SKILLS


class TestCharacterAndSkillVoices(unittest.TestCase):
    def setUp(self):
        self.app = QApplication.instance() or QApplication([])
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.config = os.path.join(folder.name, "settings.json")
        with open(self.config, "w", encoding="utf-8") as f:
            json.dump({"dialogue_panel": True}, f)
        self.played = []

        def speaker(_engines, voice):
            return lambda text: (self.played.append((voice, text)), mock.MagicMock())[1]

        for patcher in (
            mock.patch.object(studio_main, "CONFIG_PATH", self.config),
            mock.patch.object(QThread, "start", lambda *a, **k: None),
            mock.patch.object(studio_main, "unavailable_reason", lambda *a: None),
            mock.patch.object(studio_main, "Narrator"),
            mock.patch.object(studio_main.VoiceEngines, "speaker", speaker),
        ):
            patcher.start()
            self.addCleanup(patcher.stop)
        self.window = studio_main.MainWindow()
        self.addCleanup(self.window.deleteLater)

    def pick(self, combo, value):
        combo.setCurrentIndex(combo.findData(value))

    def use_pack(self):
        self.pick(self.window.combo_voice_pack, "esoteric_ebb")

    def skills_on(self):
        self.window.chk_separate_voices.setChecked(True)
        self.window.chk_skill_voices.setChecked(True)

    def test_everything_starts_off(self):
        w = self.window
        self.assertEqual(w.combo_voice_pack.currentData(), "off")
        self.assertFalse(w.chk_skill_voices.isChecked())
        self.assertIsNone(w._cast_voice("say:VISKEN,LOCAL MORTICIAN"))
        self.assertIsNone(w._cast_voice("checks:wisdom"))
        self.assertEqual(w.narrator.cast, w._cast_voice)

    def test_the_shipped_pack_gives_characters_a_voice(self):
        self.use_pack()
        w = self.window
        self.assertIsNotNone(w._cast_voice("say:VISKEN,LOCAL MORTICIAN"))
        self.assertIsNone(w._cast_voice("say:A TOTAL STRANGER"))
        self.assertIsNone(w._cast_voice("choices"))

    def test_skill_voice_order_is_menu_then_pack(self):
        w = self.window
        self.use_pack()
        self.assertIsNone(w._cast_voice("checks:wisdom"))  # skill voices are off
        self.skills_on()
        self.assertEqual(w._cast_voice("checks:wisdom"), w.voice_packs.packs["esoteric_ebb"].skills["wisdom"])
        self.pick(w._skill_voice_combos["wisdom"], "af_heart")
        self.assertEqual(w._cast_voice("checks:wisdom"), "af_heart")
        w.chk_separate_voices.setChecked(False)  # back to one voice
        self.assertIsNone(w._cast_voice("checks:wisdom"))

    def test_a_voice_that_is_not_installed_is_not_used(self):
        self.use_pack()
        self.window._voices = ["bm_george"]
        self.assertIsNone(self.window._cast_voice("say:VISKEN,LOCAL MORTICIAN"))

    def test_six_skill_menus_show_only_when_switched_on(self):
        w = self.window
        self.assertEqual(sorted(w._skill_voice_combos), sorted(SKILLS))
        self.assertTrue(w.chk_skill_voices.isHidden() and w.skill_voice_rows.isHidden())
        w.chk_separate_voices.setChecked(True)
        self.assertFalse(w.chk_skill_voices.isHidden())
        self.assertTrue(w.skill_voice_rows.isHidden())
        w.chk_skill_voices.setChecked(True)
        self.assertFalse(w.skill_voice_rows.isHidden())
        w.chk_dialogue_panel.setChecked(False)
        self.assertTrue(w.skill_voice_rows.isHidden())
        self.assertFalse(w.combo_voice_pack.isEnabled())

    def test_skill_preview_uses_the_voice_it_would_be_read_with(self):
        w = self.window
        self.skills_on()
        self.pick(w._chat_voice_combos["checks"], "bf_emma")
        w._skill_preview_buttons["strength"].click()
        self.assertEqual(self.played[-1][0], "bf_emma")  # no skill voice: the check voice
        self.assertTrue(self.played[-1][1].startswith("Strength, difficulty"))
        self.pick(w._skill_voice_combos["strength"], "am_onyx")
        w._skill_preview_buttons["strength"].click()
        self.assertEqual(self.played[-1][0], "am_onyx")

    def test_settings_and_profiles_keep_them(self):
        w = self.window
        self.use_pack()
        self.skills_on()
        self.pick(w._skill_voice_combos["charisma"], "af_bella")
        with open(self.config, encoding="utf-8") as f:
            data = json.load(f)
        self.assertEqual(
            (data["voice_pack"], data["skill_voices_on"], data["skill_voices"]),
            ("esoteric_ebb", True, {"charisma": "af_bella"}),
        )
        saved = w._narration_settings()
        self.pick(w.combo_voice_pack, "off")
        w.chk_skill_voices.setChecked(False)
        self.pick(w._skill_voice_combos["charisma"], None)
        w._apply_narration_settings({})  # an older profile leaves them alone
        self.assertEqual(w.combo_voice_pack.currentData(), "off")
        w._apply_narration_settings(saved)
        self.assertEqual(w.combo_voice_pack.currentData(), "esoteric_ebb")
        self.assertTrue(w.chk_skill_voices.isChecked())
        self.assertEqual(w._skill_voices(), {"charisma": "af_bella"})


if __name__ == "__main__":
    unittest.main()
