from __future__ import annotations

import random

import pytest

from poker_timer.core.engine import InvalidTransition, TimerEngine
from poker_timer.core.models import (
    BlockEnded,
    BlockState,
    BreakEnded,
    Settings,
    WarningReached,
)

S = BlockState


class FakeClock:
    def __init__(self, start: float = 1000.0) -> None:
        self.now = start

    def __call__(self) -> float:
        return self.now

    def advance(self, secs: float) -> None:
        self.now += secs


@pytest.fixture
def clock() -> FakeClock:
    return FakeClock()


@pytest.fixture
def engine(clock: FakeClock) -> TimerEngine:
    return TimerEngine(Settings(), clock)


def to_overtime(engine: TimerEngine, clock: FakeClock, extra: float = 0.0) -> None:
    clock.advance(1800 + extra)
    engine.tick()


def to_break(engine: TimerEngine, clock: FakeClock) -> None:
    engine.start()
    to_overtime(engine, clock)
    engine.continue_block()
    to_overtime(engine, clock)
    engine.continue_block()


def reach(engine: TimerEngine, clock: FakeClock, state: BlockState) -> None:
    if state is S.IDLE:
        return
    if state is S.BREAK:
        to_break(engine, clock)
        return
    engine.start()
    if state is S.WARNING:
        clock.advance(1700)
    elif state is S.OVERTIME:
        to_overtime(engine, clock, 10)
    elif state is S.PAUSED:
        engine.pause()
    engine.tick()
    assert engine.snapshot().state is state


COMMANDS = {
    "start": lambda e: e.start(),
    "pause": lambda e: e.pause(),
    "resume": lambda e: e.resume(),
    "continue_block": lambda e: e.continue_block(),
    "stop": lambda e: e.stop(),
}

LEGAL = {
    S.IDLE: {"start"},
    S.RUNNING: {"pause", "stop"},
    S.WARNING: {"pause", "stop"},
    S.OVERTIME: {"continue_block", "stop"},
    S.BREAK: {"stop"},
    S.PAUSED: {"resume", "stop"},
}


@pytest.mark.parametrize("state", list(S))
@pytest.mark.parametrize("command", list(COMMANDS))
def test_transition_legality(clock: FakeClock, state: BlockState, command: str) -> None:
    engine = TimerEngine(Settings(), clock)
    reach(engine, clock, state)
    if command in LEGAL[state]:
        COMMANDS[command](engine)
    else:
        with pytest.raises(InvalidTransition):
            COMMANDS[command](engine)
        assert engine.snapshot().state is state


def test_start_enters_block_one(engine: TimerEngine) -> None:
    engine.start()
    snap = engine.snapshot()
    assert (snap.state, snap.block_no, snap.remaining) == (S.RUNNING, 1, 1800)


def test_idle_snapshot(engine: TimerEngine) -> None:
    snap = engine.snapshot()
    assert snap.state is S.IDLE
    assert snap.block_no == 0
    assert snap.session_played == 0
    assert not snap.needs_break


def test_warning_fires_exactly_at_t_minus_120(engine: TimerEngine, clock: FakeClock) -> None:
    engine.start()
    clock.advance(1679)
    assert engine.tick() == []
    assert engine.snapshot().state is S.RUNNING
    clock.advance(1)
    assert engine.tick() == [WarningReached(1)]
    assert engine.snapshot().state is S.WARNING


def test_overtime_counts_up(engine: TimerEngine, clock: FakeClock) -> None:
    engine.start()
    clock.advance(1800)
    assert engine.tick() == [WarningReached(1), BlockEnded(1, False)]
    clock.advance(30)
    snap = engine.snapshot()
    assert snap.state is S.OVERTIME
    assert snap.overtime == 30
    assert snap.remaining == 0
    assert snap.session_played == 1830
    assert snap.played_since_break == 1830


def test_no_silent_rollover(engine: TimerEngine, clock: FakeClock) -> None:
    engine.start()
    clock.advance(5000)
    engine.tick()
    assert engine.snapshot().state is S.OVERTIME
    assert engine.snapshot().block_no == 1


def test_needs_break_after_second_block_only(engine: TimerEngine, clock: FakeClock) -> None:
    engine.start()
    assert not engine.snapshot().needs_break
    clock.advance(1800)
    assert engine.tick()[-1] == BlockEnded(1, False)
    engine.continue_block()
    assert engine.snapshot().state is S.RUNNING
    assert engine.snapshot().block_no == 2
    assert engine.snapshot().needs_break
    clock.advance(1800)
    assert engine.tick()[-1] == BlockEnded(2, True)
    assert engine.snapshot().needs_break


