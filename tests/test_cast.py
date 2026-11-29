"""Who is speaking: quoted lines under a name, and the skill behind a check."""

import json
import os
import tempfile
import unittest
from unittest import mock

from subvision.dialogue import READ_OPTIONS, panel_segments, skill_of
from subvision.narrator import VoiceEngines
from subvision.voice_packs import VoicePackManager

VISKEN = ("name", "VISKEN,LOCAL MORTICIAN")


def kinds(entries, heard=(), read=()):
    segments, remember = panel_segments(entries, list(heard), set(read))
    return segments, remember


class TestQuotedSpeech(unittest.TestCase):
    def test_only_quoted_words_belong_to_the_speaker(self):
        segments, _ = kinds([VISKEN, ("body", 'The pale man looks up. "Up and about?" He smiles.')])
        self.assertEqual(
            segments,
            [(None, "The pale man looks up."), ("say:VISKEN,LOCAL MORTICIAN", '"Up and about?"'),
             (None, "He smiles.")],
        )

    def test_a_quote_over_several_sentences_stays_with_the_speaker(self):
        segments, _ = kinds([VISKEN, ("body", '"I am Visken. Local entrepreneur. Ask me." He waits.')])
        self.assertEqual([k for k, _ in segments], ["say:VISKEN,LOCAL MORTICIAN"] * 3 + [None])

    def test_a_quote_inside_a_sentence_is_split_off(self):
        segments, _ = kinds([VISKEN, ("body", 'He says "go away" quietly.')])
        self.assertEqual(
            segments,
            [(None, "He says"), ("say:VISKEN,LOCAL MORTICIAN", '"go away"'), (None, "quietly.")],
        )

    def test_a_quote_whose_start_scrolled_away_is_still_a_quote(self):
        segments, _ = kinds([VISKEN, ("body", 'just let me know." He smiles.')])
        self.assertEqual([k for k, _ in segments], ["say:VISKEN,LOCAL MORTICIAN", None])

    def test_speaker_is_remembered_when_the_heading_scrolls_away(self):
        _, heard = kinds([VISKEN, ("body", '"Up and about, are we?"')])
        segments, _ = kinds([("body", '"Up and about, are we?" "Wonderful."')], heard)
        self.assertEqual(segments, [("say:VISKEN,LOCAL MORTICIAN", '"Wonderful."')])

    def test_unknown_speaker_goes_to_the_narrator(self):
        segments, _ = kinds([("body", '"Who said this?"')])
        self.assertEqual(segments, [(None, '"Who said this?"')])

    def test_a_check_ends_the_speakers_turn(self):
        segments, _ = kinds([VISKEN, ("check", "WISDOM DC 14: SUCCESS"), ("body", 'He lied: "no."')])
        self.assertTrue(all(k == "checks:wisdom" for k, _ in segments), segments)


class TestSkills(unittest.TestCase):
    def test_all_six_skills_are_recognised_even_when_misread(self):
        for heading, skill in (
            ("STRENGTH DC 8: SUCCESS", "strength"), ("DEXTERITY DC 9: FAILURE", "dexterity"),
            ("CONSTITUTION DC9: SUCCESS", "constitution"), ("INTELLlGENCE DC 11: SUCCESS", "intelligence"),
            ("WISDOM DC 14: SUCCESS", "wisdom"), ("CHARISMA DC 12: SUCCESS", "charisma"),
            ("DC 15: SUCCESS", None), ("LUCK DC 5: SUCCESS", None),
        ):
            self.assertEqual(skill_of(heading), skill, heading)

    def test_a_check_without_a_skill_continues_the_last_one(self):
        entries = [("check", "INTELLIGENCE DC 12: SUCCESS"), ("body", "Stone tables."),
                   ("check", "DC 15: SUCCESS"), ("body", "A temple."),
                   ("check", "DC 17: SUCCESS"), ("body", "A temple to Jor.")]
        self.assertEqual({k for k, _ in kinds(entries)[0]}, {"checks:intelligence"})

    def test_the_skill_is_remembered_when_its_heading_scrolls_away(self):
        _, heard = kinds([("check", "INTELLIGENCE DC 12: SUCCESS"), ("body", "These stone tables were altars.")])
        later = [("body", "These stone tables were altars."), ("check", "DC 15: SUCCESS"), ("body", "A temple.")]
        self.assertEqual(kinds(later, heard)[0], [("checks:intelligence", "A temple.")])

    def test_a_name_in_between_forgets_the_skill(self):
        entries = [("check", "WISDOM DC 14: SUCCESS"), ("body", "Eyes."), VISKEN, ("body", "He sits."),
                   ("check", "DC 15: SUCCESS"), ("body", "Something.")]
        self.assertEqual(kinds(entries)[0][-1], ("checks", "Something."))

    def test_skill_voice_applies_when_the_heading_is_not_read(self):
        entries = [("check", "WISDOM DC 14: SUCCESS"), ("body", "Eyes.")]
        self.assertEqual(kinds(entries)[0], [("checks:wisdom", "Eyes.")])
        self.assertEqual({k for k, _ in kinds(entries, read=READ_OPTIONS)[0]}, {"checks:wisdom"})


