
import logging
import os
import sqlite3

from datetime import datetime, timedelta, timezone
from pathlib import Path

from dotenv import load_dotenv

from alpaca.data.historical import CryptoHistoricalDataClient
from alpaca.data.requests import CryptoBarsRequest
from alpaca.data.timeframe import TimeFrame, TimeFrameUnit


# --------------------------------------------------
# Configuration
# --------------------------------------------------

PROJECT_ROOT = Path(__file__).resolve().parents[2]
DB_PATH = PROJECT_ROOT / "data" / "tradeagent.db"

load_dotenv(PROJECT_ROOT / ".env")

API_KEY = os.getenv("ALPACA_API_KEY")
SECRET_KEY = os.getenv("ALPACA_SECRET_KEY")

SYMBOL = "BTC/USD"
HISTORY_DAYS = 1200

# Maximum requested bars per API request.
MAX_BARS_PER_REQUEST = 9000

TIMEFRAMES = [
    {
        "name": "1Min",
        "timeframe": TimeFrame(1, TimeFrameUnit.Minute),
        "seconds": 60,
    },
    {
        "name": "5Min",
        "timeframe": TimeFrame(5, TimeFrameUnit.Minute),
        "seconds": 300,
    },
    {
        "name": "15Min",
        "timeframe": TimeFrame(15, TimeFrameUnit.Minute),
        "seconds": 900,
    },
    {
        "name": "1Hour",
        "timeframe": TimeFrame(1, TimeFrameUnit.Hour),
        "seconds": 3600,
    },
    {
        "name": "1Day",
        "timeframe": TimeFrame(1, TimeFrameUnit.Day),
        "seconds": 86400,
    },
]

logging.basicConfig(
    level=logging.INFO,
    format="%(asctime)s | %(levelname)s | %(message)s"
)


# --------------------------------------------------
# Database
# --------------------------------------------------

def initialize_database():

    DB_PATH.parent.mkdir(parents=True, exist_ok=True)

    with sqlite3.connect(DB_PATH) as connection:

        connection.execute("""
            CREATE TABLE IF NOT EXISTS market_bars (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                symbol TEXT NOT NULL,
                timeframe TEXT NOT NULL,
                timestamp TEXT NOT NULL,
                open REAL NOT NULL,
                high REAL NOT NULL,
                low REAL NOT NULL,
                close REAL NOT NULL,
                volume REAL NOT NULL,
                trade_count INTEGER,
                vwap REAL,
                UNIQUE(symbol, timeframe, timestamp)
            )
        """)

        connection.execute("""
            CREATE INDEX IF NOT EXISTS idx_market_bars_lookup
            ON market_bars (symbol, timeframe, timestamp)
        """)


def save_bars(symbol, timeframe, bars):

    records = []

    for bar in bars:

        records.append((
            symbol,
            timeframe,
            bar.timestamp.isoformat(),
            float(bar.open),
            float(bar.high),
            float(bar.low),
            float(bar.close),
            float(bar.volume),
            getattr(bar, "trade_count", None),
            getattr(bar, "vwap", None)
        ))

    if not records:
        return 0

    with sqlite3.connect(DB_PATH) as connection:

        connection.executemany("""
            INSERT INTO market_bars (
                symbol,
                timeframe,
                timestamp,
                open,
                high,
                low,
                close,
                volume,
                trade_count,
                vwap
            )
            VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?)

            ON CONFLICT(symbol, timeframe, timestamp)
            DO UPDATE SET
                open = excluded.open,
                high = excluded.high,
                low = excluded.low,
                close = excluded.close,
                volume = excluded.volume,
                trade_count = excluded.trade_count,
                vwap = excluded.vwap
        """, records)

    return len(records)


# --------------------------------------------------
# Alpaca Client
# --------------------------------------------------

def create_client():

    if not API_KEY or not SECRET_KEY:
        raise RuntimeError(
            "Missing ALPACA_API_KEY or ALPACA_SECRET_KEY in .env"
        )

    return CryptoHistoricalDataClient(
        api_key=API_KEY,
        secret_key=SECRET_KEY
    )


# --------------------------------------------------
# Historical Data Retrieval
# --------------------------------------------------

def backfill_timeframe(client, timeframe_config):

    timeframe_name = timeframe_config["name"]
    timeframe = timeframe_config["timeframe"]
    interval_seconds = timeframe_config["seconds"]

    end_date = datetime.now(timezone.utc)
    start_date = end_date - timedelta(days=HISTORY_DAYS)

    # Keep each request below the API bar limit.
    chunk_days = max(
        1,
        min(
            365,
            int(
                MAX_BARS_PER_REQUEST
                * interval_seconds
                / 86400
            )
        )
    )

    current_start = start_date
    total_saved = 0

    logging.info(
        "Starting %s backfill for %s",
        timeframe_name,
        SYMBOL
    )

    while current_start < end_date:

        current_end = min(
            current_start + timedelta(days=chunk_days),
            end_date
        )

        request = CryptoBarsRequest(
            symbol_or_symbols=[SYMBOL],
            timeframe=timeframe,
            start=current_start,
            end=current_end,
            limit=MAX_BARS_PER_REQUEST
        )

        response = client.get_crypto_bars(request)

        bars = response.data.get(SYMBOL, [])

        saved = save_bars(
            SYMBOL,
            timeframe_name,
            bars
        )

        total_saved += saved

        logging.info(
            "%s | %s to %s | Saved: %s",
            timeframe_name,
            current_start.date(),
            current_end.date(),
            saved
        )

        current_start = current_end

    logging.info(
        "Completed %s backfill. Total bars: %s",
        timeframe_name,
        total_saved
    )

    return total_saved


# --------------------------------------------------
# Main
# --------------------------------------------------

def run_backfill():

    initialize_database()

    client = create_client()

    grand_total = 0

    for timeframe_config in TIMEFRAMES:

        saved = backfill_timeframe(
            client,
            timeframe_config
        )

        grand_total += saved

    logging.info(
        "Historical backfill complete. Total bars saved: %s",
        grand_total
    )


if __name__ == "__main__":

    try:
        run_backfill()

    except KeyboardInterrupt:
        logging.warning("Backfill interrupted.")

    except Exception:
        logging.exception("Historical backfill failed.")
        raise
