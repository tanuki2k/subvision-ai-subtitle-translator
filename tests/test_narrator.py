import time
import unittest

from subvision.narrator import Narrator


class FakeProc:
    def __init__(self, text):
        self.text = text
        self.killed = False

    def kill(self):
        self.killed = True

    def wait(self, timeout=None):
        return 0


class TestNarrator(unittest.TestCase):
    def setUp(self):
        self.spoken = []

        def speak(text):
            self.spoken.append(FakeProc(text))
            return self.spoken[-1]

        self.narrator = Narrator(speak=speak, settle_sec=0.05)
        self.addCleanup(self.narrator.stop)

    def texts(self):
        return [p.text for p in self.spoken]

    def settle(self):
        time.sleep(0.25)

    def test_only_the_settled_line_is_spoken(self):
        for partial in ("Stay", "Stay behind", "Stay behind me."):
            self.narrator.say(partial)
            time.sleep(0.01)
        self.settle()
        self.assertEqual(self.texts(), ["Stay behind me."])

    def test_same_line_is_not_repeated(self):
        self.narrator.say("Wait!")
        self.settle()
        self.narrator.say("Wait!")  # the overlay layout moved
        self.settle()
        self.assertEqual(self.texts(), ["Wait!"])
        self.assertFalse(self.spoken[0].killed)

    def test_new_line_cuts_off_the_old_one(self):
        self.narrator.say("First line.")
        self.settle()
        self.narrator.say("Second line.")
        self.assertTrue(self.spoken[0].killed)
        self.settle()
        self.assertEqual(self.texts(), ["First line.", "Second line."])

    def test_line_can_repeat_after_the_screen_clears(self):
        self.narrator.say("Run!")
        self.settle()
        self.narrator.forget()
        self.narrator.say("Run!")
        self.settle()
        self.assertEqual(self.texts(), ["Run!", "Run!"])

    def test_speaker_name_is_skipped(self):
        self.narrator.say("Arthur: Hold on!")
        self.settle()
        self.assertEqual(self.texts(), ["Hold on!"])

    def test_stop_silences_and_drops_the_waiting_line(self):
        self.narrator.say("First line.")
        self.settle()
        self.narrator.say("Never heard.")
        self.narrator.stop()
        self.settle()
        self.assertEqual(self.texts(), ["First line."])
        self.assertTrue(self.spoken[0].killed)

    def test_speech_failure_does_not_end_narration(self):
        def flaky(text):
            if text == "Bad.":
                raise OSError("no audio device")
            self.spoken.append(FakeProc(text))
            return self.spoken[-1]

        narrator = Narrator(speak=flaky, settle_sec=0.05)
        self.addCleanup(narrator.stop)
        with self.assertLogs("subvision.narrator"):
            narrator.say("Bad.")
            self.settle()
        narrator.say("Good.")
        self.settle()
        self.assertEqual(self.texts(), ["Good."])


if __name__ == "__main__":
    unittest.main()
