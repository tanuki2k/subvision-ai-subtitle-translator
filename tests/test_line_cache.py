import unittest

import numpy as np

from subvision.line_cache import CachedRecognizer
from subvision.ocr_engine import SubtitleOCREngine


class FakeRecognizer:
    """Answers with each line image's first pixel, and records what it was asked to read."""

    rec_batch_num = 1

    def __init__(self):
        self.read = []

    def __call__(self, images, return_word_box=False):
        images = images if isinstance(images, list) else [images]
        self.read.append([int(i[0, 0, 0]) for i in images])
        return [(f"line {int(i[0, 0, 0])}", 0.9) for i in images], 0.5


def line(value, width=40):
    return np.full((8, width, 3), value, np.uint8)


class TestCachedRecognizer(unittest.TestCase):
    def setUp(self):
        self.inner = FakeRecognizer()
        self.cached = CachedRecognizer(self.inner, size=3)

    def texts(self, *images):
        return [text for text, _score in self.cached(list(images))[0]]

    def test_only_unseen_lines_are_read_and_order_is_kept(self):
        self.assertEqual(self.texts(line(1), line(2)), ["line 1", "line 2"])
        self.assertEqual(self.texts(line(3), line(1), line(2)), ["line 3", "line 1", "line 2"])
        self.assertEqual(self.inner.read, [[1, 2], [3]])

    def test_nothing_new_means_no_reading(self):
        self.texts(line(1))
        result, elapsed = self.cached([line(1)])
        self.assertEqual((result, elapsed), ([("line 1", 0.9)], 0.0))
        self.assertEqual(len(self.inner.read), 1)

    def test_any_changed_pixel_or_shape_is_read_again(self):
        self.texts(line(1))
        changed = line(1)
        changed[7, 39, 2] = 2
        self.texts(changed, line(1, width=41))
        self.assertEqual(self.inner.read[-1], [1, 1])

    def test_the_oldest_unused_line_is_forgotten(self):
        self.texts(line(1), line(2), line(3))
        self.texts(line(1))  # used again, so it stays
        self.texts(line(4))
        self.texts(line(1), line(3), line(4))
        self.assertEqual(len(self.inner.read), 2)
        self.texts(line(2))
        self.assertEqual(self.inner.read[-1], [2])

    def test_more_lines_than_it_holds_still_works(self):
        images = [line(v) for v in range(6)]
        self.assertEqual(self.texts(*images), [f"line {v}" for v in range(6)])

    def test_clear_and_other_requests_pass_through(self):
        self.texts(line(1))
        self.cached.clear()
        self.texts(line(1))
        self.cached([line(1)], True)  # word boxes aren't cached
        self.assertEqual(len(self.inner.read), 3)
        self.assertEqual(self.cached.rec_batch_num, 1)


class TestEngineUsesIt(unittest.TestCase):
    def test_lines_are_read_one_at_a_time_and_remembered(self):
        engine = SubtitleOCREngine()
        engine.ensure_initialized()
        self.assertIsInstance(engine.ocr.text_rec, CachedRecognizer)
        self.assertEqual(engine.ocr.text_rec.rec_batch_num, 1)


if __name__ == "__main__":
    unittest.main()