def test_continue_with_needs_break_enters_break(engine: TimerEngine, clock: FakeClock) -> None:
    to_break(engine, clock)
    snap = engine.snapshot()
    assert snap.state is S.BREAK
    assert snap.break_remaining == 300
    assert snap.played_since_break == 0
    assert snap.session_played == 3600
    assert not snap.needs_break


def test_break_auto_advances_to_next_block(engine: TimerEngine, clock: FakeClock) -> None:
    to_break(engine, clock)
    clock.advance(299)
    assert engine.tick() == []
    assert engine.snapshot().state is S.BREAK
    clock.advance(1)
    assert engine.tick() == [BreakEnded(3)]
    snap = engine.snapshot()
    assert (snap.state, snap.block_no) == (S.RUNNING, 3)
    assert snap.remaining == 1800
    assert snap.played_since_break == 0
    assert snap.session_played == 3600
    assert not snap.needs_break


def test_overtime_counts_toward_played_since_break(engine: TimerEngine, clock: FakeClock) -> None:
    engine.start()
    to_overtime(engine, clock, 60)
    engine.continue_block()
    assert engine.snapshot().played_since_break == 1860
    clock.advance(1800)
    engine.tick()
    assert engine.snapshot().needs_break


def test_played_since_break_resets_after_each_break(engine: TimerEngine, clock: FakeClock) -> None:
    to_break(engine, clock)
    clock.advance(300)
    engine.tick()
    to_overtime(engine, clock)
    assert not engine.snapshot().needs_break
    engine.continue_block()
    to_overtime(engine, clock)
    assert engine.snapshot().needs_break
    engine.continue_block()
    snap = engine.snapshot()
    assert snap.state is S.BREAK
    assert snap.played_since_break == 0
    assert snap.session_played == 7200


@pytest.mark.parametrize(("advance", "expected"), [(100, S.RUNNING), (1700, S.WARNING)])
def test_pause_resume_returns_to_previous_state(
    engine: TimerEngine, clock: FakeClock, advance: float, expected: BlockState
) -> None:
    engine.start()
    clock.advance(advance)
    engine.tick()
    engine.pause()
    snap = engine.snapshot()
    assert (snap.state, snap.paused_from) == (S.PAUSED, expected)
    clock.advance(5000)
    assert engine.tick() == []
    assert engine.snapshot().remaining == 1800 - advance
    engine.resume()
    snap = engine.snapshot()
    assert (snap.state, snap.paused_from) == (expected, None)
    assert snap.remaining == 1800 - advance
    assert snap.session_played == advance


def test_pause_excludes_time_from_played_and_deadline(
    engine: TimerEngine, clock: FakeClock
) -> None:
    engine.start()
    clock.advance(600)
    engine.pause()
    clock.advance(900)
    engine.resume()
    clock.advance(1200)
    assert engine.tick() == [WarningReached(1), BlockEnded(1, False)]
    snap = engine.snapshot()
    assert snap.overtime == 0
    assert snap.session_played == 1800


def test_resume_reevaluates_via_tick(engine: TimerEngine, clock: FakeClock) -> None:
    engine.start()
    clock.advance(1679)
    engine.pause()
    clock.advance(100)
    engine.resume()
    assert engine.snapshot().state is S.RUNNING
    clock.advance(1)
    assert engine.tick() == [WarningReached(1)]


@pytest.mark.parametrize("state", [s for s in S if s is not S.IDLE])
def test_stop_from_every_non_idle_state(clock: FakeClock, state: BlockState) -> None:
    engine = TimerEngine(Settings(), clock)
    reach(engine, clock, state)
    summary = engine.stop()
    assert summary.blocks_played >= 1
    assert engine.snapshot().state is S.IDLE
    engine.start()
    assert engine.snapshot().block_no == 1
    assert engine.snapshot().session_played == 0


def test_stop_summary_in_overtime(engine: TimerEngine, clock: FakeClock) -> None:
    engine.start()
    to_overtime(engine, clock, 42)
    summary = engine.stop()
    assert (summary.blocks_played, summary.session_played) == (1, 1842)
    assert summary.last_block_overtime == 42


