from __future__ import annotations

import sys

from PySide6.QtWidgets import QApplication, QDialog, QSystemTrayIcon

from poker_timer.controller import SessionController
from poker_timer.core.models import BlockState
from poker_timer.data.repository import Repository, default_db_path
from poker_timer.platform.notifier import Notifier
from poker_timer.ui import dialogs
from poker_timer.ui.icon import app_icon
from poker_timer.ui.overlay import Overlay
from poker_timer.ui.tray import Tray


class App:
    """Builds the widgets, wires them to the controller and owns the dialog flows."""

    def __init__(self, qt_app: QApplication, repo: Repository) -> None:
        self._qt_app = qt_app
        icon = app_icon()
        qt_app.setWindowIcon(icon)
        self._tray_icon = QSystemTrayIcon(icon)
        self.controller = SessionController(repo, Notifier(self._tray_icon))
        self.overlay = Overlay(self.controller)
        self.tray = Tray(self._tray_icon, self.controller)

        self.overlay.stop_requested.connect(self._on_stop)
        self.tray.stop_requested.connect(self._on_stop)
        self.tray.settings_requested.connect(self._on_settings)
        self.tray.quit_requested.connect(self._on_quit)
        self.tray.toggle_overlay_requested.connect(self._toggle_overlay)
        self.controller.gap_detected.connect(self._on_gap)
        self._tray_icon.messageClicked.connect(self._show_overlay)

    def start(self) -> None:
        self._tray_icon.show()
        self.overlay.place()
        self._show_overlay()
        info = self.controller.pending_recovery()
        if info is not None:
            choice = dialogs.ask_recovery(info)
            self.controller.recover(
                resume=choice is not dialogs.RecoveryChoice.CLOSE,
                count_downtime=choice is dialogs.RecoveryChoice.RESUME_COUNT_DOWNTIME,
            )
        self.controller.start_ticking()

    def shutdown(self) -> None:
        self.controller.shutdown()
        self._tray_icon.hide()

    def _on_stop(self) -> None:
        if dialogs.confirm_stop():
            self.controller.stop()

    def _on_quit(self) -> None:
        if self.controller.snapshot().state is not BlockState.IDLE:
            if not dialogs.confirm_stop(quitting=True):
                return
            self.controller.stop()
        self._qt_app.quit()

    def _on_settings(self) -> None:
        dialog = dialogs.SettingsDialog(self.controller.settings)
        if dialog.exec() == QDialog.DialogCode.Accepted:
            self.controller.update_settings(dialog.settings())

    def _on_gap(self, secs: float) -> None:
        self.controller.resolve_gap(dialogs.ask_gap_counts_as_played(secs))

    def _toggle_overlay(self) -> None:
        if self.overlay.isVisible():
            self.overlay.hide()
            self.tray.set_overlay_visible(False)
        else:
            self._show_overlay()

    def _show_overlay(self) -> None:
        self.overlay.bring_to_front()
        self.tray.set_overlay_visible(True)


def run() -> int:
    qt_app = QApplication(sys.argv)
    qt_app.setApplicationName("Poker Timer")
    qt_app.setQuitOnLastWindowClosed(False)
    repo = Repository(default_db_path())
    app = App(qt_app, repo)
    app.start()
    try:
        return qt_app.exec()
    finally:
        app.shutdown()
        repo.close()
