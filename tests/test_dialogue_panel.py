import time
import unittest

from subvision.dialogue import is_heading, new_sentences
from subvision.narrator import Narrator
from subvision.ocr_engine import SubtitleOCREngine

FIRST = (
    "The pale man sits hunched over a stack of forms. Busy at work, his pencil slowly "
    "filling out line after line."
)
SECOND = "A great perch. These are official documents of the city."


class TestHeadings(unittest.TestCase):
    def test_headings_and_buttons_are_recognised(self):
        for line in ("VISKEN,LOCAL MORTICIAN", "INTELLIGENCE DC11: SUCCESS", "CONTINUE", "3/6 HP"):
            self.assertTrue(is_heading(line), line)

    def test_dialogue_is_kept(self):
        for line in ("The pale man sits hunched over a stack of", "A great perch.", "I?", "ofthecity."):
            self.assertFalse(is_heading(line), line)


class TestNewSentences(unittest.TestCase):
    def test_only_sentences_not_heard_before(self):
        heard = new_sentences(FIRST, [])
        self.assertEqual(len(heard), 2)
        self.assertEqual(
            new_sentences(f"{FIRST} {SECOND}", heard),
            ["A great perch.", "These are official documents of the city."],
        )

    def test_small_reading_mistakes_are_not_new(self):
        heard = new_sentences(SECOND, [])
        self.assertEqual(new_sentences("A great perch. These are officiaI documents ofthecity.", heard), [])

    def test_new_text_merged_onto_an_old_sentence_is_spoken(self):
        # Text recognition can drop the full stop between two dialogue blocks.
        old = "On the top paper you see an icon of a serpentine drake"
        merged = f"{old} A great perch."
        self.assertEqual(new_sentences(merged, [old]), [merged])

    def test_closing_quote_ends_a_sentence(self):
        heard = new_sentences('"Good evening, detective."', [])
        self.assertEqual(
            new_sentences('"Good evening, detective." He nods at you.', heard), ["He nods at you."]
        )

    def test_sentence_scrolling_off_the_top_is_not_new(self):
        heard = new_sentences(FIRST, [])
        self.assertEqual(new_sentences("over a stack of forms.", heard), [])


class TestPanelNarration(unittest.TestCase):
    def setUp(self):
        self.spoken = []
        self.killed = []
        test = self

        class Proc:
            def __init__(self, text):
                self.text = text

            def kill(self):
                test.killed.append(self.text)

            def wait(self, timeout=None):
                return 0

        def speak(text):
            self.spoken.append(text)
            return Proc(text)

        self.narrator = Narrator(speak=speak, settle_sec=0.05)
        self.narrator.dialogue_panel = True
        self.addCleanup(self.narrator.stop)

    def say(self, text, wait=0.25):
        self.narrator.say(text)
        time.sleep(wait)

    def test_speaks_only_what_was_added(self):
        self.say(FIRST)
        self.say(f"{FIRST} {SECOND}")
        self.assertEqual(self.spoken, [FIRST, SECOND])

    def test_rereading_the_panel_does_not_interrupt(self):
        self.say(FIRST)
        self.say(FIRST)
        self.narrator.forget()  # the text was lost for a moment
        self.say(FIRST)
        self.assertEqual(self.spoken, [FIRST])
        self.assertEqual(self.killed, [])

    def test_nothing_is_lost_if_the_panel_changes_while_settling(self):
        self.say(FIRST, wait=0.01)
        self.say(f"{FIRST} {SECOND}")
        self.assertEqual(self.spoken, [f"{FIRST} {SECOND}"])

    def test_stop_starts_fresh(self):
        self.say(SECOND)
        self.narrator.stop()
        self.say(SECOND)
        self.assertEqual(self.spoken, [SECOND, SECOND])


class TestEngineChangeDetection(unittest.TestCase):
    def test_short_addition_to_a_long_panel_counts_as_new(self):
        engine = SubtitleOCREngine()
        long_text = FIRST * 3
        engine._last_clean_text = long_text
        self.assertTrue(engine.is_similar_to_last(long_text + " No."))
        engine.dialogue_panel = True
        self.assertFalse(engine.is_similar_to_last(long_text + " No."))
        self.assertTrue(engine.is_similar_to_last(long_text.replace(" ", "  ").upper()))


if __name__ == "__main__":
    unittest.main()