def test_stop_summary_during_break_keeps_last_overtime(
    engine: TimerEngine, clock: FakeClock
) -> None:
    engine.start()
    to_overtime(engine, clock)
    engine.continue_block()
    to_overtime(engine, clock, 15)
    engine.continue_block()
    summary = engine.stop()
    assert (summary.blocks_played, summary.session_played) == (2, 3615)
    assert summary.last_block_overtime == 15


def test_tick_is_idempotent(engine: TimerEngine, clock: FakeClock) -> None:
    engine.start()
    clock.advance(1800)
    assert len(engine.tick()) == 2
    assert engine.tick() == []
    assert engine.tick() == []


def test_events_from_implicit_sync_are_not_lost(engine: TimerEngine, clock: FakeClock) -> None:
    engine.start()
    clock.advance(1800)
    assert engine.snapshot().state is S.OVERTIME
    assert engine.tick() == [WarningReached(1), BlockEnded(1, False)]


def test_big_jump_fires_events_in_order(engine: TimerEngine, clock: FakeClock) -> None:
    engine.start()
    clock.advance(10_000)
    assert engine.tick() == [WarningReached(1), BlockEnded(1, False)]
    assert engine.snapshot().overtime == 8200


def test_jump_past_break_and_next_block_end(engine: TimerEngine, clock: FakeClock) -> None:
    to_break(engine, clock)
    clock.advance(300 + 2000)
    assert engine.tick() == [BreakEnded(3), WarningReached(3), BlockEnded(3, False)]
    snap = engine.snapshot()
    assert (snap.state, snap.block_no, snap.overtime) == (S.OVERTIME, 3, 200)


def test_update_settings_applies_to_next_block(engine: TimerEngine, clock: FakeClock) -> None:
    engine.start()
    engine.update_settings(Settings(block_secs=600, warning_secs=60))
    assert engine.snapshot().remaining == 1800
    to_overtime(engine, clock)
    engine.continue_block()
    assert engine.snapshot().remaining == 600


def test_zero_warning_skips_warning_event(clock: FakeClock) -> None:
    engine = TimerEngine(Settings(warning_secs=0), clock)
    engine.start()
    clock.advance(1800)
    assert engine.tick() == [BlockEnded(1, False)]


def test_four_hour_session_with_jittered_ticks(clock: FakeClock) -> None:
    rng = random.Random(1234)
    engine = TimerEngine(Settings(), clock)
    t0 = clock.now
    engine.start()
    breaks = 0
    pause_total = 0.0
    paused_once = False
    while clock.now - t0 < 4 * 3600:
        clock.advance(rng.uniform(0.2, 0.3))
        for event in engine.tick():
            if isinstance(event, BlockEnded):
                engine.continue_block()
            elif isinstance(event, BreakEnded):
                breaks += 1
        snap = engine.snapshot()
        if not paused_once and snap.state is S.RUNNING and clock.now - t0 > 3000:
            paused_once = True
            engine.pause()
            clock.advance(10)
            pause_total += 10
            engine.resume()
    while engine.snapshot().state in (S.BREAK, S.OVERTIME):
        clock.advance(0.25)
        for event in engine.tick():
            if isinstance(event, BlockEnded):
                engine.continue_block()
    snap = engine.snapshot()
    elapsed = clock.now - t0
    in_break = snap.state is S.BREAK
    expected_played = elapsed - 300 * breaks - pause_total
    assert not in_break
    assert abs(snap.session_played - expected_played) < 1
    assert breaks >= 3
    assert abs(snap.played_since_break - (snap.session_played - 3600 * breaks)) < 1.5


@pytest.mark.parametrize(
    ("counted", "advanced", "expected_remaining"),
    [
        (False, True, 1800),
        (False, False, 1800),
        (True, True, 1200),
        (True, False, 1200),
    ],
)
def test_adjust_for_gap(
    engine: TimerEngine,
    clock: FakeClock,
    counted: bool,
    advanced: bool,
    expected_remaining: float,
) -> None:
    engine.start()
    if advanced:
        clock.advance(600)
    engine.adjust_for_gap(600, count_as_played=counted, monotonic_advanced=advanced)
    snap = engine.snapshot()
    assert snap.remaining == expected_remaining
    assert snap.session_played == 1800 - expected_remaining


def test_adjust_for_gap_counted_without_clock_advance_can_end_block(
    engine: TimerEngine, clock: FakeClock
) -> None:
    engine.start()
    clock.advance(1500)
    engine.adjust_for_gap(600, count_as_played=True, monotonic_advanced=False)
    assert engine.snapshot().state is S.OVERTIME
    assert engine.snapshot().overtime == 300
    assert engine.tick() == [WarningReached(1), BlockEnded(1, False)]


