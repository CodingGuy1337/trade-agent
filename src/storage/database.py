
import json
import sqlite3
from pathlib import Path
from datetime import datetime, timezone

PROJECT_ROOT = Path(__file__).resolve().parents[2]
DB_PATH = PROJECT_ROOT / "data" / "tradeagent.db"


def get_connection():
    connection = sqlite3.connect(DB_PATH)
    connection.execute("PRAGMA foreign_keys = ON")
    return connection


def initialize_database():
    DB_PATH.parent.mkdir(parents=True, exist_ok=True)

    with get_connection() as connection:

        connection.execute("""
            CREATE TABLE IF NOT EXISTS market_observations (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                symbol TEXT NOT NULL,
                observed_at TEXT NOT NULL,
                collected_at TEXT NOT NULL,
                bid REAL NOT NULL CHECK (bid > 0),
                ask REAL NOT NULL CHECK (ask >= bid),
                midpoint REAL NOT NULL CHECK (midpoint > 0),
                spread REAL NOT NULL CHECK (spread >= 0)
            )
        """)

        connection.execute("""
            CREATE TABLE IF NOT EXISTS agent_cycles (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                started_at TEXT NOT NULL,
                completed_at TEXT,
                status TEXT NOT NULL DEFAULT 'running'
                CHECK (status IN ('running', 'completed', 'failed'))
            )
        """)

        connection.execute("""
            CREATE TABLE IF NOT EXISTS agent_events (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                cycle_id INTEGER NOT NULL,
                sequence INTEGER NOT NULL,
                event_type TEXT NOT NULL,
                timestamp TEXT NOT NULL,
                payload TEXT NOT NULL,
                FOREIGN KEY (cycle_id) REFERENCES agent_cycles(id),
                UNIQUE (cycle_id, sequence)
            )
        """)

        connection.execute("""
            CREATE INDEX IF NOT EXISTS idx_market_symbol_time
            ON market_observations (symbol, observed_at)
        """)


def start_cycle():
    with get_connection() as connection:
        cursor = connection.execute("""
            INSERT INTO agent_cycles (started_at)
            VALUES (?)
        """, (datetime.now(timezone.utc).isoformat(),))

        return cursor.lastrowid


def record_event(cycle_id, event_type, payload):
    if not isinstance(payload, dict):
        raise TypeError("payload must be a dictionary")

    with get_connection() as connection:
        connection.execute("BEGIN IMMEDIATE")

        cursor = connection.execute("""
            SELECT COALESCE(MAX(sequence), 0) + 1
            FROM agent_events
            WHERE cycle_id = ?
        """, (cycle_id,))

        next_sequence = cursor.fetchone()[0]

        connection.execute("""
            INSERT INTO agent_events (
                cycle_id, sequence, event_type, timestamp, payload
            )
            VALUES (?, ?, ?, ?, ?)
        """, (
            cycle_id,
            next_sequence,
            event_type,
            datetime.now(timezone.utc).isoformat(),
            json.dumps(payload)
        ))


def finish_cycle(cycle_id, status):
    if status not in ("completed", "failed"):
        raise ValueError("status must be 'completed' or 'failed'")

    with get_connection() as connection:
        cursor = connection.execute("""
            UPDATE agent_cycles
            SET completed_at = ?, status = ?
            WHERE id = ? AND status = 'running'
        """, (
            datetime.now(timezone.utc).isoformat(),
            status,
            cycle_id
        ))

        if cursor.rowcount == 0:
            raise ValueError(
                f"Cycle {cycle_id} does not exist or is not running"
            )


def save_observation(quote):
    bid = float(quote["bid"])
    ask = float(quote["ask"])

    collected_at = datetime.now(timezone.utc).isoformat()

    with get_connection() as connection:
        connection.execute("""
            INSERT INTO market_observations (
                symbol, observed_at, collected_at,
                bid, ask, midpoint, spread
            )
            VALUES (?, ?, ?, ?, ?, ?, ?)
        """, (
            quote["symbol"],
            quote["timestamp"],
            collected_at,
            bid,
            ask,
            (bid + ask) / 2,
            ask - bid
        ))


def get_latest_observation(symbol):
    with get_connection() as connection:
        cursor = connection.execute("""
            SELECT symbol, observed_at, collected_at,
                   bid, ask, midpoint, spread
            FROM market_observations
            WHERE symbol = ?
            ORDER BY observed_at DESC, id DESC
            LIMIT 1
        """, (symbol,))

        row = cursor.fetchone()

        if row:
            return {
                "symbol": row[0],
                "observed_at": row[1],
                "collected_at": row[2],
                "bid": row[3],
                "ask": row[4],
                "midpoint": row[5],
                "spread": row[6]
            }

        return None


def get_recent_observations(symbol, limit=10):
    if not isinstance(limit, int) or limit <= 0:
        raise ValueError("limit must be a positive integer")

    with get_connection() as connection:
        cursor = connection.execute("""
            SELECT symbol, observed_at, collected_at,
                   bid, ask, midpoint, spread
            FROM market_observations
            WHERE symbol = ?
            ORDER BY observed_at DESC, id DESC
            LIMIT ?
        """, (symbol, limit))

        rows = cursor.fetchall()

        return [
            {
                "symbol": row[0],
                "observed_at": row[1],
                "collected_at": row[2],
                "bid": row[3],
                "ask": row[4],
                "midpoint": row[5],
                "spread": row[6]
            }
            for row in rows
        ]