class TestVoicePacks(unittest.TestCase):
    PACK = {
        "name": "Test Game",
        "rules": [
            {"when": {"race": "dwarf", "gender": "male"}, "voices": ["bm_lewis"], "speed": 0.9},
            {"when": {"gender": "female"}, "voices": ["bf_emma", "bf_alice", "nope"]},
        ],
        "skills": {"Wisdom": "bf_emma", "Strength": "not_a_voice"},
        "characters": {
            "Visken, Local Mortician": {"race": "Human", "gender": "male", "voice": "am_michael"},
            "Old Borin": {"race": "Exile dwarf", "gender": "male"},
            "Hild": {"race": "Human", "gender": "female", "speed": 5},
            "Nobody": {"race": "Human"},
        },
    }

    def setUp(self):
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.shipped, self.user = (os.path.join(folder.name, n) for n in ("app", "user"))
        os.makedirs(self.shipped)
        os.makedirs(self.user)
        self.write(self.shipped, "game.json", self.PACK)

    def write(self, folder, name, data):
        with open(os.path.join(folder, name), "w", encoding="utf-8") as f:
            f.write(data if isinstance(data, str) else json.dumps(data))

    def pack(self):
        return VoicePackManager([self.shipped, self.user]).packs["game"]

    def test_own_voice_then_rules_then_nothing(self):
        pack = self.pack()
        self.assertEqual(pack.character_voice("VISKEN,LOCAL MORTICIAN"), "am_michael")
        self.assertEqual(pack.character_voice("OLD BORIN"), "bm_lewis@0.9")
        self.assertIn(pack.character_voice("HILD"), ("bf_emma@1.2", "bf_alice@1.2"))  # speed is limited
        self.assertEqual(pack.character_voice("HILD"), self.pack().character_voice("Hild"))
        self.assertIsNone(pack.character_voice("NOBODY"))  # no gender: left to the narrator
        self.assertIsNone(pack.character_voice("SOMEONE ELSE"))

    def test_small_reading_mistakes_still_match(self):
        self.assertEqual(self.pack().character_voice("VlSKEN, LOCAL MORTICIAN"), "am_michael")

    def test_skills_ignore_unknown_voices(self):
        self.assertEqual(self.pack().skills, {"wisdom": "bf_emma"})

    def test_the_users_file_wins_and_bad_files_are_skipped(self):
        self.write(self.user, "game.json", {"name": "Mine", "characters": {}})
        self.write(self.user, "broken.json", "{not json")
        self.write(self.user, "list.json", "[1]")
        manager = VoicePackManager([self.shipped, self.user])
        self.assertEqual([p.name for p in manager.packs.values()], ["Mine"])

    def test_speed_reaches_kokoro(self):
        engines = VoiceEngines(".")
        engines._kokoro = mock.MagicMock()
        engines._kokoro.create.return_value = (__import__("numpy").zeros(10), 24000)
        with tempfile.TemporaryDirectory() as folder:
            engines._synthesize("bm_lewis@0.9", "Hello.", os.path.join(folder, "a.wav"))
        engines._kokoro.create.assert_called_once_with("Hello.", voice="bm_lewis", lang="en-gb", speed=0.9)


if __name__ == "__main__":
    unittest.main()
