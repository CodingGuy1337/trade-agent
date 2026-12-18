
import sqlite3
from pathlib import Path
from datetime import datetime, timezone

PROJECT_ROOT = Path(__file__).resolve().parents[2]
DB_PATH = PROJECT_ROOT / "data" / "tradeagent.db"


def initialize_database():
    DB_PATH.parent.mkdir(parents=True, exist_ok=True)

    with sqlite3.connect(DB_PATH) as connection:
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
            CREATE INDEX IF NOT EXISTS idx_market_symbol_time
            ON market_observations (symbol, observed_at)
        """)


def save_observation(quote):
    bid = float(quote["bid"])
    ask = float(quote["ask"])

    collected_at = datetime.now(timezone.utc).isoformat()

    with sqlite3.connect(DB_PATH) as connection:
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
