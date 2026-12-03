from __future__ import annotations

import sqlite3
from datetime import UTC, datetime, timedelta
from pathlib import Path

import pytest

from poker_timer.core.models import Settings
from poker_timer.data.repository import Repository


class FakeNow:
    def __init__(self, value: datetime) -> None:
        self.value = value

    def __call__(self) -> datetime:
        return self.value


@pytest.fixture
def now() -> FakeNow:
    return FakeNow(datetime(2025, 3, 10, 12, 0, tzinfo=UTC))


@pytest.fixture
def repo(tmp_path: Path, now: FakeNow) -> Repository:
    repository = Repository(tmp_path / "t.db", now=now)
    yield repository
    repository.close()


def test_schema_created(tmp_path: Path) -> None:
    path = tmp_path / "t.db"
    Repository(path).close()
    Repository(path).close()
    conn = sqlite3.connect(path)
    names = {r[0] for r in conn.execute("SELECT name FROM sqlite_master WHERE type='table'")}
    assert {"sessions", "blocks", "pauses", "settings"} <= names
    assert conn.execute("PRAGMA journal_mode").fetchone()[0] == "wal"
    conn.close()


def test_foreign_keys_enforced(repo: Repository) -> None:
    with pytest.raises(sqlite3.IntegrityError):
        repo.start_block(999, 1, 1800)


def test_session_block_pause_lifecycle(repo: Repository, now: FakeNow) -> None:
    sid = repo.open_session()
    bid = repo.start_block(sid, 1, 1800)
    pid = repo.start_pause(sid, bid, "pause")
    now.value += timedelta(seconds=30)
    repo.end_pause(pid)
    repo.end_block(bid, "continue", 12.5)
    brk = repo.start_pause(sid, None, "break")

    open_session = repo.get_open_session()
    assert open_session is not None
    assert open_session.session.id == sid
    assert open_session.session.status == "open"
    assert open_session.session.started_at == "2025-03-10T12:00:00+00:00"
    (block,) = open_session.blocks
    assert (block.block_no, block.planned_secs, block.decision) == (1, 1800, "continue")
    assert block.overtime_secs == 12.5
    assert block.ended_at == "2025-03-10T12:00:30+00:00"
    pause, brk_row = open_session.pauses
    assert (pause.id, pause.kind, pause.block_id) == (pid, "pause", bid)
    assert pause.ended_at == "2025-03-10T12:00:30+00:00"
    assert (brk_row.id, brk_row.kind, brk_row.block_id, brk_row.ended_at) == (
        brk,
        "break",
        None,
        None,
    )

    repo.close_session(sid)
    assert repo.get_open_session() is None


def test_invalid_values_rejected(repo: Repository) -> None:
    sid = repo.open_session()
    bid = repo.start_block(sid, 1, 1800)
    with pytest.raises(sqlite3.IntegrityError):
        repo.end_block(bid, "maybe", 0)
    with pytest.raises(sqlite3.IntegrityError):
        repo.start_pause(sid, None, "nap")


def test_settings_round_trip(repo: Repository) -> None:
    assert repo.load_settings() == Settings()
    custom = Settings(block_secs=900, warning_secs=60, sound_enabled=False, sound_path="x.wav")
    repo.save_settings(custom)
    assert repo.load_settings() == custom


def test_count_blocks_today(repo: Repository, now: FakeNow) -> None:
    sid = repo.open_session()
    assert repo.count_blocks_today() == 0
    now.value = datetime(2025, 3, 8, 12, 0, tzinfo=UTC)
    repo.start_block(sid, 1, 1800)
    now.value = datetime(2025, 3, 10, 12, 0, tzinfo=UTC)
    repo.start_block(sid, 2, 1800)
    repo.start_block(sid, 3, 1800)
    assert repo.count_blocks_today() == 2
    now.value = datetime(2025, 3, 8, 12, 0, tzinfo=UTC)
    assert repo.count_blocks_today() == 1


def test_kv_round_trip(repo: Repository) -> None:
    assert repo.get_value("overlay_pos") is None
    assert repo.get_value("overlay_pos", [0, 0]) == [0, 0]
    repo.set_value("overlay_pos", {"x": 10, "y": 20})
    assert repo.get_value("overlay_pos") == {"x": 10, "y": 20}
    repo.set_value("overlay_pos", {"x": 1, "y": 2})
    assert repo.get_value("overlay_pos") == {"x": 1, "y": 2}
