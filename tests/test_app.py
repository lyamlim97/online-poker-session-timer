from __future__ import annotations

from pathlib import Path

from PySide6.QtWidgets import QApplication

from poker_timer.data.repository import Repository
from poker_timer.ui.app import App


def test_app_wires_up(qapp: QApplication, tmp_path: Path) -> None:
    repo = Repository(tmp_path / "a.db")
    app = App(qapp, repo)
    app.controller.start()
    assert app.overlay.primary_text == "Pause"
    app.controller.stop()
    assert app.overlay.primary_text == "Start"
    app.shutdown()
    repo.close()
