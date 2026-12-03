CREATE TABLE IF NOT EXISTS sessions (
    id INTEGER PRIMARY KEY,
    started_at TEXT NOT NULL,
    ended_at TEXT,
    status TEXT NOT NULL CHECK (status IN ('open', 'closed'))
);

CREATE TABLE IF NOT EXISTS blocks (
    id INTEGER PRIMARY KEY,
    session_id INTEGER NOT NULL REFERENCES sessions (id),
    block_no INTEGER NOT NULL,
    started_at TEXT NOT NULL,
    ended_at TEXT,
    planned_secs INTEGER NOT NULL,
    overtime_secs REAL,
    decision TEXT CHECK (decision IN ('continue', 'stop') OR decision IS NULL)
);

CREATE TABLE IF NOT EXISTS pauses (
    id INTEGER PRIMARY KEY,
    session_id INTEGER NOT NULL REFERENCES sessions (id),
    block_id INTEGER REFERENCES blocks (id),
    kind TEXT NOT NULL CHECK (kind IN ('pause', 'break')),
    started_at TEXT NOT NULL,
    ended_at TEXT
);

CREATE TABLE IF NOT EXISTS settings (
    key TEXT PRIMARY KEY,
    value TEXT NOT NULL
);
