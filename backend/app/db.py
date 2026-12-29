from __future__ import annotations

import sqlite3
from contextlib import contextmanager
from pathlib import Path
from typing import Iterator

SCHEMA_SQL = """
CREATE TABLE IF NOT EXISTS users (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    username TEXT NOT NULL UNIQUE,
    password_hash TEXT NOT NULL,
    role TEXT NOT NULL CHECK (role IN ('admin', 'member')),
    is_active INTEGER NOT NULL DEFAULT 1 CHECK (is_active IN (0, 1)),
    daily_checkin_time TEXT NOT NULL DEFAULT '09:00',
    last_daily_batch_date TEXT,
    notify_on_summary INTEGER NOT NULL DEFAULT 1 CHECK (notify_on_summary IN (0, 1)),
    notify_on_error INTEGER NOT NULL DEFAULT 1 CHECK (notify_on_error IN (0, 1)),
    push_config_enc TEXT,
    created_at TEXT NOT NULL DEFAULT (datetime('now'))
);

CREATE TABLE IF NOT EXISTS invite_codes (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    code TEXT NOT NULL UNIQUE,
    created_by INTEGER NOT NULL REFERENCES users(id) ON DELETE CASCADE,
    used_by INTEGER REFERENCES users(id) ON DELETE SET NULL,
    used_at TEXT,
    expires_at INTEGER,
    created_at TEXT NOT NULL DEFAULT (datetime('now'))
);

CREATE TABLE IF NOT EXISTS wb_accounts (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    user_id INTEGER NOT NULL REFERENCES users(id) ON DELETE CASCADE,
    alias TEXT NOT NULL,
    group_tag TEXT NOT NULL DEFAULT '',
    auth_channel TEXT NOT NULL CHECK (auth_channel IN ('rt', 'web')),
    credential_enc TEXT NOT NULL,
    credential_masked TEXT NOT NULL,
    enabled INTEGER NOT NULL DEFAULT 1 CHECK (enabled IN (0, 1)),
    travel_auto INTEGER NOT NULL DEFAULT 1 CHECK (travel_auto IN (0, 1)),
    preferred_location_id INTEGER CHECK (preferred_location_id IS NULL OR preferred_location_id BETWEEN 1 AND 4),
    health_status TEXT NOT NULL DEFAULT 'unknown' CHECK (health_status IN ('healthy', 'auth_expired', 'error', 'unknown')),
    error_notified INTEGER NOT NULL DEFAULT 0 CHECK (error_notified IN (0, 1)),
    last_error TEXT,
    snapshot_json TEXT,
    next_travel_check_at INTEGER,
    last_checkin_date TEXT,
    updated_at TEXT NOT NULL DEFAULT (datetime('now')),
    created_at TEXT NOT NULL DEFAULT (datetime('now'))
);

CREATE INDEX IF NOT EXISTS idx_wb_accounts_user_group
    ON wb_accounts(user_id, group_tag);

CREATE INDEX IF NOT EXISTS idx_wb_accounts_travel_due
    ON wb_accounts(enabled, travel_auto, health_status, next_travel_check_at);

CREATE TABLE IF NOT EXISTS task_logs (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    user_id INTEGER NOT NULL REFERENCES users(id) ON DELETE CASCADE,
    account_id INTEGER NOT NULL REFERENCES wb_accounts(id) ON DELETE CASCADE,
    trigger_source TEXT NOT NULL CHECK (trigger_source IN ('schedule', 'manual')),
    task_type TEXT NOT NULL CHECK (task_type IN ('checkin', 'travel', 'refresh')),
    result_status TEXT NOT NULL CHECK (result_status IN ('ok', 'skipped', 'failed')),
    points_delta INTEGER,
    message TEXT NOT NULL,
    created_at TEXT NOT NULL DEFAULT (datetime('now'))
);

CREATE INDEX IF NOT EXISTS idx_task_logs_account_created
    ON task_logs(account_id, id DESC);
"""


def connect_db(db_path: Path) -> sqlite3.Connection:
    conn = sqlite3.connect(str(db_path), check_same_thread=False, timeout=15.0)
    conn.row_factory = sqlite3.Row
    conn.execute("PRAGMA journal_mode=WAL;")
    conn.execute("PRAGMA foreign_keys=ON;")
    return conn


def init_db(db_path: Path) -> None:
    db_path.parent.mkdir(parents=True, exist_ok=True)
    with connect_db(db_path) as conn:
        conn.executescript(SCHEMA_SQL)


@contextmanager
def get_conn(db_path: Path) -> Iterator[sqlite3.Connection]:
    conn = connect_db(db_path)
    try:
        yield conn
        conn.commit()
    except Exception:
        conn.rollback()
        raise
    finally:
        conn.close()


def trim_account_logs(conn: sqlite3.Connection, account_id: int, keep: int = 200) -> None:
    conn.execute(
        """
        DELETE FROM task_logs
        WHERE account_id = ?
          AND id NOT IN (
              SELECT id FROM task_logs
              WHERE account_id = ?
              ORDER BY id DESC
              LIMIT ?
          )
        """,
        (account_id, account_id, keep),
    )
