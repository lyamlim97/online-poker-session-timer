from __future__ import annotations

import math

from PySide6.QtCore import QPoint, Qt, Signal
from PySide6.QtGui import QGuiApplication, QMouseEvent
from PySide6.QtWidgets import QFrame, QHBoxLayout, QLabel, QPushButton, QVBoxLayout, QWidget

from poker_timer.controller import SessionController, format_duration
from poker_timer.core.models import BlockState, Snapshot

WIDTH, HEIGHT = 260, 105
SCREEN_MARGIN = 24

STYLE = """
#root { background: #23272e; border: 1px solid #454b55; border-radius: 8px; }
#root[state="running"] { background: #1d4a2e; }
#root[state="warning"] { background: #7a5a00; }
#root[state="overtime"] { background: #8a1f1f; }
#root[state="break"] { background: #1f4a7a; }
#root[state="paused"] { background: #45484f; }
QLabel { color: #f2f2f2; }
#time { font-family: Consolas, monospace; font-size: 36px; font-weight: 600; }
#meta { color: #d8d8d8; font-size: 12px; }
QPushButton {
    color: #f2f2f2; background: rgba(255, 255, 255, 0.12);
    border: 1px solid rgba(255, 255, 255, 0.25); border-radius: 4px; padding: 4px 9px;
    font-size: 12px;
}
QPushButton:hover { background: rgba(255, 255, 255, 0.22); }
QPushButton:disabled { color: rgba(255, 255, 255, 0.4); }
"""


def countdown_text(secs: float) -> str:
    return format_duration(math.ceil(secs))


class Overlay(QWidget):
    """Small always-on-top timer. Talks only to the controller."""

    stop_requested = Signal()

    def __init__(self, controller: SessionController) -> None:
        super().__init__(
            None,
            Qt.WindowType.Tool
            | Qt.WindowType.FramelessWindowHint
            | Qt.WindowType.WindowStaysOnTopHint
            | Qt.WindowType.WindowDoesNotAcceptFocus,
        )
        self._controller = controller
        self._drag_offset: QPoint | None = None
        self._state: BlockState | None = None
        self.setAttribute(Qt.WidgetAttribute.WA_ShowWithoutActivating)
        self.setAttribute(Qt.WidgetAttribute.WA_TranslucentBackground)
        self.setFixedSize(WIDTH, HEIGHT)
        self.setStyleSheet(STYLE)

        self._root = QFrame(self)
        self._root.setObjectName("root")
        self._time = QLabel(objectName="time")
        self._block = QLabel(objectName="meta")
        self._session = QLabel(objectName="meta")
        self._primary = QPushButton()
        self._stop = QPushButton("Stop")
        for button in (self._primary, self._stop):
            button.setFocusPolicy(Qt.FocusPolicy.NoFocus)
            button.setCursor(Qt.CursorShape.PointingHandCursor)

        meta = QVBoxLayout()
        meta.setSpacing(0)
        meta.addWidget(self._block, alignment=Qt.AlignmentFlag.AlignRight)
        meta.addWidget(self._session, alignment=Qt.AlignmentFlag.AlignRight)
        top = QHBoxLayout()
        top.addWidget(self._time, 1)
        top.addLayout(meta)
        buttons = QHBoxLayout()
        buttons.addWidget(self._primary, 1)
        buttons.addWidget(self._stop)
        inner = QVBoxLayout(self._root)
        inner.setContentsMargins(11, 5, 9, 9)
        inner.setSpacing(2)
        inner.addLayout(top)
        inner.addLayout(buttons)
        outer = QVBoxLayout(self)
        outer.setContentsMargins(0, 0, 0, 0)
        outer.addWidget(self._root)

        self._primary.clicked.connect(self._on_primary)
        self._stop.clicked.connect(self.stop_requested)
        controller.snapshot_changed.connect(self.render)
        controller.block_ended.connect(self.bring_to_front)
        self.render(controller.snapshot())

    @property
    def state(self) -> BlockState | None:
        return self._state

    @property
    def primary_text(self) -> str:
        return self._primary.text()

    def place(self) -> None:
        saved = self._controller.overlay_pos()
        if saved is not None and QGuiApplication.screenAt(QPoint(*saved)) is not None:
            self.move(*saved)
            return
        screen = QGuiApplication.primaryScreen().availableGeometry()
        self.move(screen.right() - WIDTH - SCREEN_MARGIN, screen.bottom() - HEIGHT - SCREEN_MARGIN)

    def bring_to_front(self) -> None:
        self.show()
        self.raise_()

    def render(self, snap: Snapshot) -> None:
        self._time.setText(self._time_text(snap))
        self._block.setText(self._block_text(snap))
        self._session.setText(format_duration(snap.session_played))
        self._update_buttons(snap)
        if snap.state is not self._state:
            self._state = snap.state
            self._root.setProperty("state", snap.state.value)
            self._root.style().unpolish(self._root)
            self._root.style().polish(self._root)

    def _time_text(self, snap: Snapshot) -> str:
        match snap.state:
            case BlockState.IDLE:
                return countdown_text(self._controller.settings.block_secs)
            case BlockState.OVERTIME:
                return "+" + format_duration(snap.overtime)
            case BlockState.BREAK:
                return countdown_text(snap.break_remaining)
            case _:
                return countdown_text(snap.remaining)

    @staticmethod
    def _block_text(snap: Snapshot) -> str:
        match snap.state:
            case BlockState.IDLE:
                return "Ready"
            case BlockState.BREAK:
                return "Break"
            case BlockState.PAUSED:
                return f"Block {snap.block_no} · paused"
            case BlockState.OVERTIME:
                return f"Block {snap.block_no} · over"
            case _:
                return f"Block {snap.block_no}"

    def _update_buttons(self, snap: Snapshot) -> None:
        text, enabled = {
            BlockState.IDLE: ("Start", True),
            BlockState.RUNNING: ("Pause", True),
            BlockState.WARNING: ("Pause", True),
            BlockState.PAUSED: ("Resume", True),
            BlockState.OVERTIME: ("Take break" if snap.needs_break else "Continue", True),
            BlockState.BREAK: ("Continue (locked)", False),
        }[snap.state]
        self._primary.setText(text)
        self._primary.setEnabled(enabled)
        self._stop.setVisible(snap.state is not BlockState.IDLE)

    def _on_primary(self) -> None:
        match self._state:
            case BlockState.IDLE:
                self._controller.start()
            case BlockState.RUNNING | BlockState.WARNING | BlockState.PAUSED:
                self._controller.toggle_pause()
            case BlockState.OVERTIME:
                self._controller.continue_block()

    def mousePressEvent(self, event: QMouseEvent) -> None:
        if event.button() is Qt.MouseButton.LeftButton:
            self._drag_offset = event.globalPosition().toPoint() - self.frameGeometry().topLeft()
            event.accept()

    def mouseMoveEvent(self, event: QMouseEvent) -> None:
        if self._drag_offset is not None and event.buttons() & Qt.MouseButton.LeftButton:
            self.move(event.globalPosition().toPoint() - self._drag_offset)
            event.accept()

    def mouseReleaseEvent(self, event: QMouseEvent) -> None:
        if self._drag_offset is not None:
            self._drag_offset = None
            self._controller.save_overlay_pos(self.x(), self.y())
            event.accept()
