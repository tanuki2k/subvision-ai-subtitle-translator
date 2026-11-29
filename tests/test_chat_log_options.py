"""Rows are (left, top, height, text), as read from Esoteric Ebb screenshots."""

import time
import unittest

from subvision.dialogue import READ_DEFAULT, panel_speech, parse_panel
from subvision.narrator import Narrator

CHECKS_AND_NAME = [
    (140, 11, 28, "an icon of a serpentine drake."),
    (109, 201, 34, "INTELLIGENCE DC 11: SUCCESS"),
    (139, 243, 33, "A great perch. These are official documents"),
    (137, 277, 42, "of the city."),
    (108, 474, 36, "STRENGTH DC 8: SUCCESS"),
    (139, 516, 31, "That is The Great Perch of Norvik."),
    (107, 712, 39, "VISKEN,LOCAL MORTICIAN"),
    (139, 756, 35, '"Up and about, are we?"'),
    (420, 852, 42, "CONTINUE"),
]
CHOICES_NO_NUMBERS = [
    (108, 55, 36, "VISKEN,LOCAL MORTICIAN"),
    (138, 96, 38, '"Up and about, are we?"'),
    (137, 172, 39, '"Wonderful."'),
    (108, 638, 39, "WISDOM DC 14: SUCCESS"),
    (140, 683, 33, "Yet his eyes say something else."),
    (176, 906, 30, "(Look around the room.)"),
    (173, 952, 37, '"Did you save my life?"'),
    (174, 1002, 35, '"I woke up below"'),
]
SOME_NUMBERS_AND_BARE_CHECK = [
    (106, 651, 32, "DC 17: SUCCESS"),
    (138, 690, 35, "A temple to Jor."),
    (172, 952, 39, '"Did you save my life?"'),
    (134, 962, 19, "2."),
    (169, 1002, 37, '"I woke up below."'),
    (134, 1010, 21, "3."),
]
REPLY = [
    (473, 40, 33, "(Look around the room.)"),
    (108, 213, 40, "WISDOM DC11: SUCCESS"),
    (139, 257, 32, "Dimly lit and damp. A musky stench"),
    (140, 296, 35, "lingering in the air."),
    (420, 851, 45, "CONTINUE"),
]


def kinds(rows):
    return [kind for kind, _text in parse_panel(rows)[0]]


def speak(rows, read, heard=()):
    return panel_speech(parse_panel(rows)[0], list(heard), set(read))


class TestSorting(unittest.TestCase):
    def test_names_checks_dialogue_and_buttons(self):
        self.assertEqual(
            kinds(CHECKS_AND_NAME),
            ["body", "check", "body", "check", "body", "name", "body", "button"],
        )
        self.assertIn(
            ("body", "A great perch. These are official documents of the city."),
            parse_panel(CHECKS_AND_NAME)[0],
        )

    def test_choices_are_found_without_their_numbers(self):
        entries = parse_panel(CHOICES_NO_NUMBERS)[0]
        self.assertEqual([t for k, t in entries if k == "choice"],
                         ["(Look around the room.)", '"Did you save my life?"', '"I woke up below"'])

    def test_detected_numbers_stay_with_their_choice(self):
        entries = parse_panel(SOME_NUMBERS_AND_BARE_CHECK)[0]
        self.assertEqual(entries[0], ("check", "DC 17: SUCCESS"))
        self.assertEqual([t for k, t in entries if k == "choice"],
                         ['2. "Did you save my life?"', '3. "I woke up below."'])

    def test_your_chosen_reply_is_its_own_kind(self):
        self.assertEqual(kinds(REPLY), ["reply", "check", "body", "button"])

    def test_a_wrapped_choice_stays_in_one_piece(self):
        rows = [(108, 0, 35, "WISDOM DC 9: SUCCESS"), (139, 40, 35, "Hm."),
                (134, 100, 20, "1."), (173, 98, 35, '"I have a very long question about'),
                (173, 138, 35, 'this place."')]
        self.assertEqual(parse_panel(rows)[0][-1],
                         ("choice", '1. "I have a very long question about this place."'))

    def test_the_header_position_is_remembered_when_headers_scroll_away(self):
        _, margin = parse_panel(CHOICES_NO_NUMBERS)
        only_choices = CHOICES_NO_NUMBERS[-3:]
        self.assertEqual([k for k, _ in parse_panel(only_choices, margin)[0]], ["choice"] * 3)


