"""SQLite schema and helpers. One file database so the lab runs with no services."""
from __future__ import annotations

import hashlib
import secrets
import sqlite3
import time

SCHEMA = """
CREATE TABLE IF NOT EXISTS businesses(
  id INTEGER PRIMARY KEY, name TEXT NOT NULL, suspended INTEGER NOT NULL DEFAULT 0,
  features TEXT NOT NULL DEFAULT '{"ai":true,"games":false}', created INTEGER NOT NULL);
CREATE TABLE IF NOT EXISTS operators(
  id INTEGER PRIMARY KEY, business_id INTEGER NOT NULL REFERENCES businesses(id),
  name TEXT NOT NULL, token_hash TEXT NOT NULL UNIQUE, disabled INTEGER NOT NULL DEFAULT 0);
CREATE TABLE IF NOT EXISTS devices(
  id INTEGER PRIMARY KEY, token_hash TEXT NOT NULL UNIQUE, pair_code TEXT UNIQUE,
  business_id INTEGER REFERENCES businesses(id), label TEXT NOT NULL DEFAULT '',
  table_name TEXT NOT NULL DEFAULT '', status TEXT NOT NULL DEFAULT 'pending',
  created INTEGER NOT NULL, last_seen INTEGER NOT NULL DEFAULT 0, app_version INTEGER NOT NULL DEFAULT 0,
  current_slide INTEGER NOT NULL DEFAULT 0, tz_offset_min INTEGER NOT NULL DEFAULT 0);
CREATE TABLE IF NOT EXISTS slides(
  id INTEGER PRIMARY KEY,
  business_id INTEGER REFERENCES businesses(id),      -- NULL means the master (platform owner)
  target_business_id INTEGER REFERENCES businesses(id), -- master slides only: NULL = whole network
  target_device_id INTEGER REFERENCES devices(id),      -- master slides only: NULL = every device in scope
  reserved INTEGER NOT NULL DEFAULT 0,                  -- master slots operators cannot remove or override
  every_n INTEGER NOT NULL DEFAULT 1,                   -- reserved slot appears once per N operator slides
  kind TEXT NOT NULL, title TEXT NOT NULL DEFAULT '', body TEXT NOT NULL DEFAULT '',
  bg TEXT NOT NULL DEFAULT '#1b2a41', fg TEXT NOT NULL DEFAULT '#ffffff',
  image BLOB, qr_url TEXT NOT NULL DEFAULT '', duration_s INTEGER NOT NULL DEFAULT 8,
  start_at INTEGER NOT NULL DEFAULT 0, end_at INTEGER NOT NULL DEFAULT 0,
  days INTEGER NOT NULL DEFAULT 0, minute_from INTEGER NOT NULL DEFAULT 0, minute_to INTEGER NOT NULL DEFAULT 0,
  status TEXT NOT NULL DEFAULT 'approved',              -- approved | blocked (master can block an operator's slide)
  position INTEGER NOT NULL DEFAULT 0, created INTEGER NOT NULL);
CREATE TABLE IF NOT EXISTS events(
  eid TEXT PRIMARY KEY, device_id INTEGER NOT NULL REFERENCES devices(id), business_id INTEGER,
  slide_id INTEGER NOT NULL, kind TEXT NOT NULL, at INTEGER NOT NULL, duration_ms INTEGER NOT NULL DEFAULT 0,
  game TEXT NOT NULL DEFAULT '');   -- kind 'game' rows: slide_id is 0 and game names what was played
CREATE INDEX IF NOT EXISTS events_by_slide ON events(slide_id, kind);
CREATE TABLE IF NOT EXISTS games(
  id TEXT PRIMARY KEY, title TEXT NOT NULL, enabled INTEGER NOT NULL DEFAULT 1,
  price_cents INTEGER NOT NULL DEFAULT 0 CHECK (price_cents >= 0));  -- the master sets both from the dashboard
INSERT OR IGNORE INTO games(id, title) VALUES('tictactoe', 'Tic-tac-toe');
INSERT OR IGNORE INTO games(id, title) VALUES('memory', 'Memory match');
CREATE TABLE IF NOT EXISTS purchases(          -- a customer paying for a priced game from a phone; paid opens a timed pass
  id TEXT PRIMARY KEY, device_id INTEGER NOT NULL REFERENCES devices(id), business_id INTEGER,
  game TEXT NOT NULL REFERENCES games(id), amount_cents INTEGER NOT NULL CHECK (amount_cents > 0),
  status TEXT NOT NULL DEFAULT 'pending',       -- pending | paid (expired is worked out from the clock)
  created INTEGER NOT NULL, paid_at INTEGER NOT NULL DEFAULT 0, expires_at INTEGER NOT NULL DEFAULT 0);
CREATE TABLE IF NOT EXISTS app_release(
  id INTEGER PRIMARY KEY CHECK (id = 1), version_code INTEGER NOT NULL, sha256 TEXT NOT NULL, apk BLOB NOT NULL);
"""


def connect(path: str) -> sqlite3.Connection:
    conn = sqlite3.connect(path, check_same_thread=False, isolation_level=None)
    conn.row_factory = sqlite3.Row
    conn.execute("PRAGMA foreign_keys=ON")
    conn.executescript(SCHEMA)
    return conn


def sha(value: str) -> str:
    return hashlib.sha256(value.encode()).hexdigest()


def new_token() -> str:
    return secrets.token_urlsafe(24)


PAIR_ALPHABET = "ABCDEFGHJKMNPQRSTUVWXYZ23456789"  # no 0, O, 1, I, L: it is read off a tablet screen


def new_pair_code(conn: sqlite3.Connection) -> str:
    while True:
        code = "".join(secrets.choice(PAIR_ALPHABET) for _ in range(6))
        if not conn.execute("SELECT 1 FROM devices WHERE pair_code=?", (code,)).fetchone():
            return code


def now() -> int:
    return int(time.time())