def test_adjust_for_gap_shifts_break(engine: TimerEngine, clock: FakeClock) -> None:
    to_break(engine, clock)
    clock.advance(100)
    engine.adjust_for_gap(100, count_as_played=False, monotonic_advanced=True)
    assert engine.snapshot().break_remaining == 300


def test_adjust_for_gap_ignored_when_paused_or_idle(engine: TimerEngine, clock: FakeClock) -> None:
    engine.adjust_for_gap(100, count_as_played=False, monotonic_advanced=True)
    engine.start()
    engine.pause()
    engine.adjust_for_gap(100, count_as_played=True, monotonic_advanced=False)
    assert engine.snapshot().remaining == 1800
    with pytest.raises(ValueError):
        engine.adjust_for_gap(-1, count_as_played=True, monotonic_advanced=True)


def restored(clock: FakeClock, **kwargs: object) -> TimerEngine:
    return TimerEngine.restore(Settings(), clock, **kwargs)  # type: ignore[arg-type]


def test_restore_running(clock: FakeClock) -> None:
    engine = restored(
        clock,
        state=S.RUNNING,
        block_no=3,
        block_elapsed=600,
        session_played=4200,
        played_since_break=600,
    )
    snap = engine.snapshot()
    assert (snap.state, snap.block_no, snap.remaining) == (S.RUNNING, 3, 1200)
    assert snap.session_played == 4200
    assert snap.played_since_break == 600
    assert engine.tick() == []
    clock.advance(1200)
    assert engine.tick() == [WarningReached(3), BlockEnded(3, False)]


def test_restore_overtime_needing_break(clock: FakeClock) -> None:
    engine = restored(
        clock,
        state=S.OVERTIME,
        block_no=2,
        block_elapsed=1900,
        session_played=3700,
        played_since_break=3700,
    )
    snap = engine.snapshot()
    assert (snap.state, snap.overtime, snap.needs_break) == (S.OVERTIME, 100, True)
    assert engine.tick() == []
    engine.continue_block()
    assert engine.snapshot().state is S.BREAK


def test_restore_break(clock: FakeClock) -> None:
    engine = restored(
        clock,
        state=S.BREAK,
        block_no=2,
        block_elapsed=0,
        session_played=3600,
        played_since_break=0,
        break_elapsed=120,
    )
    snap = engine.snapshot()
    assert (snap.state, snap.break_remaining, snap.session_played) == (S.BREAK, 180, 3600)
    clock.advance(180)
    assert engine.tick() == [BreakEnded(3)]


def test_restore_paused(clock: FakeClock) -> None:
    engine = restored(
        clock,
        state=S.PAUSED,
        block_no=1,
        block_elapsed=1700,
        session_played=1700,
        played_since_break=1700,
        paused_from=S.WARNING,
    )
    snap = engine.snapshot()
    assert (snap.state, snap.paused_from, snap.remaining) == (S.PAUSED, S.WARNING, 100)
    clock.advance(500)
    engine.resume()
    assert engine.snapshot().state is S.WARNING
    assert engine.snapshot().remaining == 100


def test_restore_paused_requires_paused_from(clock: FakeClock) -> None:
    with pytest.raises(ValueError):
        restored(
            clock,
            state=S.PAUSED,
            block_no=1,
            block_elapsed=10,
            session_played=10,
            played_since_break=10,
        )


def test_restore_idle(clock: FakeClock) -> None:
    engine = restored(
        clock,
        state=S.IDLE,
        block_no=0,
        block_elapsed=0,
        session_played=0,
        played_since_break=0,
    )
    assert engine.snapshot().state is S.IDLE


def test_settings_validation() -> None:
    for bad in (
        {"block_secs": 299},
        {"block_secs": 7201},
        {"warning_secs": 1800},
        {"warning_secs": -1},
    ):
        with pytest.raises(ValueError):
            Settings(**bad)


def test_settings_dict_round_trip_ignores_unknown_and_defaults_missing() -> None:
    s = Settings(block_secs=900, sound_path="a.wav")
    assert Settings.from_dict(s.to_dict()) == s
    assert Settings.from_dict({"block_secs": 600, "bogus": 1}) == Settings(block_secs=600)
    assert Settings.from_dict({}) == Settings()
