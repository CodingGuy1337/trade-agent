
import sqlite3
from pathlib import Path
from datetime import datetime, timezone

PROJECT_ROOT = Path(__file__).resolve().parents[2]
DB_PATH = PROJECT_ROOT / "data" / "tradeagent.db"

DEFAULT_TIMEFRAMES = [1, 5, 15, 60]


def initialize_candle_table():
    DB_PATH.parent.mkdir(parents=True, exist_ok=True)

    with sqlite3.connect(DB_PATH) as connection:
        connection.execute("""
            CREATE TABLE IF NOT EXISTS quote_candles (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                symbol TEXT NOT NULL,
                timeframe INTEGER NOT NULL,
                timestamp TEXT NOT NULL,
                open REAL NOT NULL,
                high REAL NOT NULL,
                low REAL NOT NULL,
                close REAL NOT NULL,
                observation_count INTEGER NOT NULL,
                is_closed INTEGER NOT NULL DEFAULT 1,
                UNIQUE(symbol, timeframe, timestamp)
            )
        """)

        # Migrate existing tables without deleting their data.
        columns = {
            row[1]
            for row in connection.execute(
                "PRAGMA table_info(quote_candles)"
            ).fetchall()
        }

        if "is_closed" not in columns:
            connection.execute("""
                ALTER TABLE quote_candles
                ADD COLUMN is_closed INTEGER NOT NULL DEFAULT 1
            """)


def update_candles(quote, timeframes=None):
    """
    Incrementally update quote-derived candles using one new observation.

    The collector is expected to provide observations chronologically.
    """

    if timeframes is None:
        timeframes = DEFAULT_TIMEFRAMES

    symbol = quote["symbol"]
    midpoint = float(quote["midpoint"])

    observed_at = datetime.fromisoformat(quote["timestamp"])

    if observed_at.tzinfo is None:
        observed_at = observed_at.replace(tzinfo=timezone.utc)

    observed_at = observed_at.astimezone(timezone.utc)

    processed = []

    initialize_candle_table()

    with sqlite3.connect(DB_PATH) as connection:

        for timeframe in timeframes:
            if not isinstance(timeframe, int) or timeframe <= 0:
                raise ValueError("Timeframes must be positive integers")

            interval_seconds = timeframe * 60

            # Calculate the UTC start of the candle.
            epoch = int(observed_at.timestamp())
            bucket_epoch = (
                epoch // interval_seconds
            ) * interval_seconds

            bucket_start = datetime.fromtimestamp(
                bucket_epoch,
                tz=timezone.utc
            )

            bucket_timestamp = bucket_start.isoformat()

            # Finalize all earlier candles for this symbol/timeframe.
            connection.execute("""
                UPDATE quote_candles
                SET is_closed = 1
                WHERE symbol = ?
                  AND timeframe = ?
                  AND timestamp < ?
                  AND is_closed = 0
            """, (
                symbol,
                timeframe,
                bucket_timestamp
            ))

            # Insert a new candle or update the existing one.
            connection.execute("""
                INSERT INTO quote_candles (
                    symbol,
                    timeframe,
                    timestamp,
                    open,
                    high,
                    low,
                    close,
                    observation_count,
                    is_closed
                )
                VALUES (?, ?, ?, ?, ?, ?, ?, 1, 0)

                ON CONFLICT(symbol, timeframe, timestamp)
                DO UPDATE SET
                    high = MAX(quote_candles.high, excluded.high),
                    low = MIN(quote_candles.low, excluded.low),
                    close = excluded.close,
                    observation_count =
                        quote_candles.observation_count + 1
            """, (
                symbol,
                timeframe,
                bucket_timestamp,
                midpoint,
                midpoint,
                midpoint,
                midpoint
            ))

            processed.append(timeframe)

    return processed


if __name__ == "__main__":
    initialize_candle_table()
    print("Candle table initialized.")
