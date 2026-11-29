import json
import os
import tempfile
import time
import unittest
from unittest import mock

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

from PyQt6.QtCore import QThread
from PyQt6.QtWidgets import QApplication

import main as studio_main
from subvision.dialogue import READ_OPTIONS, panel_segments
from subvision.narrator import Narrator, VoiceEngines

PANEL = [
    ("name", "VISKEN,LOCAL MORTICIAN"),
    ("body", '"Up and about?"'),
    ("check", "WISDOM DC 14: SUCCESS"),
    ("body", "His eyes say something else."),
    ("choice", '1. "Who are you?"'),
    ("reply", "(Look around.)"),
    ("button", "CONTINUE"),
]


class Proc:
    def kill(self):
        pass

    def wait(self, timeout=None):
        return 0


class TestSegments(unittest.TestCase):
    def test_each_part_knows_its_type(self):
        segments, _ = panel_segments(PANEL, [], set(READ_OPTIONS))
        self.assertEqual(
            [kind for kind, _text in segments],
            ["names", "say:VISKEN,LOCAL MORTICIAN", "checks:wisdom", "checks:wisdom", "choices", "reply", "buttons"],
        )

    def test_a_check_description_keeps_the_check_voice_without_its_heading(self):
        segments, _ = panel_segments(PANEL[2:4], [], set())
        self.assertEqual(segments, [("checks:wisdom", "His eyes say something else.")])


class TestNarratorVoices(unittest.TestCase):
    def spoken(self, voices):
        said = []
        narrator = Narrator(speak=lambda script: (said.append(script), Proc())[1], settle_sec=0.05)
        self.addCleanup(narrator.stop)
        narrator.dialogue_panel = True
        narrator.read_kinds = set(READ_OPTIONS)
        narrator.voices = voices
        narrator.say("x", PANEL[:5])
        time.sleep(0.25)
        return said[0]

    def test_without_type_voices_the_text_is_spoken_as_before(self):
        self.assertIsInstance(self.spoken({}), str)

    def test_chosen_types_get_their_voice_in_reading_order(self):
        script = self.spoken({"choices": "am_michael", "checks": "bf_emma"})
        self.assertEqual([voice for voice, _text in script], [None, None, "bf_emma", "bf_emma", "am_michael"])
        self.assertEqual(script[-1][1], '1. "Who are you?"')

    def test_speech_uses_each_parts_voice(self):
        engines, made = VoiceEngines("."), []
        engines._synthesize = lambda voice, sentence, path: made.append((voice, sentence))
        with mock.patch("subvision.narrator.subprocess.Popen", return_value=Proc()):
            speak = engines.speaker("bm_george")
            speak([(None, "One. Two."), ("am_michael", "Three.")]).join(3)
            speak("Four.").join(3)
        self.assertEqual(
            made,
            [("bm_george", "One."), ("bm_george", "Two."), ("am_michael", "Three."), ("bm_george", "Four.")],
        )


class TestVoiceMenus(unittest.TestCase):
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

    def choose(self, kind, voice):
        self.window.chk_separate_voices.setChecked(True)
        combo = self.window._chat_voice_combos[kind]
        combo.setCurrentIndex(combo.findData(voice))

    def test_every_type_starts_as_the_narrator_and_needs_chat_log_mode(self):
        w = self.window
        self.assertEqual(sorted(w._chat_voice_combos), sorted(READ_OPTIONS))
        self.assertEqual(w._chat_voices(), {})
        w.chk_dialogue_panel.setChecked(False)
        self.assertFalse(any(c.isEnabled() for c in w._chat_voice_combos.values()))
        w.chk_dialogue_panel.setChecked(True)
        self.assertTrue(all(c.isEnabled() for c in w._chat_voice_combos.values()))

    def test_one_voice_for_everything_until_switched_on(self):
        w = self.window
        w.chk_dialogue_panel.setChecked(True)
        self.assertFalse(w.chk_separate_voices.isChecked())
        self.assertTrue(all(c.isHidden() for c in w._chat_voice_combos.values()))
        self.assertFalse(any(s.isHidden() for s in w._chat_read_switches.values()))
        w.chk_separate_voices.setChecked(True)
        self.assertFalse(any(c.isHidden() for c in w._chat_voice_combos.values()))

    def test_each_read_switch_sits_beside_its_own_voice(self):
        w = self.window
        w.chk_dialogue_panel.setChecked(True)
        w.chk_separate_voices.setChecked(True)
        w.show()
        w._switch_tab(3)
        self.app.processEvents()
        for kind, combo in w._chat_voice_combos.items():
            switch = w._chat_read_switches[kind]
            self.assertIs(switch.parentWidget(), combo.parentWidget())
            self.assertLess(abs(switch.geometry().center().y() - combo.geometry().center().y()), 4, kind)
            self.assertLess(switch.geometry().right(), combo.geometry().left(), kind)
        w.hide()

    def test_switching_off_uses_one_voice_but_keeps_the_picks(self):
        w = self.window
        self.choose("checks", "bf_emma")
        w.chk_separate_voices.setChecked(False)
        self.assertEqual(w.narrator.voices, {})
        with open(self.config, encoding="utf-8") as f:
            saved = json.load(f)
        self.assertEqual((saved["separate_voices"], saved["chat_log_voices"]), (False, {"checks": "bf_emma"}))
        w.chk_separate_voices.setChecked(True)
        self.assertEqual(w.narrator.voices, {"checks": "bf_emma"})

    def test_the_window_opens_wide_enough_for_settings(self):
        w = self.window
        screen = self.app.primaryScreen().availableGeometry()
        # On a small screen the app's minimum width still applies.
        self.assertEqual(
            w.width(), min(studio_main.DEFAULT_WINDOW_WIDTH, max(w.minimumWidth(), screen.width() - 60))
        )
        self.assertGreaterEqual(studio_main.DEFAULT_WINDOW_WIDTH, 1080)

    def test_a_choice_reaches_the_narrator_and_is_saved(self):
        self.choose("choices", "am_michael")
        self.assertEqual(self.window.narrator.voices, {"choices": "am_michael"})
        with open(self.config, encoding="utf-8") as f:
            self.assertEqual(json.load(f)["chat_log_voices"], {"choices": "am_michael"})

    def test_profiles_keep_the_voices(self):
        w = self.window
        self.choose("checks", "bf_emma")
        saved = w._narration_settings()
        w.chk_separate_voices.setChecked(False)
        w._apply_narration_settings(saved)
        self.assertTrue(w.chk_separate_voices.isChecked())
        self.choose("checks", None)
        self.choose("reply", "af_heart")
        w._apply_narration_settings({})  # an older profile leaves them alone
        self.assertEqual(w._chat_voices(), {"reply": "af_heart"})
        w._apply_narration_settings(saved)
        self.assertEqual(w._chat_voices(), {"checks": "bf_emma"})


if __name__ == "__main__":
    unittest.main()
