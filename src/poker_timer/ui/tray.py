from __future__ import annotations

from collections.abc import Callable

from PySide6.QtCore import QObject, Signal
from PySide6.QtGui import QAction
from PySide6.QtWidgets import QMenu, QSystemTrayIcon

from poker_timer.controller import SessionController
from poker_timer.core.models import BlockState, Snapshot


class Tray(QObject):
    """Tray icon menu. Dialog-backed actions are emitted as signals for the app to handle."""

    stop_requested = Signal()
    settings_requested = Signal()
    quit_requested = Signal()
    toggle_overlay_requested = Signal()

    def __init__(self, icon: QSystemTrayIcon, controller: SessionController) -> None:
        super().__init__(icon)
        self._icon = icon
        self._menu = QMenu()
        self._start = self._add("Start", controller.start)
        self._pause = self._add("Pause", controller.toggle_pause)
        self._stop = self._add("Stop…", self.stop_requested.emit)
        self._menu.addSeparator()
        self._overlay = self._add("Hide overlay", self.toggle_overlay_requested.emit)
        click_through = self._add("Click-through (coming in v1)", lambda: None)
        click_through.setEnabled(False)
        self._add("Settings…", self.settings_requested.emit)
        self._menu.addSeparator()
        self._add("Quit", self.quit_requested.emit)
        icon.setContextMenu(self._menu)
        icon.activated.connect(self._on_activated)
        controller.snapshot_changed.connect(self.render)
        self._tooltip = ""

    def set_overlay_visible(self, visible: bool) -> None:
        self._overlay.setText("Hide overlay" if visible else "Show overlay")

    def render(self, snap: Snapshot) -> None:
        idle = snap.state is BlockState.IDLE
        self._start.setEnabled(idle)
        self._stop.setEnabled(not idle)
        self._pause.setEnabled(
            snap.state in (BlockState.RUNNING, BlockState.WARNING, BlockState.PAUSED)
        )
        self._pause.setText("Resume" if snap.state is BlockState.PAUSED else "Pause")
        tooltip = "Poker Timer" if idle else f"Poker Timer: block {snap.block_no}, {snap.state}"
        if tooltip != self._tooltip:
            self._tooltip = tooltip
            self._icon.setToolTip(tooltip)

    def _add(self, text: str, slot: Callable[[], object]) -> QAction:
        action = self._menu.addAction(text)
        action.triggered.connect(lambda _checked=False: slot())
        return action

    def _on_activated(self, reason: QSystemTrayIcon.ActivationReason) -> None:
        if reason is QSystemTrayIcon.ActivationReason.Trigger:
            self.toggle_overlay_requested.emit()
