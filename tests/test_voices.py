import threading
import time
import unittest

from subvision.narrator import VOICES, SentenceSpeech, default_voice


class FakePlayer:
    def __init__(self, log, text, seconds):
        self.log, self.text = log, text
        self.done = threading.Event()
        self.killed = False
        log.append(("play", text))
        threading.Timer(seconds, self.done.set).start()

    def wait(self, timeout=None):
        self.done.wait(timeout)
        return 0

    def kill(self):
        self.killed = True
        self.done.set()


class TestSentenceSpeech(unittest.TestCase):
    def setUp(self):
        self.log = []
        self.players = []
        self.texts = {}

    def synthesize(self, sentence, path):
        self.log.append(("make", sentence))
        self.texts[path] = sentence

    def start(self, sentences, seconds=0.05, synthesize=None):
        def play(path):
            self.players.append(FakePlayer(self.log, self.texts[path], seconds))
            return self.players[-1]

        return SentenceSpeech(sentences, synthesize or self.synthesize, play)

    def played(self):
        return [text for event, text in self.log if event == "play"]

    def test_plays_every_sentence_in_order(self):
        self.start(["One.", "Two.", "Three."]).join(2)
        self.assertEqual(self.played(), ["One.", "Two.", "Three."])

    def test_starts_speaking_before_all_sentences_are_made(self):
        self.start(["One.", "Two.", "Three.", "Four.", "Five."], seconds=0.1).join(3)
        self.assertLess(self.log.index(("play", "One.")), self.log.index(("make", "Five.")))

    def test_kill_stops_now_and_plays_nothing_more(self):
        speech = self.start(["One.", "Two.", "Three."], seconds=5)
        time.sleep(0.1)
        started = time.monotonic()
        speech.kill()
        speech.wait()
        self.assertLess(time.monotonic() - started, 0.5)
        speech.join(2)
        self.assertEqual(self.played(), ["One."])
        self.assertTrue(self.players[0].killed)

    def test_kill_does_not_wait_for_a_sentence_being_made(self):
        speech = self.start(["One."], synthesize=lambda *_: time.sleep(1))
        time.sleep(0.05)
        started = time.monotonic()
        speech.kill()
        speech.wait()
        self.assertLess(time.monotonic() - started, 0.5)
        speech.join(2)
        self.assertEqual(self.played(), [])

    def test_a_failure_is_logged(self):
        def broken(*_):
            raise RuntimeError("bad voice file")

        with self.assertLogs("subvision.narrator"):
            self.start(["One."], synthesize=broken).join(2)


class TestVoiceChoice(unittest.TestCase):
    def test_george_is_the_default(self):
        self.assertEqual(default_voice(None, list(VOICES)), "bm_george")

    def test_saved_voice_wins_when_available(self):
        self.assertEqual(default_voice("am_michael", list(VOICES)), "am_michael")

    def test_falls_back_to_what_is_installed(self):
        self.assertEqual(default_voice("am_michael", ["piper_lessac"]), "piper_lessac")
        self.assertIsNone(default_voice("am_michael", []))


if __name__ == "__main__":
    unittest.main()
