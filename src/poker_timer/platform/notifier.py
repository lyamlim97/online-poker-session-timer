from __future__ import annotations

from importlib import resources
from pathlib import Path

from PySide6.QtCore import QUrl
from PySide6.QtMultimedia import QSoundEffect
from PySide6.QtWidgets import QSystemTrayIcon

from poker_timer.core.models import Settings

TOAST_MS = 5000


def default_sound_path() -> Path:
    return Path(str(resources.files("poker_timer").joinpath("assets/alarm.wav")))


class Notifier:
    """Windows toasts through the tray icon, plus a one-shot chime and a looping alarm."""

    def __init__(self, tray: QSystemTrayIcon) -> None:
        self._tray = tray
        self._once = QSoundEffect()
        self._alarm = QSoundEffect()
        self._alarm.setLoopCount(QSoundEffect.Loop.Infinite.value)
        self._enabled = True

    def apply_settings(self, settings: Settings) -> None:
        self._enabled = settings.sound_enabled
        path = default_sound_path()
        if settings.sound_path and Path(settings.sound_path).is_file():
            path = Path(settings.sound_path)
        url = QUrl.fromLocalFile(str(path))
        self._once.setSource(url)
        self._alarm.setSource(url)
        if not self._enabled:
            self.stop_alarm()

    def toast(self, title: str, message: str) -> None:
        self._tray.showMessage(title, message, QSystemTrayIcon.MessageIcon.Information, TOAST_MS)

    def play_once(self) -> None:
        if self._enabled:
            self._once.play()

    def start_alarm(self) -> None:
        if self._enabled:
            self._alarm.play()

    def stop_alarm(self) -> None:
        self._alarm.stop()
