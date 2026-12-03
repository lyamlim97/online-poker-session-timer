from __future__ import annotations

import json
import os
import sqlite3
from collections.abc import Callable
from dataclasses import dataclass, field
from datetime import UTC, datetime
from importlib import resources
from pathlib import Path
from typing import Any

from poker_timer.core.models import Settings

SETTINGS_KEY = "settings"


@dataclass(frozen=True)
class SessionRow:
    id: int
    started_at: str
    ended_at: str | None
    status: str


@dataclass(frozen=True)
class BlockRow:
    id: int
    session_id: int
    block_no: int
    started_at: str
    ended_at: str | None
    planned_secs: int
    overtime_secs: float | None
    decision: str | None


@dataclass(frozen=True)
class PauseRow:
    id: int
    session_id: int
    block_id: int | None
    kind: str
    started_at: str
    ended_at: str | None


@dataclass(frozen=True)
class OpenSession:
    session: SessionRow
    blocks: list[BlockRow] = field(default_factory=list)
    pauses: list[PauseRow] = field(default_factory=list)


def default_db_path() -> Path:
    base = os.environ.get("APPDATA")
    root = Path(base) if base else Path.home() / "AppData" / "Roaming"
    directory = root / "PokerTimer"
    directory.mkdir(parents=True, exist_ok=True)
    return directory / "poker_timer.db"


def _utc_now() -> datetime:
    return datetime.now(UTC)


class Repository:
    def __init__(self, path: Path, now: Callable[[], datetime] = _utc_now) -> None:
        self._now = now
        self._conn = sqlite3.connect(path)
        self._conn.row_factory = sqlite3.Row
        self._conn.execute("PRAGMA journal_mode=WAL")
        self._conn.execute("PRAGMA foreign_keys=ON")
        schema = resources.files("poker_timer.data").joinpath("schema.sql").read_text("utf-8")
        self._conn.executescript(schema)

    def _stamp(self) -> str:
        return self._now().astimezone(UTC).isoformat()

    def open_session(self) -> int:
        with self._conn:
            cur = self._conn.execute(
                "INSERT INTO sessions (started_at, status) VALUES (?, 'open')", (self._stamp(),)
            )
        return _row_id(cur)

    def close_session(self, session_id: int) -> None:
        with self._conn:
            self._conn.execute(
                "UPDATE sessions SET ended_at = ?, status = 'closed' WHERE id = ?",
                (self._stamp(), session_id),
            )

    def start_block(self, session_id: int, block_no: int, planned_secs: int) -> int:
        with self._conn:
            cur = self._conn.execute(
                "INSERT INTO blocks (session_id, block_no, started_at, planned_secs)"
                " VALUES (?, ?, ?, ?)",
                (session_id, block_no, self._stamp(), planned_secs),
            )
        return _row_id(cur)

    def end_block(self, block_id: int, decision: str | None, overtime_secs: float) -> None:
        with self._conn:
            self._conn.execute(
                "UPDATE blocks SET ended_at = ?, decision = ?, overtime_secs = ? WHERE id = ?",
                (self._stamp(), decision, overtime_secs, block_id),
            )

    def start_pause(self, session_id: int, block_id: int | None, kind: str) -> int:
        with self._conn:
            cur = self._conn.execute(
                "INSERT INTO pauses (session_id, block_id, kind, started_at) VALUES (?, ?, ?, ?)",
                (session_id, block_id, kind, self._stamp()),
            )
        return _row_id(cur)

    def end_pause(self, pause_id: int) -> None:
        with self._conn:
            self._conn.execute(
                "UPDATE pauses SET ended_at = ? WHERE id = ?", (self._stamp(), pause_id)
            )

    def get_open_session(self) -> OpenSession | None:
        row = self._conn.execute(
            "SELECT * FROM sessions WHERE status = 'open' ORDER BY id DESC LIMIT 1"
        ).fetchone()
        if row is None:
            return None
        sid = row["id"]
        blocks = self._conn.execute(
            "SELECT * FROM blocks WHERE session_id = ? ORDER BY block_no, id", (sid,)
        ).fetchall()
        pauses = self._conn.execute(
            "SELECT * FROM pauses WHERE session_id = ? ORDER BY id", (sid,)
        ).fetchall()
        return OpenSession(
            session=SessionRow(**dict(row)),
            blocks=[BlockRow(**dict(b)) for b in blocks],
            pauses=[PauseRow(**dict(p)) for p in pauses],
        )

    def count_blocks_today(self) -> int:
        today = self._now().astimezone().date()
        rows = self._conn.execute("SELECT started_at FROM blocks").fetchall()
        return sum(
            1 for r in rows if datetime.fromisoformat(r["started_at"]).astimezone().date() == today
        )

    def load_settings(self) -> Settings:
        return Settings.from_dict(self.get_value(SETTINGS_KEY, {}))

    def save_settings(self, settings: Settings) -> None:
        self.set_value(SETTINGS_KEY, settings.to_dict())

    def get_value(self, key: str, default: Any = None) -> Any:
        row = self._conn.execute("SELECT value FROM settings WHERE key = ?", (key,)).fetchone()
        return default if row is None else json.loads(row["value"])

    def set_value(self, key: str, value: Any) -> None:
        with self._conn:
            self._conn.execute(
                "INSERT INTO settings (key, value) VALUES (?, ?)"
                " ON CONFLICT(key) DO UPDATE SET value = excluded.value",
                (key, json.dumps(value)),
            )

    def close(self) -> None:
        self._conn.close()


def _row_id(cursor: sqlite3.Cursor) -> int:
    assert cursor.lastrowid is not None
    return cursor.lastrowid
