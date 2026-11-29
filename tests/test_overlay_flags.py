import unittest

from PyQt6.QtCore import Qt

from subvision.overlay_ui import overlay_window_flags

W = Qt.WindowType


class TestOverlayFlags(unittest.TestCase):
    def has(self, flags, flag):
        return flags & flag == flag

    def test_x11_overlay_stays_visible_when_the_app_is_inactive(self):
        flags = overlay_window_flags("linux", "xcb")
        # Desktops may hide tool windows along with their app, so it must not be a managed one.
        self.assertTrue(self.has(flags, W.X11BypassWindowManagerHint))
        for needed in (W.FramelessWindowHint, W.WindowStaysOnTopHint, W.WindowTransparentForInput,
                       W.WindowDoesNotAcceptFocus):
            self.assertTrue(self.has(flags, needed), needed)

    def test_windows_keeps_its_tool_window(self):
        flags = overlay_window_flags("win32", "windows")
        self.assertTrue(self.has(flags, W.Tool))
        self.assertFalse(self.has(flags, W.X11BypassWindowManagerHint))


if __name__ == "__main__":
    unittest.main()
