"""SQLite database: one file (ajo.db) shared by the bot and the dashboard."""
import os
import sqlite3

DB_PATH = os.getenv("AJO_DB_PATH", os.path.join(os.path.dirname(__file__), "..", "ajo.db"))

SCHEMA = """
CREATE TABLE IF NOT EXISTS users (
    id            INTEGER PRIMARY KEY,         -- Telegram user id
    username      TEXT,
    full_name     TEXT,
    phone         TEXT,
    bvn_masked    TEXT,                        -- we never store the full (fake) BVN
    pin_hash      TEXT,
    pin_salt      TEXT,
    kyc_done      INTEGER DEFAULT 0,
    trust_score   INTEGER DEFAULT 50,          -- 0..100, starts at 50
    on_time       INTEGER DEFAULT 0,
    late          INTEGER DEFAULT 0,
    defaults      INTEGER DEFAULT 0,
    streak        INTEGER DEFAULT 0,           -- on-time payments in a row
    best_streak   INTEGER DEFAULT 0,
    created_at    TEXT DEFAULT CURRENT_TIMESTAMP
);

CREATE TABLE IF NOT EXISTS groups (
    id            INTEGER PRIMARY KEY,         -- Telegram chat id
    title         TEXT,
    admin_id      INTEGER,
    amount        INTEGER,                     -- contribution per member per round, in naira
    frequency     TEXT,                        -- daily | weekly | monthly | demo
    size          INTEGER,                     -- number of members
    payout_mode   TEXT,                        -- fixed | random | bidding
    late_fee      INTEGER DEFAULT 0,
    min_trust     INTEGER DEFAULT 0,           -- minimum trust score to join
    status        TEXT DEFAULT 'setup',        -- setup | active | completed
    current_round INTEGER DEFAULT 0,
    created_at    TEXT DEFAULT CURRENT_TIMESTAMP
);

CREATE TABLE IF NOT EXISTS members (
    group_id         INTEGER,
    user_id          INTEGER,
    position         INTEGER,                  -- payout order (1 = first to collect)
    outstanding_fees INTEGER DEFAULT 0,        -- unpaid late fees
    has_collected    INTEGER DEFAULT 0,
    bonus_earned     INTEGER DEFAULT 0,        -- share of winning bids (bidding mode)
    joined_at        TEXT DEFAULT CURRENT_TIMESTAMP,
    PRIMARY KEY (group_id, user_id)
);

CREATE TABLE IF NOT EXISTS rounds (
    id                 INTEGER PRIMARY KEY AUTOINCREMENT,
    group_id           INTEGER,
    number             INTEGER,
    recipient_id       INTEGER,                -- NULL in bidding mode until payout
    due_at             TEXT,                   -- ISO timestamp (UTC)
    status             TEXT DEFAULT 'open',    -- open | paid_out
    payout_amount      INTEGER,
    payout_reference   TEXT,
    winning_bid        INTEGER DEFAULT 0,
    paid_out_at        TEXT,
    reminder_sent      INTEGER DEFAULT 0,
    defaults_processed INTEGER DEFAULT 0
);

CREATE TABLE IF NOT EXISTS contributions (
    id         INTEGER PRIMARY KEY AUTOINCREMENT,
    group_id   INTEGER,
    round_id   INTEGER,
    user_id    INTEGER,
    amount     INTEGER,                        -- contribution only
    late_fee   INTEGER DEFAULT 0,              -- late fees paid together with it
    reference  TEXT UNIQUE,
    status     TEXT DEFAULT 'pending',         -- pending | success
    on_time    INTEGER,
    created_at TEXT DEFAULT CURRENT_TIMESTAMP,
    paid_at    TEXT
);

CREATE TABLE IF NOT EXISTS bids (
    round_id INTEGER,
    user_id  INTEGER,
    amount   INTEGER,                          -- discount the bidder gives up
    PRIMARY KEY (round_id, user_id)
);

CREATE TABLE IF NOT EXISTS defaults_log (
    id        INTEGER PRIMARY KEY AUTOINCREMENT,
    group_id  INTEGER,
    round_id  INTEGER,
    user_id   INTEGER,
    fee       INTEGER,
    flagged_at TEXT
);
"""


def connect(path: str | None = None) -> sqlite3.Connection:
    conn = sqlite3.connect(path or DB_PATH, check_same_thread=False)
    conn.row_factory = sqlite3.Row
    conn.execute("PRAGMA foreign_keys = ON")
    conn.executescript(SCHEMA)
    return conn
