import unittest

import numpy as np
from PyQt6.QtGui import QImage

from subvision.screen_capture import crop, image_to_bgra


class TestScreenCapture(unittest.TestCase):
    def setUp(self):
        self.frame = np.zeros((100, 200, 4), dtype=np.uint8)
        self.frame[30, 50] = (1, 2, 3, 255)

    def test_crop_is_relative_to_the_screen_origin(self):
        out = crop(self.frame, {"left": 1050, "top": 530, "width": 40, "height": 20}, (1000, 500))
        self.assertEqual(out.shape, (20, 40, 4))
        self.assertEqual(tuple(out[0, 0]), (1, 2, 3, 255))

    def test_area_outside_the_frame_is_black(self):
        out = crop(self.frame + 9, {"left": 180, "top": -10, "width": 40, "height": 20}, (0, 0))
        self.assertEqual(out.shape, (20, 40, 4))
        self.assertTrue((out[:10] == 0).all())
        self.assertTrue((out[10:, 20:] == 0).all())
        self.assertTrue((out[10:, :20] == 9).all())

    def test_no_frame_yet_gives_black(self):
        out = crop(None, {"left": 0, "top": 0, "width": 40, "height": 20}, (0, 0))
        self.assertEqual(out.shape, (20, 40, 4))
        self.assertFalse(out.any())

    def test_image_converts_to_blue_green_red_order(self):
        image = QImage(7, 3, QImage.Format.Format_RGB888)
        image.fill(0)
        image.setPixel(6, 2, 0xFF102030)  # red 0x10, green 0x20, blue 0x30
        out = image_to_bgra(image)
        self.assertEqual(out.shape, (3, 7, 4))
        self.assertEqual(tuple(out[2, 6][:3]), (0x30, 0x20, 0x10))


if __name__ == "__main__":
    unittest.main()
