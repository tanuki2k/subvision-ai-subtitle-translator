"""
SubVision AI — app side of the sharing portal helper. Offers the same `monitors` and
`grab()` as mss, for a shared screen or a shared window.
"""

import json
import os
import struct
import subprocess
import threading
import time
from typing import Dict, List, Optional, Tuple

import numpy as np
from PyQt6.QtCore import QObject, pyqtSignal

from subvision.i18n import ui

SYSTEM_PYTHON = "/usr/bin/python3"
HELPER = os.path.join(os.path.dirname(os.path.abspath(__file__)), "portal_capture_helper.py")
_WINDOW = 2
_PROBE = (
    "import gi; gi.require_version('Gst','1.0'); gi.require_version('GstApp','1.0'); "
    "from gi.repository import Gst, GstApp; Gst.init(None); "
    "assert all(map(Gst.ElementFactory.find, ('pipewiresrc','videorate','videoconvert','appsink')))"
)


def helper_available() -> bool:
    """True if the system Python has what the helper needs."""
    try:
        result = subprocess.run(
            [SYSTEM_PYTHON, "-I", "-c", _PROBE], capture_output=True, timeout=15, check=False
        )
    except (OSError, subprocess.TimeoutExpired):
        return False
    return result.returncode == 0


class PortalCapture(QObject):
    """
    Create and start on the main thread. `grab()` is safe to call from a worker thread.
    shortcut: a screen share must be the primary screen; add a screen choice for multi-monitor use.
    """

    first_frame = pyqtSignal()
    cancelled = pyqtSignal()
    resized = pyqtSignal()
    failed = pyqtSignal(str)

    def __init__(
        self,
        screen_rect: Tuple[int, int, int, int],
        max_fps: int = 30,
        command: Optional[List[str]] = None,
        parent=None,
    ) -> None:
        super().__init__(parent)
        left, top, width, height = screen_rect
        self._screen_size = (width, height)
        self.monitors = [{"left": left, "top": top, "width": width, "height": height}]
        self._command = command or [SYSTEM_PYTHON, "-I", HELPER, str(max_fps)]
        self._lock = threading.Lock()
        self._process: Optional[subprocess.Popen] = None
        self._stopping = threading.Event()
        self.is_window = False
        self.has_frame = False
        self.frame_size = (0, 0)

    def start(self) -> None:
        self._process = subprocess.Popen(
            self._command,
            stdin=subprocess.PIPE,
            stdout=subprocess.PIPE,
            stderr=subprocess.DEVNULL,  # an unread pipe would fill up and freeze the helper
        )
        threading.Thread(target=self._connect, name="SubVision-Portal", daemon=True).start()

    def _connect(self) -> None:
        """Waits for the user's choice and for the first image."""
        try:
            status = json.loads(self._process.stdout.readline() or b"{}")
            if status.get("event") == "cancelled":
                self._emit(self.cancelled)
                return
            if status.get("event") != "ready":
                self._fail(status.get("message") or self._ended_message())
                return
            self.is_window = status.get("source_type") == _WINDOW
            deadline = time.monotonic() + 10
            while self._exchange((0, 0, 0, 0))[1] == (0, 0):
                if time.monotonic() > deadline:
                    self._fail(ui("No image arrived from screen sharing.", "Ekran paylaşımından görüntü gelmedi."))
                    return
                if self._stopping.wait(0.1):
                    return
        except (OSError, ValueError, EOFError):
            self._fail(self._ended_message())
            return
        if not self.is_window and self.frame_size != self._screen_size:
            width, height = self.frame_size
            self._fail(
                ui(
                    f"The shared image is {width}×{height}. Share your whole primary screen or one window.",
                    f"Paylaşılan görüntü {width}×{height}. Tüm birincil ekranınızı veya tek bir pencereyi paylaşın.",
                )
            )
            return
        if self.is_window:
            self._follow_window_size()
        self.has_frame = True
        self._emit(self.first_frame)

    @staticmethod
    def _ended_message() -> str:
        return ui("Screen sharing ended.", "Ekran paylaşımı sona erdi.")

    def _emit(self, signal, *args) -> None:
        if not self._stopping.is_set():
            signal.emit(*args)

    def _fail(self, message: str) -> None:
        self._emit(self.failed, message)
        self._stopping.set()  # report once

    def _follow_window_size(self) -> None:
        width, height = self.frame_size
        self.monitors = [{"left": 0, "top": 0, "width": width, "height": height}]

    def _read(self, size: int) -> bytes:
        data = self._process.stdout.read(size)
        if len(data) != size:
            raise EOFError
        return data

    def _exchange(self, box) -> Tuple[np.ndarray, Tuple[int, int]]:
        with self._lock:
            self._process.stdin.write(("%d %d %d %d\n" % box).encode())
            self._process.stdin.flush()
            width, height, frame_w, frame_h = struct.unpack("<4I", self._read(16))
            pixels = bytearray(self._read(width * height * 4))
        if frame_w:
            self.frame_size = (frame_w, frame_h)
        return np.frombuffer(pixels, np.uint8).reshape(height, width, 4), (frame_w, frame_h)

    def grab(self, box: Optional[Dict[str, int]] = None) -> np.ndarray:
        """Returns the box as BGRA, or the whole frame without a box. Black if sharing ended."""
        request = (0, 0, 0, 0)
        if box is not None:
            x, y = box["left"], box["top"]
            if not self.is_window:  # screen boxes use desktop coordinates
                x, y = x - self.monitors[0]["left"], y - self.monitors[0]["top"]
            request = (x, y, box["width"], box["height"])
        size_before = self.frame_size
        try:
            if self._stopping.is_set():
                raise EOFError
            image, _ = self._exchange(request)
        except (OSError, ValueError, EOFError):
            self._fail(self._ended_message())
            width, height = (box["width"], box["height"]) if box else self.frame_size
            return np.zeros((height, width, 4), np.uint8)
        if self.is_window and self.has_frame and self.frame_size != size_before:
            self._follow_window_size()
            self._emit(self.resized)
        return image

    def stop(self) -> None:
        self._stopping.set()
        process = self._process
        if process is None or process.poll() is not None:
            return
        process.terminate()  # also frees a grab() that is waiting for a reply
        try:
            process.wait(2)
        except subprocess.TimeoutExpired:
            process.kill()
            process.wait()

    # The worker uses this in place of `with mss.mss()`; the app owns start and stop.
    def __enter__(self):
        return self

    def __exit__(self, *_exc) -> None:
        return None
