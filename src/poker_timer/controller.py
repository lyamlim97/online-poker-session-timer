from __future__ import annotations

import time
from collections.abc import Callable
from dataclasses import dataclass
from typing import Any, Protocol

from PySide6.QtCore import QObject, QTimer, Signal

from poker_timer.core.engine import InvalidTransition, TimerEngine
from poker_timer.core.models import (
    BlockEnded,
    BlockState,
    BreakEnded,
    Event,
    Settings,
    Snapshot,
    WarningReached,
)
from poker_timer.data.repository import Repository

TICK_MS = 250
GAP_THRESHOLD_SECS = 30.0
CHECKPOINT_EVERY_SECS = 5.0
CHECKPOINT_KEY = "checkpoint"
OVERLAY_POS_KEY = "overlay_pos"

_BLOCK_STATES = (BlockState.RUNNING, BlockState.WARNING, BlockState.OVERTIME)


class Notifier(Protocol):
    def apply_settings(self, settings: Settings) -> None: ...
    def toast(self, title: str, message: str) -> None: ...
    def play_once(self) -> None: ...
    def start_alarm(self) -> None: ...
    def stop_alarm(self) -> None: ...


@dataclass(frozen=True)
class RecoveryInfo:
    state: BlockState
    block_no: int
    session_played: float
    downtime: float


def format_duration(secs: float) -> str:
    total = int(secs)
    hours, rest = divmod(total, 3600)
    minutes, seconds = divmod(rest, 60)
    return f"{hours}:{minutes:02d}:{seconds:02d}" if hours else f"{minutes}:{seconds:02d}"


