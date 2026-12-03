"""
SubVision AI — Wayland screen capture through the desktop's screen-sharing portal.

mss only returns black frames on Wayland. This class offers the two things the OCR
pipeline uses from mss (`monitors` and `grab()`) on top of Qt's QScreenCapture.
"""

import os
import sys
import threading
from typing import Dict, Optional, Tuple

import numpy as np
from PyQt6.QtCore import QObject, pyqtSignal
from PyQt6.QtGui import QImage

from subvision.i18n import ui


def needs_screen_share() -> bool:
    # XDG_SESSION_TYPE stays "wayland" when the app runs through XWayland.
    return sys.platform.startswith("linux") and os.environ.get("XDG_SESSION_TYPE") == "wayland"


def image_to_bgra(image: QImage) -> np.ndarray:
    image = image.convertToFormat(QImage.Format.Format_RGB32)  # BGRA in memory
    bits = image.constBits()
    bits.setsize(image.sizeInBytes())
    rows = np.frombuffer(bits, np.uint8).reshape(image.height(), image.bytesPerLine() // 4, 4)
    return rows[:, : image.width()].copy()


def crop(frame: Optional[np.ndarray], box: Dict[str, int], origin: Tuple[int, int]) -> np.ndarray:
    """Cuts `box` (desktop coordinates) out of the frame. Anything outside it is black."""
    width, height = box["width"], box["height"]
    out = np.zeros((height, width, 4), dtype=np.uint8)
    if frame is None:
        return out
    x, y = box["left"] - origin[0], box["top"] - origin[1]
    x0, y0 = max(x, 0), max(y, 0)
    x1, y1 = min(x + width, frame.shape[1]), min(y + height, frame.shape[0])
    if x1 > x0 and y1 > y0:
        out[y0 - y : y1 - y, x0 - x : x1 - x] = frame[y0:y1, x0:x1]
    return out


class ScreenShareCapture(QObject):
    """
    Create and start on the main thread. `grab()` is safe to call from a worker thread.
    shortcut: captures the primary screen only; add a screen choice for multi-monitor use.
    """

    is_window = False  # screens only; PortalCapture handles windows
    first_frame = pyqtSignal()
    failed = pyqtSignal(str)

    def __init__(self, screen, parent=None) -> None:
        super().__init__(parent)
        from PyQt6.QtMultimedia import QMediaCaptureSession, QScreenCapture, QVideoSink

        geometry, ratio = screen.geometry(), screen.devicePixelRatio()
        self._origin = (geometry.left(), geometry.top())
        self._size = (round(geometry.width() * ratio), round(geometry.height() * ratio))
        self.monitors = [
            {
                "left": self._origin[0],
                "top": self._origin[1],
                "width": self._size[0],
                "height": self._size[1],
            }
        ]
        self.has_frame = False
        self._lock = threading.Lock()
        self._new_frame = None
        self._image: Optional[np.ndarray] = None

        self._session = QMediaCaptureSession(self)
        self._capture = QScreenCapture(self)
        self._capture.setScreen(screen)
        self._sink = QVideoSink(self)
        self._session.setScreenCapture(self._capture)
        self._session.setVideoSink(self._sink)
        self._sink.videoFrameChanged.connect(self._on_frame)
        self._capture.errorOccurred.connect(lambda _error, message: self.failed.emit(message))

    def start(self) -> None:
        self._capture.start()

    def stop(self) -> None:
        self._capture.stop()

    def _on_frame(self, frame) -> None:
        if not frame.isValid():
            return
        size = (frame.width(), frame.height())
        if size != self._size:
            self._sink.videoFrameChanged.disconnect(self._on_frame)
            self.failed.emit(
                ui(f"The shared image is {size[0]}×{size[1]}, but the screen is "
                f"{self._size[0]}×{self._size[1]}. Share your whole primary screen, not a window.", (f"Paylaşılan görüntü {size[0]}×{size[1]}, ancak ekran "
                f"{self._size[0]}×{self._size[1]}. Bir pencere değil, tüm birincil ekranınızı paylaşın."))
            )
            return
        with self._lock:
            self._new_frame = frame  # converted in grab(), only when it's needed
        if not self.has_frame:
            self.has_frame = True
            self.first_frame.emit()

    def grab(self, box: Dict[str, int]) -> np.ndarray:
        with self._lock:
            frame, self._new_frame = self._new_frame, None
        if frame is not None:
            self._image = image_to_bgra(frame.toImage())
        return crop(self._image, box, self._origin)

    # The worker uses this in place of `with mss.mss()`; the app owns start and stop.
    def __enter__(self):
        return self

    def __exit__(self, *_exc) -> None:
        return None