class TestWhatIsRead(unittest.TestCase):
    def test_defaults_read_dialogue_and_choices_only(self):
        self.assertEqual(READ_DEFAULT, ("choices",))
        text, _ = speak(CHECKS_AND_NAME, READ_DEFAULT)
        self.assertIn("Great Perch of Norvik", text)
        for skipped in ("Visken", "ifficulty", "VISKEN", "DC", "ontinue"):
            self.assertNotIn(skipped, text)
        self.assertIn("Did you save my life", speak(CHOICES_NO_NUMBERS, READ_DEFAULT)[0])
        self.assertNotIn("save my life", speak(CHOICES_NO_NUMBERS, ())[0])

    def test_names_and_checks_are_spoken_naturally(self):
        text, _ = speak(CHECKS_AND_NAME, ("names", "checks"))
        self.assertIn("Visken, Local Mortician. ", text)
        self.assertIn("Intelligence, difficulty 11: success. A great perch.", text)
        self.assertNotIn("ontinue", text)

    def test_buttons_and_reply_only_when_asked(self):
        self.assertIn("Continue.", speak(CHECKS_AND_NAME, ("buttons",))[0])
        self.assertIn("Look around the room", speak(REPLY, ("reply",))[0])
        self.assertNotIn("Look around the room", speak(REPLY, ())[0])

    def test_name_is_not_repeated_for_text_added_under_the_same_heading(self):
        _, heard = speak(CHOICES_NO_NUMBERS[:2], ("names",))
        text, _ = speak(CHOICES_NO_NUMBERS[:3], ("names",), heard)
        self.assertEqual(text, '"Wonderful."')

    def test_same_speaker_in_a_new_block_is_named_again(self):
        _, heard = speak(CHOICES_NO_NUMBERS[:2], ("names",))
        later = CHOICES_NO_NUMBERS[:2] + [(107, 712, 39, "VISKEN,LOCAL MORTICIAN"),
                                          (139, 756, 35, '"Take a seat, Cleric."')]
        self.assertEqual(speak(later, ("names",), heard)[0], 'Visken, Local Mortician. "Take a seat, Cleric."')

    def test_nothing_new_says_nothing_even_with_buttons_on(self):
        read = ("names", "checks", "buttons", "choices", "reply")
        _, heard = speak(REPLY, read)
        self.assertEqual(speak(REPLY, read, heard)[0], "")

    def test_a_choice_list_shown_again_is_not_reread(self):
        _, heard = speak(CHOICES_NO_NUMBERS, READ_DEFAULT)
        self.assertEqual(speak(CHOICES_NO_NUMBERS[-3:] + [(108, 55, 36, "VISKEN")], READ_DEFAULT, heard)[0], "")


class TestNarratorUsesTheChoices(unittest.TestCase):
    def test_switches_apply_to_what_is_spoken(self):
        spoken = []

        class Proc:
            def kill(self):
                pass

            def wait(self, timeout=None):
                return 0

        narrator = Narrator(speak=lambda t: (spoken.append(t), Proc())[1], settle_sec=0.05)
        self.addCleanup(narrator.stop)
        narrator.dialogue_panel = True
        narrator.read_kinds = {"names"}
        entries = parse_panel(CHOICES_NO_NUMBERS)[0]
        narrator.say("ignored when entries are given", entries)
        time.sleep(0.25)
        narrator.say("same again", entries)
        time.sleep(0.25)
        self.assertEqual(len(spoken), 1)
        self.assertTrue(spoken[0].startswith("Visken, Local Mortician."))
        self.assertNotIn("save my life", spoken[0])


if __name__ == "__main__":
    unittest.main()
