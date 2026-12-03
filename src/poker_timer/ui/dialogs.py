from __future__ import annotations

from enum import Enum, auto

from PySide6.QtCore import Qt
from PySide6.QtWidgets import (
    QCheckBox,
    QDialog,
    QDialogButtonBox,
    QFileDialog,
    QFormLayout,
    QHBoxLayout,
    QLineEdit,
    QMessageBox,
    QPushButton,
    QSpinBox,
    QWidget,
)

from poker_timer.controller import RecoveryInfo, format_duration
from poker_timer.core.models import MAX_BLOCK_SECS, MIN_BLOCK_SECS, Settings

ON_TOP = Qt.WindowType.WindowStaysOnTopHint


def _message_box(title: str, text: str) -> QMessageBox:
    box = QMessageBox()
    box.setWindowTitle(title)
    box.setText(text)
    box.setWindowFlags(box.windowFlags() | ON_TOP)
    return box


def confirm_stop(quitting: bool = False) -> bool:
    text = "End the session and quit?" if quitting else "End this session?"
    box = _message_box("Stop session", text)
    box.setStandardButtons(QMessageBox.StandardButton.Yes | QMessageBox.StandardButton.No)
    box.setDefaultButton(QMessageBox.StandardButton.No)
    return box.exec() == QMessageBox.StandardButton.Yes


def ask_gap_counts_as_played(secs: float) -> bool:
    box = _message_box(
        "Time gap detected",
        f"The timer missed {format_duration(secs)} (sleep or hibernate?).\n"
        "Were you playing during that time?",
    )
    played = box.addButton("Count as played", QMessageBox.ButtonRole.YesRole)
    box.addButton("Count as paused", QMessageBox.ButtonRole.NoRole)
    box.exec()
    return box.clickedButton() is played


class RecoveryChoice(Enum):
    RESUME_COUNT_DOWNTIME = auto()
    RESUME_EXCLUDE_DOWNTIME = auto()
    CLOSE = auto()


def ask_recovery(info: RecoveryInfo) -> RecoveryChoice:
    box = _message_box(
        "Unfinished session",
        f"A session was left open (block {info.block_no}, {info.state}, "
        f"{format_duration(info.session_played)} played).\n"
        f"The app was closed for {format_duration(info.downtime)}.",
    )
    count = box.addButton("Resume, count that time", QMessageBox.ButtonRole.AcceptRole)
    exclude = box.addButton("Resume, skip that time", QMessageBox.ButtonRole.AcceptRole)
    box.addButton("Close session", QMessageBox.ButtonRole.RejectRole)
    box.exec()
    if box.clickedButton() is count:
        return RecoveryChoice.RESUME_COUNT_DOWNTIME
    if box.clickedButton() is exclude:
        return RecoveryChoice.RESUME_EXCLUDE_DOWNTIME
    return RecoveryChoice.CLOSE


def _minutes_box(low: int, high: int, value_secs: int) -> QSpinBox:
    box = QSpinBox()
    box.setRange(low, high)
    box.setSuffix(" min")
    box.setValue(value_secs // 60)
    return box


class SettingsDialog(QDialog):
    def __init__(self, settings: Settings, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self.setWindowTitle("Settings")
        self.setWindowFlags(self.windowFlags() | ON_TOP)
        self._result = settings

        self._block = _minutes_box(MIN_BLOCK_SECS // 60, MAX_BLOCK_SECS // 60, settings.block_secs)
        self._warning = _minutes_box(0, 30, settings.warning_secs)
        self._break_interval = _minutes_box(10, 240, settings.break_interval_secs)
        self._break_len = _minutes_box(1, 60, settings.break_secs)
        self._sound = QCheckBox("Play sounds")
        self._sound.setChecked(settings.sound_enabled)
        self._sound_path = QLineEdit(settings.sound_path or "")
        self._sound_path.setPlaceholderText("Built-in alarm")
        browse = QPushButton("Browse…")
        browse.clicked.connect(self._browse)
        sound_row = QHBoxLayout()
        sound_row.addWidget(self._sound_path, 1)
        sound_row.addWidget(browse)

        buttons = QDialogButtonBox(
            QDialogButtonBox.StandardButton.Ok | QDialogButtonBox.StandardButton.Cancel
        )
        buttons.accepted.connect(self.accept)
        buttons.rejected.connect(self.reject)

        form = QFormLayout(self)
        form.addRow("Block length", self._block)
        form.addRow("Warning before end", self._warning)
        form.addRow("Break after every", self._break_interval)
        form.addRow("Break length", self._break_len)
        form.addRow(self._sound)
        form.addRow("Sound file (.wav)", sound_row)
        form.addRow(buttons)

    def settings(self) -> Settings:
        return self._result

    def accept(self) -> None:
        try:
            self._result = Settings(
                block_secs=self._block.value() * 60,
                warning_secs=self._warning.value() * 60,
                break_interval_secs=self._break_interval.value() * 60,
                break_secs=self._break_len.value() * 60,
                sound_enabled=self._sound.isChecked(),
                sound_path=self._sound_path.text().strip() or None,
            )
        except ValueError as exc:
            QMessageBox.warning(self, "Invalid settings", str(exc))
            return
        super().accept()

    def _browse(self) -> None:
        path, _ = QFileDialog.getOpenFileName(self, "Alarm sound", "", "WAV files (*.wav)")
        if path:
            self._sound_path.setText(path)
