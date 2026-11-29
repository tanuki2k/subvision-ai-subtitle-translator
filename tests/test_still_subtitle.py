import unittest

import cv2
import numpy as np

from subvision.ocr_engine import SubtitleOCREngine

BOX = {"left": 0, "top": 0, "width": 1000, "height": 120}


class StillScreen:
    monitors = [BOX]
    frame = np.zeros((120, 1000, 4), np.uint8)

    def grab(self, _box):
        return self.frame


class TestStillSubtitle(unittest.TestCase):
    def test_subtitle_over_a_still_background_is_read(self):
        engine, screen = SubtitleOCREngine(), StillScreen()
        for _ in range(6):
            engine.capture_and_read(BOX, screen)
        screen.frame = screen.frame.copy()
        cv2.putText(screen.frame, "The bridge is out, take the road.", (60, 75),
                    cv2.FONT_HERSHEY_SIMPLEX, 1.2, (255, 255, 255, 255), 2, cv2.LINE_AA)
        results = [engine.capture_and_read(BOX, screen)[:2] for _ in range(6)]
        texts = [text for status, text in results if status == "NEW_TEXT"]
        self.assertEqual(len(texts), 1, results)
        self.assertIn("bridge", texts[0].lower())


if __name__ == "__main__":
    unittest.main()
