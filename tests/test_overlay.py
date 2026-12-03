from __future__ import annotations

from pathlib import Path

from fakes import FakeClock, FakeNotifier
from pytestqt.qtbot import QtBot

from poker_timer.controller import SessionController
from poker_timer.core.models import BlockState
from poker_timer.data.repository import Repository
from poker_timer.ui.overlay import Overlay


def test_overlay_follows_controller_state(qtbot: QtBot, tmp_path: Path) -> None:
    clock = FakeClock(1000.0)
    controller = SessionController(Repository(tmp_path / "o.db"), FakeNotifier(), clock, clock)
    overlay = Overlay(controller)
    qtbot.addWidget(overlay)

    assert overlay.state is BlockState.IDLE
    assert overlay.primary_text == "Start"

    overlay._primary.click()
    assert overlay.state is BlockState.RUNNING
    assert overlay.primary_text == "Pause"
    assert overlay._root.property("state") == "running"

    clock.advance(1800)
    controller.refresh()
    assert overlay.state is BlockState.OVERTIME
    assert overlay.primary_text == "Continue"
    assert overlay._time.text().startswith("+")
