from __future__ import annotations

import time
from collections.abc import Callable

from poker_timer.core.models import (
    BlockEnded,
    BlockState,
    BreakEnded,
    Event,
    Settings,
    Snapshot,
    StopSummary,
    WarningReached,
)

__all__ = ["InvalidTransition", "StopSummary", "TimerEngine"]

_ACTIVE_BLOCK_STATES = (BlockState.RUNNING, BlockState.WARNING, BlockState.OVERTIME)


class InvalidTransition(Exception):
    """Raised when a command is not legal in the engine's current state."""


class TimerEngine:
    """Block/break state machine driven entirely by a monotonic clock.

    Time left is always derived from stored deadlines, never from decremented counters.
    The engine is lazy: state advances whenever ``tick()``, ``snapshot()`` or a command is
    called. Events produced by an implicit advance (inside ``snapshot()`` or a command) are
    queued and returned by the next ``tick()``, so none are lost.
    """

    def __init__(self, settings: Settings, clock: Callable[[], float] = time.monotonic) -> None:
        self._settings = settings
        self._clock = clock
        self._reset()

    def _reset(self) -> None:
        self._state = BlockState.IDLE
        self._block_no = 0
        self._block_start = 0.0
        self._deadline = 0.0
        self._block_secs = self._settings.block_secs
        self._warning_secs = self._settings.warning_secs
        self._session_done = 0.0
        self._since_break_done = 0.0
        self._break_deadline = 0.0
        self._paused_at = 0.0
        self._paused_from: BlockState | None = None
        self._needs_break = False
        self._last_overtime = 0.0
        self._pending: list[Event] = []

    @classmethod
    def restore(
        cls,
        settings: Settings,
        clock: Callable[[], float] = time.monotonic,
        *,
        state: BlockState,
        block_no: int,
        block_elapsed: float,
        session_played: float,
        played_since_break: float,
        break_elapsed: float = 0.0,
        paused_from: BlockState | None = None,
    ) -> TimerEngine:
        """Rebuild an engine for crash recovery from elapsed seconds.

        ``session_played`` and ``played_since_break`` are the totals as reported by a
        ``Snapshot``, i.e. they include ``block_elapsed``. ``block_elapsed`` is the played
        time of the current block, overtime included (ignored for BREAK). ``break_elapsed``
        is how long the current break has run (BREAK only). ``paused_from`` is required for
        PAUSED and must be RUNNING or WARNING.

        RUNNING, WARNING and OVERTIME are re-derived from ``block_elapsed`` and the block
        length in ``settings``, so any of the three may be passed. Restoring emits no events;
        a BREAK that already elapsed advances into the next block silently.
        """
        engine = cls(settings, clock)
        if state is BlockState.IDLE:
            return engine
        if state is BlockState.PAUSED:
            if paused_from not in (BlockState.RUNNING, BlockState.WARNING):
                raise ValueError("paused_from must be RUNNING or WARNING when state is PAUSED")
            if block_elapsed < 0:
                raise ValueError("block_elapsed must not be negative")
        now = clock()
        if state is BlockState.BREAK:
            engine._block_no = block_no
            engine._session_done = session_played
            engine._state = BlockState.BREAK
            engine._break_deadline = now - break_elapsed + settings.break_secs
        else:
            engine._block_no = block_no - 1
            engine._session_done = max(0.0, session_played - block_elapsed)
            engine._since_break_done = max(0.0, played_since_break - block_elapsed)
            engine._begin_block(now - block_elapsed)
        engine._sync()
        engine._pending.clear()
        if state is BlockState.PAUSED and engine._state in (BlockState.RUNNING, BlockState.WARNING):
            engine._paused_from = engine._state
            engine._paused_at = now
            engine._state = BlockState.PAUSED
        return engine

    @property
    def settings(self) -> Settings:
        return self._settings

    @property
    def state(self) -> BlockState:
        self._sync()
        return self._state

    @property
    def block_no(self) -> int:
        return self._block_no

    @property
    def block_started_at(self) -> float:
        """Monotonic timestamp at which the current block started (pause-adjusted)."""
        return self._block_start

    @property
    def block_deadline(self) -> float:
        """Monotonic timestamp at which the current block ends (pause-adjusted)."""
        return self._deadline

    @property
    def break_deadline(self) -> float:
        """Monotonic timestamp at which the current break ends (meaningful in BREAK)."""
        return self._break_deadline

    @property
    def block_elapsed(self) -> float:
        """Played seconds in the current block, overtime included; 0 outside a block."""
        return self._block_elapsed(self._clock())

    def update_settings(self, settings: Settings) -> None:
        """Replace settings; the running block keeps its length, the next block uses them."""
        self._settings = settings

    def start(self) -> None:
        self._require(BlockState.IDLE)
        self._begin_block(self._clock())

    def pause(self) -> None:
        self._sync()
        self._require(BlockState.RUNNING, BlockState.WARNING)
        self._paused_from = self._state
        self._paused_at = self._clock()
        self._state = BlockState.PAUSED

    def resume(self) -> None:
        self._sync()
        self._require(BlockState.PAUSED)
        assert self._paused_from is not None
        gap = self._clock() - self._paused_at
        self._block_start += gap
        self._deadline += gap
        self._state = self._paused_from
        self._paused_from = None
        self._sync()

    def continue_block(self) -> None:
        self._sync()
        self._require(BlockState.OVERTIME)
        now = self._clock()
        elapsed = self._block_elapsed(now)
        self._last_overtime = max(0.0, now - self._deadline)
        self._session_done += elapsed
        self._since_break_done += elapsed
        if self._needs_break:
            self._since_break_done = 0.0
            self._break_deadline = now + self._settings.break_secs
            self._state = BlockState.BREAK
        else:
            self._begin_block(now)

    def stop(self) -> StopSummary:
        self._sync()
        if self._state is BlockState.IDLE:
            raise InvalidTransition("stop is not allowed in state idle")
        now = self._clock()
        overtime = max(0.0, now - self._deadline) if self._state is BlockState.OVERTIME else 0.0
        if self._state is BlockState.BREAK:
            overtime = self._last_overtime
        summary = StopSummary(
            blocks_played=self._block_no,
            session_played=self._session_done + self._block_elapsed(now),
            last_block_overtime=overtime,
        )
        self._reset()
        return summary

    def tick(self) -> list[Event]:
        """Advance to the current clock and return events fired since the last call."""
        self._sync()
        events, self._pending = self._pending, []
        return events

    def snapshot(self) -> Snapshot:
        self._sync()
        now = self._clock()
        state = self._state
        remaining = 0.0
        overtime = 0.0
        if state in (BlockState.RUNNING, BlockState.WARNING):
            remaining = max(0.0, self._deadline - now)
        elif state is BlockState.PAUSED:
            remaining = max(0.0, self._deadline - self._paused_at)
        elif state is BlockState.OVERTIME:
            overtime = max(0.0, now - self._deadline)
        in_block = state in (*_ACTIVE_BLOCK_STATES, BlockState.PAUSED)
        elapsed = self._block_elapsed(now)
        if state is BlockState.OVERTIME:
            needs_break = self._needs_break
        else:
            needs_break = in_block and self._projected_needs_break()
        return Snapshot(
            state=state,
            remaining=remaining,
            overtime=overtime,
            block_no=self._block_no,
            session_played=self._session_done + elapsed,
            played_since_break=self._since_break_done + elapsed,
            break_remaining=(
                max(0.0, self._break_deadline - now) if state is BlockState.BREAK else 0.0
            ),
            needs_break=needs_break,
            paused_from=self._paused_from,
        )

    def adjust_for_gap(self, secs: float, count_as_played: bool, monotonic_advanced: bool) -> None:
        """Account for a sleep/hibernate gap of ``secs`` seconds.

        ``monotonic_advanced`` says whether the clock moved across the gap. Call this before
        the next ``tick()`` so stale state is not evaluated against the shifted clock.

        - not counted, clock advanced: deadlines shift forward (the gap behaves like a pause).
        - not counted, clock did not advance: nothing to do.
        - counted, clock advanced: nothing to do.
        - counted, clock did not advance: deadlines are pulled back so the gap elapses.

        A paused engine is never changed: paused time is excluded regardless.
        """
        if secs < 0:
            raise ValueError("secs must not be negative")
        if self._state in (BlockState.IDLE, BlockState.PAUSED):
            return
        if count_as_played == monotonic_advanced:
            return
        shift = -secs if count_as_played else secs
        self._block_start += shift
        self._deadline += shift
        self._break_deadline += shift
        self._sync()

    def _require(self, *allowed: BlockState) -> None:
        if self._state not in allowed:
            raise InvalidTransition(f"command not allowed in state {self._state.value}")

    def _begin_block(self, start: float) -> None:
        self._block_no += 1
        self._block_secs = self._settings.block_secs
        self._warning_secs = self._settings.warning_secs
        self._block_start = start
        self._deadline = start + self._block_secs
        self._state = BlockState.RUNNING

    def _projected_needs_break(self) -> bool:
        return self._since_break_done + self._block_secs >= self._settings.break_interval_secs

    def _block_elapsed(self, now: float) -> float:
        if self._state in _ACTIVE_BLOCK_STATES:
            return max(0.0, now - self._block_start)
        if self._state is BlockState.PAUSED:
            return max(0.0, self._paused_at - self._block_start)
        return 0.0

    def _sync(self) -> None:
        now = self._clock()
        while True:
            if self._state is BlockState.RUNNING:
                if self._warning_secs > 0 and now >= self._deadline - self._warning_secs:
                    self._state = BlockState.WARNING
                    self._pending.append(WarningReached(self._block_no))
                elif now >= self._deadline:
                    self._end_block()
                else:
                    return
            elif self._state is BlockState.WARNING and now >= self._deadline:
                self._end_block()
            elif self._state is BlockState.BREAK and now >= self._break_deadline:
                self._begin_block(self._break_deadline)
                self._pending.append(BreakEnded(self._block_no))
            else:
                return

    def _end_block(self) -> None:
        self._state = BlockState.OVERTIME
        self._needs_break = self._projected_needs_break()
        self._pending.append(BlockEnded(self._block_no, self._needs_break))
