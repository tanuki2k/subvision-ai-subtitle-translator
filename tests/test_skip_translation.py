import os
import tempfile
import unittest

from subvision.exporters import HistoryEntry, export_history_to_srt
from subvision.workers import CaptureTranslateWorker


class UnusableTranslator:
    def try_fast_lookup(self, _text):
        raise AssertionError("translation must be skipped")

    translate_with_metrics = try_fast_lookup


class OneLineEngine:
    last_line_height_px = 20
    last_subtitle_layout = None

    def __init__(self):
        self.worker = None

    def reset_state(self):
        pass

    def capture_and_read(self, _box, _sct):
        self.worker.running = False  # one pass through the loop
        return "NEW_TEXT", "Stay behind me.", 12.0


class NoScreen:
    def __enter__(self):
        return self

    def __exit__(self, *_exc):
        return None


class TestSkipTranslation(unittest.TestCase):
    def test_worker_sends_english_without_translating(self):
        engine = OneLineEngine()
        worker = CaptureTranslateWorker(
            engine, UnusableTranslator(), {"left": 0, "top": 0, "width": 100, "height": 40}, capture=NoScreen()
        )
        engine.worker = worker
        worker.skip_translation = True
        sent = []
        worker.subtitle_updated.connect(lambda *args: sent.append(args))
        worker.run()
        self.assertEqual(len(sent), 1)
        self.assertEqual(sent[0][:4], ("Stay behind me.", "", 12.0, 0.0))

    def test_srt_export_uses_english_when_there_is_no_translation(self):
        entries = [HistoryEntry("12:00:00", "Stay behind me.", "", 1.0)]
        for bilingual in (False, True):
            with tempfile.TemporaryDirectory() as folder:
                path = os.path.join(folder, "out.srt")
                export_history_to_srt(entries, path, bilingual=bilingual)
                with open(path, encoding="utf-8") as f:
                    self.assertEqual(f.read().count("Stay behind me."), 1)


if __name__ == "__main__":
    unittest.main()
