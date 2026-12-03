from __future__ import annotations

from dataclasses import asdict, dataclass, fields
from enum import StrEnum
from typing import Any

MIN_BLOCK_SECS = 300
MAX_BLOCK_SECS = 7200


class BlockState(StrEnum):
    IDLE = "idle"
    RUNNING = "running"
    WARNING = "warning"
    OVERTIME = "overtime"
    BREAK = "break"
    PAUSED = "paused"


@dataclass(frozen=True)
class Settings:
    block_secs: int = 1800
    warning_secs: int = 120
    break_interval_secs: int = 3600
    break_secs: int = 300
    sound_enabled: bool = True
    sound_path: str | None = None

    def __post_init__(self) -> None:
        if not MIN_BLOCK_SECS <= self.block_secs <= MAX_BLOCK_SECS:
            raise ValueError(
                f"block_secs must be between {MIN_BLOCK_SECS} and {MAX_BLOCK_SECS}, "
                f"got {self.block_secs}"
            )
        if not 0 <= self.warning_secs < self.block_secs:
            raise ValueError("warning_secs must be >= 0 and < block_secs")
        if self.break_interval_secs <= 0:
            raise ValueError("break_interval_secs must be positive")
        if self.break_secs <= 0:
            raise ValueError("break_secs must be positive")

    def to_dict(self) -> dict[str, Any]:
        return asdict(self)

    @classmethod
    def from_dict(cls, data: dict[str, Any]) -> Settings:
        known = {f.name for f in fields(cls)}
        return cls(**{k: v for k, v in data.items() if k in known})


@dataclass(frozen=True)
class Snapshot:
    state: BlockState
    remaining: float
    overtime: float
    block_no: int
    session_played: float
    played_since_break: float
    break_remaining: float
    needs_break: bool
    paused_from: BlockState | None


@dataclass(frozen=True)
class WarningReached:
    block_no: int


@dataclass(frozen=True)
class BlockEnded:
    block_no: int
    needs_break: bool


@dataclass(frozen=True)
class BreakEnded:
    next_block_no: int


type Event = WarningReached | BlockEnded | BreakEnded


@dataclass(frozen=True)
class StopSummary:
    blocks_played: int
    session_played: float
    last_block_overtime: float
