from __future__ import annotations

from PySide6.QtCore import QPointF, Qt
from PySide6.QtGui import QColor, QIcon, QPainter, QPen, QPixmap

SIZE = 64


def app_icon() -> QIcon:
    pixmap = QPixmap(SIZE, SIZE)
    pixmap.fill(Qt.GlobalColor.transparent)
    painter = QPainter(pixmap)
    painter.setRenderHint(QPainter.RenderHint.Antialiasing)
    painter.setBrush(QColor("#1e7a46"))
    painter.setPen(QPen(QColor("#f0f0f0"), 4))
    painter.drawEllipse(4, 4, SIZE - 8, SIZE - 8)
    centre = QPointF(SIZE / 2, SIZE / 2)
    hand = QPen(QColor("#f0f0f0"), 5)
    hand.setCapStyle(Qt.PenCapStyle.RoundCap)
    painter.setPen(hand)
    painter.drawLine(centre, QPointF(SIZE / 2, 16))
    painter.drawLine(centre, QPointF(SIZE - 20, SIZE / 2))
    painter.end()
    return QIcon(pixmap)
