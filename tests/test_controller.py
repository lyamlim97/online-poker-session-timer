from __future__ import annotations

from pathlib import Path

import pytest
from fakes import FakeClock, FakeNotifier

from poker_timer.controller import CHECKPOINT_KEY, SessionController, format_duration
from poker_timer.core.models import BlockState, Settings, Snapshot
from poker_timer.data.repository import Repository

S = BlockState


class Rig:
    def __init__(self, db: Path) -> None:
        self.mono = FakeClock(1000.0)
        self.wall = FakeClock(1_800_000_000.0)
        self.repo = Repository(db)
        self.notifier = FakeNotifier()
        self.controller = SessionController(self.repo, self.notifier, self.mono, self.wall)
        self.snaps: list[Snapshot] = []
        self.controller.snapshot_changed.connect(self.snaps.append)

    def advance(self, secs: float, step: float = 10.0) -> None:
        """Advance both clocks in small steps, polling like the real QTimer."""
        remaining = secs
        while remaining > 0:
            delta = min(step, remaining)
            self.mono.advance(delta)
            self.wall.advance(delta)
            self.controller.poll()
            remaining -= delta

    def gap(self, secs: float) -> None:
        """Move both clocks in one poll, as after a sleep the monotonic clock counted."""
        self.mono.advance(secs)
        self.wall.advance(secs)
        self.controller.poll()

    @property
    def state(self) -> BlockState:
        return self.controller.snapshot().state


@pytest.fixture
def rig(qapp: object, tmp_path: Path) -> Rig:
    return Rig(tmp_path / "t.db")


def test_format_duration() -> None:
    assert format_duration(0) == "0:00"
    assert format_duration(125.9) == "2:05"
    assert format_duration(3725) == "1:02:05"


def test_start_persists_before_emitting(rig: Rig) -> None:
    seen: list[bool] = []
    rig.controller.snapshot_changed.connect(
        lambda _s: seen.append(rig.repo.get_open_session() is not None)
    )
    rig.controller.start()
    assert seen and all(seen)
    open_session = rig.repo.get_open_session()
    assert open_session is not None
    assert [b.block_no for b in open_session.blocks] == [1]
    assert rig.repo.get_value(CHECKPOINT_KEY)["state"] == "running"


def test_warning_and_block_end_notify(rig: Rig) -> None:
    ended: list[bool] = []
    rig.controller.block_ended.connect(ended.append)
    rig.controller.start()
    rig.advance(1800 - 120)
    assert rig.state is S.WARNING
    assert "chime" in rig.notifier.calls
    rig.advance(120)
    assert rig.state is S.OVERTIME
    assert rig.notifier.alarm_on
    assert ended == [False]


def test_continue_then_break_then_next_block(rig: Rig) -> None:
    c = rig.controller
    c.start()
    rig.advance(1800)
    c.continue_block()
    assert not rig.notifier.alarm_on
    assert rig.state is S.RUNNING
    rig.advance(1800)
    assert c.snapshot().needs_break
    c.continue_block()
    assert rig.state is S.BREAK
    open_session = rig.repo.get_open_session()
    assert open_session is not None
    assert [p.kind for p in open_session.pauses] == ["break"]
    rig.advance(300)
    assert rig.state is S.RUNNING
    assert c.snapshot().block_no == 3
    open_session = rig.repo.get_open_session()
    assert open_session is not None
    assert open_session.pauses[0].ended_at is not None
    assert [b.block_no for b in open_session.blocks] == [1, 2, 3]
    assert [b.decision for b in open_session.blocks] == ["continue", "continue", None]


def test_pause_resume_and_stop(rig: Rig) -> None:
    c = rig.controller
    c.start()
    rig.advance(10)
    c.toggle_pause()
    assert rig.state is S.PAUSED
    rig.advance(60)
    c.toggle_pause()
    assert rig.state is S.RUNNING
    assert c.snapshot().remaining == pytest.approx(1790, abs=0.01)
    c.stop()
    assert rig.state is S.IDLE
    assert rig.repo.get_open_session() is None
    assert rig.repo.get_value(CHECKPOINT_KEY) is None
    assert "toast:Session ended" in rig.notifier.calls