class SessionController(QObject):
    """Single entry point for the UI: drives the engine, persists every change, notifies.

    Every command changes the engine, writes to the repository, then emits
    ``snapshot_changed``, so the database is always ahead of what the UI shows.
    """

    snapshot_changed = Signal(object)
    block_ended = Signal(bool)
    gap_detected = Signal(float)

    def __init__(
        self,
        repo: Repository,
        notifier: Notifier,
        clock: Callable[[], float] = time.monotonic,
        wall: Callable[[], float] = time.time,
        parent: QObject | None = None,
    ) -> None:
        super().__init__(parent)
        self._repo = repo
        self._notifier = notifier
        self._clock = clock
        self._wall = wall
        try:
            self._settings = repo.load_settings()
        except (TypeError, ValueError):
            self._settings = Settings()
        notifier.apply_settings(self._settings)
        self._engine = TimerEngine(self._settings, clock)
        self._session_id: int | None = None
        self._block_id: int | None = None
        self._pause_id: int | None = None
        self._last_state = BlockState.IDLE
        self._gap: tuple[float, bool] | None = None
        self._last_mono = clock()
        self._last_wall = wall()
        self._last_checkpoint = self._last_mono
        self._timer = QTimer(self)
        self._timer.setInterval(TICK_MS)
        self._timer.timeout.connect(self.poll)

    @property
    def settings(self) -> Settings:
        return self._settings

    def snapshot(self) -> Snapshot:
        return self._engine.snapshot()

    def start_ticking(self) -> None:
        self._reset_gap_baseline()
        self._timer.start()
        self.refresh()

    def shutdown(self) -> None:
        self._timer.stop()
        self._notifier.stop_alarm()
        if self._session_id is not None:
            self._save_checkpoint()

    def poll(self) -> None:
        if self._gap is not None or self._detect_gap():
            return
        self.refresh()
        if (
            self._session_id is not None
            and self._clock() - self._last_checkpoint >= CHECKPOINT_EVERY_SECS
        ):
            self._save_checkpoint()

    def refresh(self) -> None:
        for event in self._engine.tick():
            self._handle_event(event)
        snap = self._engine.snapshot()
        self._last_state = snap.state
        self.snapshot_changed.emit(snap)

    # Commands

    def start(self) -> None:
        if not self._try(self._engine.start):
            return
        self._session_id = self._repo.open_session()
        self._block_id = self._repo.start_block(
            self._session_id, self._engine.block_no, self._settings.block_secs
        )
        self._committed()

    def pause(self) -> None:
        if not self._try(self._engine.pause):
            return
        assert self._session_id is not None
        self._pause_id = self._repo.start_pause(self._session_id, self._block_id, "pause")
        self._committed()

    def resume(self) -> None:
        if not self._try(self._engine.resume):
            return
        if self._pause_id is not None:
            self._repo.end_pause(self._pause_id)
            self._pause_id = None
        self._committed()

    def toggle_pause(self) -> None:
        if self._engine.state is BlockState.PAUSED:
            self.resume()
        else:
            self.pause()

    def continue_block(self) -> None:
        overtime = self._engine.snapshot().overtime
        if not self._try(self._engine.continue_block):
            return
        assert self._session_id is not None
        self._notifier.stop_alarm()
        if self._block_id is not None:
            self._repo.end_block(self._block_id, "continue", overtime)
            self._block_id = None
        if self._engine.state is BlockState.BREAK:
            self._pause_id = self._repo.start_pause(self._session_id, None, "break")
            minutes = self._settings.break_secs // 60
            self._notifier.toast("Break time", f"Take {minutes} minutes away from the tables.")
        else:
            self._open_block()
        self._committed()

    def stop(self) -> None:
        if self._gap is not None:
            return
        snap = self._engine.snapshot()
        if not self._try(self._engine.stop):
            return
        self._notifier.stop_alarm()
        if self._pause_id is not None:
            self._repo.end_pause(self._pause_id)
        if self._block_id is not None:
            self._repo.end_block(self._block_id, "stop", snap.overtime)
        if self._session_id is not None:
            self._repo.close_session(self._session_id)
        self._repo.set_value(CHECKPOINT_KEY, None)
        self._session_id = self._block_id = self._pause_id = None
        self._notifier.toast(
            "Session ended",
            f"{snap.block_no} block(s), {format_duration(snap.session_played)} played.",
        )
        self.refresh()

    def update_settings(self, settings: Settings) -> None:
        self._settings = settings
        self._repo.save_settings(settings)
        self._engine.update_settings(settings)
        self._notifier.apply_settings(settings)
        self.refresh()

    # Overlay position

    def overlay_pos(self) -> tuple[int, int] | None:
        value = self._repo.get_value(OVERLAY_POS_KEY)
        return (int(value[0]), int(value[1])) if value else None

    def save_overlay_pos(self, x: int, y: int) -> None:
        self._repo.set_value(OVERLAY_POS_KEY, [x, y])

    # Sleep / hibernate gaps

    def resolve_gap(self, count_as_played: bool) -> None:
        if self._gap is None:
            return
        secs, advanced = self._gap
        self._gap = None
        self._engine.adjust_for_gap(secs, count_as_played, advanced)
        self._reset_gap_baseline()
        self.refresh()
        self._save_checkpoint()

    def _detect_gap(self) -> bool:
        mono, wall = self._clock(), self._wall()
        d_mono, d_wall = mono - self._last_mono, wall - self._last_wall
        self._last_mono, self._last_wall = mono, wall
        if d_wall < GAP_THRESHOLD_SECS or self._last_state in (BlockState.IDLE, BlockState.PAUSED):
            return False
        advanced = d_mono >= GAP_THRESHOLD_SECS
        secs = d_mono if advanced else d_wall - d_mono
        if secs < GAP_THRESHOLD_SECS:
            return False
        self._gap = (secs, advanced)
        self.gap_detected.emit(secs)
        return True

    def _reset_gap_baseline(self) -> None:
        self._last_mono, self._last_wall = self._clock(), self._wall()

    # Crash recovery

    def pending_recovery(self) -> RecoveryInfo | None:
        if self._repo.get_open_session() is None:
            return None
        checkpoint = self._repo.get_value(CHECKPOINT_KEY)
        if not checkpoint:
            self._close_open_session()
            return None
        return RecoveryInfo(
            state=BlockState(checkpoint["state"]),
            block_no=checkpoint["block_no"],
            session_played=checkpoint["session_played"],
            downtime=max(0.0, self._wall() - checkpoint["saved_at"]),
        )

    def recover(self, resume: bool, count_downtime: bool = False) -> None:
        open_session = self._repo.get_open_session()
        checkpoint = self._repo.get_value(CHECKPOINT_KEY)
        if open_session is None:
            return
        if not resume or not checkpoint:
            self._close_open_session()
            self.refresh()
            return
        state = BlockState(checkpoint["state"])
        block_elapsed = checkpoint["block_elapsed"]
        session_played = checkpoint["session_played"]
        since_break = checkpoint["played_since_break"]
        break_elapsed = checkpoint["break_elapsed"]
        if count_downtime:
            downtime = max(0.0, self._wall() - checkpoint["saved_at"])
            if state in _BLOCK_STATES:
                block_elapsed += downtime
                session_played += downtime
                since_break += downtime
            elif state is BlockState.BREAK:
                break_elapsed += downtime
        paused_from = checkpoint["paused_from"]
        self._engine = TimerEngine.restore(
            self._settings,
            self._clock,
            state=state,
            block_no=checkpoint["block_no"],
            block_elapsed=block_elapsed,
            session_played=session_played,
            played_since_break=since_break,
            break_elapsed=break_elapsed,
            paused_from=BlockState(paused_from) if paused_from else None,
        )
        self._session_id = open_session.session.id
        self._block_id = next((b.id for b in reversed(open_session.blocks) if not b.ended_at), None)
        self._pause_id = next((p.id for p in reversed(open_session.pauses) if not p.ended_at), None)
        if state is BlockState.BREAK and self._engine.state is not BlockState.BREAK:
            if self._pause_id is not None:
                self._repo.end_pause(self._pause_id)
                self._pause_id = None
            self._open_block()
        if self._engine.state is BlockState.OVERTIME:
            self._notifier.start_alarm()
            self.block_ended.emit(self._engine.snapshot().needs_break)
        self._committed()

    def _close_open_session(self) -> None:
        open_session = self._repo.get_open_session()
        if open_session is None:
            return
        for pause in open_session.pauses:
            if not pause.ended_at:
                self._repo.end_pause(pause.id)
        for block in open_session.blocks:
            if not block.ended_at:
                self._repo.end_block(block.id, "stop", block.overtime_secs or 0.0)
        self._repo.close_session(open_session.session.id)
        self._repo.set_value(CHECKPOINT_KEY, None)

    # Internals

    def _try(self, command: Callable[[], Any]) -> bool:
        if self._gap is not None:
            return False
        try:
            command()
        except InvalidTransition:
            return False
        return True

    def _committed(self) -> None:
        self._save_checkpoint()
        self.refresh()

    def _open_block(self) -> None:
        assert self._session_id is not None
        self._block_id = self._repo.start_block(
            self._session_id, self._engine.block_no, self._settings.block_secs
        )

    def _handle_event(self, event: Event) -> None:
        match event:
            case WarningReached():
                self._notifier.play_once()
                self._notifier.toast(
                    "Block ending soon",
                    f"{format_duration(self._settings.warning_secs)} left: finish your orbit.",
                )
            case BlockEnded(block_no=block_no, needs_break=needs_break):
                self._notifier.start_alarm()
                hint = " A break is due." if needs_break else ""
                self._notifier.toast(f"Block {block_no} finished", f"Continue or Stop?{hint}")
                self._save_checkpoint()
                self.block_ended.emit(needs_break)
            case BreakEnded(next_block_no=next_block_no):
                if self._pause_id is not None:
                    self._repo.end_pause(self._pause_id)
                    self._pause_id = None
                if self._session_id is not None:
                    self._open_block()
                self._notifier.play_once()
                self._notifier.toast("Break over", f"Block {next_block_no} has started.")
                self._save_checkpoint()

    def _save_checkpoint(self) -> None:
        self._last_checkpoint = self._clock()
        if self._session_id is None:
            return
        snap = self._engine.snapshot()
        break_elapsed = (
            self._settings.break_secs - snap.break_remaining
            if snap.state is BlockState.BREAK
            else 0.0
        )
        self._repo.set_value(
            CHECKPOINT_KEY,
            {
                "saved_at": self._wall(),
                "state": snap.state.value,
                "block_no": snap.block_no,
                "block_elapsed": self._engine.block_elapsed,
                "session_played": snap.session_played,
                "played_since_break": snap.played_since_break,
                "break_elapsed": break_elapsed,
                "paused_from": snap.paused_from.value if snap.paused_from else None,
            },
        )
