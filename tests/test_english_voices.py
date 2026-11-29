import itertools
import unittest

from subvision.i18n import set_ui_language
from subvision.narrator import VOICES, default_voice, voice_label


class TestEnglishVoices(unittest.TestCase):
    def kokoro(self):
        return [voice for voice in VOICES if voice != "piper_lessac"]

    def test_all_english_kokoro_voices_are_offered(self):
        counts = {p: sum(v.startswith(p + "_") for v in self.kokoro()) for p in ("bm", "bf", "am", "af")}
        self.assertEqual(counts, {"bm": 4, "bf": 4, "am": 9, "af": 11})
        self.assertEqual(len(self.kokoro()), 28)

    def test_grouped_by_accent_with_george_first_and_piper_last(self):
        accents = [accent for accent, _ in itertools.groupby(v[0] for v in self.kokoro())]
        self.assertEqual(accents, ["b", "a"])
        self.assertEqual(default_voice(None, list(VOICES)), "bm_george")
        self.assertEqual(list(VOICES)[-1], "piper_lessac")

    def test_labels_name_the_accent_in_both_languages_and_never_repeat(self):
        self.addCleanup(set_ui_language, "en")
        for language, words in (("en", ("British", "American")), ("tr", ("İngiliz", "Amerikan"))):
            set_ui_language(language)
            labels = [voice_label(v) for v in VOICES]
            self.assertEqual(len(set(labels)), len(labels))
            for voice, label in zip(self.kokoro(), labels):
                self.assertIn(words[0 if voice.startswith("b") else 1], label)
        self.assertNotIn("male", " ".join(labels))


if __name__ == "__main__":
    unittest.main()
