"""
SubVision AI — draw the subtitle region on a picture of the shared window. Wayland doesn't
say where a window is on screen, so the on-screen selector can't be used for one.
"""

from typing import Dict, Optional, Tuple

import numpy as np
from PyQt6.QtCore import QPoint, QRect, QSize, Qt
from PyQt6.QtGui import QImage, QPixmap
from PyQt6.QtWidgets import QDialog, QLabel, QRubberBand, QVBoxLayout

from subvision.i18n import ui


def map_to_frame(rect: QRect, shown: QSize, frame: Tuple[int, int]) -> Dict[str, int]:
    """Converts a box drawn on the scaled picture into the window's own pixels."""
    rect = rect.intersected(QRect(QPoint(0, 0), shown))
    scale_x, scale_y = frame[0] / shown.width(), frame[1] / shown.height()
    return {
        "left": round(rect.x() * scale_x),
        "top": round(rect.y() * scale_y),
        "width": round(rect.width() * scale_x),
        "height": round(rect.height() * scale_y),
    }


class _Picture(QLabel):
    def __init__(self, pixmap: QPixmap, on_drawn) -> None:
        super().__init__()
        self.setPixmap(pixmap)
        self.setFixedSize(pixmap.size())
        self.setCursor(Qt.CursorShape.CrossCursor)
        self._band = QRubberBand(QRubberBand.Shape.Rectangle, self)
        self._start: Optional[QPoint] = None
        self._on_drawn = on_drawn

    def mousePressEvent(self, event) -> None:
        if event.button() == Qt.MouseButton.LeftButton:
            self._start = event.position().toPoint()
            self._band.setGeometry(QRect(self._start, QSize()))
            self._band.show()

    def mouseMoveEvent(self, event) -> None:
        if self._start is not None:
            self._band.setGeometry(QRect(self._start, event.position().toPoint()).normalized())

    def mouseReleaseEvent(self, event) -> None:
        if event.button() == Qt.MouseButton.LeftButton and self._start is not None:
            rect = QRect(self._start, event.position().toPoint()).normalized()
            self._start = None
            self._on_drawn(rect)


def pick_region(frame: np.ndarray, parent=None) -> Optional[Dict[str, int]]:
    """Shows the picture (BGRx, never saved) and returns the drawn box, or None if cancelled."""
    height, width = frame.shape[:2]
    image = QImage(frame.tobytes(), width, height, width * 4, QImage.Format.Format_RGB32).copy()
    dialog = QDialog(parent)
    dialog.setWindowTitle(ui("Select the Subtitle Region", "Altyazı Bölgesini Seçin"))
    available = dialog.screen().availableGeometry()
    pixmap = QPixmap.fromImage(image)
    limit = QSize(int(available.width() * 0.85), int(available.height() * 0.8))
    if width > limit.width() or height > limit.height():
        pixmap = pixmap.scaled(
            limit, Qt.AspectRatioMode.KeepAspectRatio, Qt.TransformationMode.SmoothTransformation
        )
    chosen = {}

    def on_drawn(rect: QRect) -> None:
        roi = map_to_frame(rect, pixmap.size(), (width, height))
        if roi["width"] >= 40 and roi["height"] >= 18:
            chosen.update(roi)
            dialog.accept()

    layout = QVBoxLayout(dialog)
    layout.addWidget(
        QLabel(ui("Drag over the area where the subtitles appear · Cancel: Esc",
                  "Altyazıların çıktığı alanı fareyle sürükleyin · İptal: Esc"))
    )
    layout.addWidget(_Picture(pixmap, on_drawn))
    return chosen if dialog.exec() == QDialog.DialogCode.Accepted else None