def test_stop_from_break_closes_pause(rig: Rig) -> None:
    c = rig.controller
    c.start()
    for _ in range(2):
        rig.advance(1800)
        c.continue_block()
    assert rig.state is S.BREAK
    c.stop()
    assert rig.repo.get_open_session() is None


def test_illegal_command_is_ignored(rig: Rig) -> None:
    rig.controller.continue_block()
    rig.controller.pause()
    assert rig.state is S.IDLE
    assert rig.repo.get_open_session() is None


def test_gap_counted_as_paused_when_monotonic_advanced(rig: Rig) -> None:
    gaps: list[float] = []
    rig.controller.gap_detected.connect(gaps.append)
    rig.controller.start()
    rig.advance(1)
    rig.gap(600)
    assert gaps == [pytest.approx(600)]
    rig.advance(1)
    rig.controller.resolve_gap(count_as_played=False)
    assert rig.controller.snapshot().remaining == pytest.approx(1798, abs=0.01)


def test_gap_counted_as_played_when_monotonic_stood_still(rig: Rig) -> None:
    gaps: list[float] = []
    rig.controller.gap_detected.connect(gaps.append)
    rig.controller.start()
    rig.advance(1)
    rig.wall.advance(600)
    rig.controller.poll()
    assert gaps == [pytest.approx(600)]
    rig.controller.resolve_gap(count_as_played=True)
    assert rig.controller.snapshot().remaining == pytest.approx(1199, abs=0.01)


def test_no_gap_dialog_while_idle(rig: Rig) -> None:
    gaps: list[float] = []
    rig.controller.gap_detected.connect(gaps.append)
    rig.controller.poll()
    rig.gap(600)
    assert gaps == []


def _crash_and_reopen(rig: Rig, db: Path, downtime: float) -> Rig:
    rig.controller.shutdown()
    rig.repo.close()
    new = Rig(db)
    new.wall.now = rig.wall.now + downtime
    return new


def test_recovery_resume_counting_downtime(rig: Rig, tmp_path: Path) -> None:
    rig.controller.start()
    rig.advance(100)
    new = _crash_and_reopen(rig, tmp_path / "t.db", downtime=200)
    info = new.controller.pending_recovery()
    assert info is not None
    assert info.state is S.RUNNING
    assert info.downtime == pytest.approx(200)
    new.controller.recover(resume=True, count_downtime=True)
    assert new.state is S.RUNNING
    assert new.controller.snapshot().remaining == pytest.approx(1500, abs=0.1)
    new.controller.stop()
    assert new.repo.get_open_session() is None


def test_recovery_resume_excluding_downtime_in_pause(rig: Rig, tmp_path: Path) -> None:
    rig.controller.start()
    rig.advance(100)
    rig.controller.pause()
    new = _crash_and_reopen(rig, tmp_path / "t.db", downtime=5000)
    new.controller.recover(resume=True, count_downtime=False)
    snap = new.controller.snapshot()
    assert snap.state is S.PAUSED
    assert snap.remaining == pytest.approx(1700, abs=0.1)
    new.controller.resume()
    assert new.state is S.RUNNING


def test_recovery_into_overtime_restarts_alarm(rig: Rig, tmp_path: Path) -> None:
    rig.controller.start()
    rig.advance(1790)
    new = _crash_and_reopen(rig, tmp_path / "t.db", downtime=60)
    new.controller.recover(resume=True, count_downtime=True)
    assert new.state is S.OVERTIME
    assert new.notifier.alarm_on


def test_recovery_close(rig: Rig, tmp_path: Path) -> None:
    rig.controller.start()
    rig.advance(5)
    new = _crash_and_reopen(rig, tmp_path / "t.db", downtime=10)
    new.controller.recover(resume=False)
    assert new.repo.get_open_session() is None
    assert new.controller.pending_recovery() is None
    assert new.state is S.IDLE


def test_update_settings_persists(rig: Rig) -> None:
    rig.controller.update_settings(Settings(block_secs=600, warning_secs=60))
    assert rig.repo.load_settings().block_secs == 600
    rig.controller.start()
    assert rig.controller.snapshot().remaining == pytest.approx(600)


def test_overlay_position_round_trip(rig: Rig) -> None:
    assert rig.controller.overlay_pos() is None
    rig.controller.save_overlay_pos(10, 20)
    assert rig.controller.overlay_pos() == (10, 20)
