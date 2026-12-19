import logging
import os
from threading import Lock

from alpaca.data.historical import CryptoHistoricalDataClient

from src.market.alpaca_client import create_client, get_btc_quote
from src.market.backfill import run_backfill
from src.storage.database import save_observation


_INGESTION_LOCK = Lock()
DEFAULT_INGESTION_INTERVAL_SECONDS = 300


def get_ingestion_interval_seconds() -> int:
    """Return the configured delay between market-data and agent cycles."""
    raw_value = os.getenv(
        "TRADE_AGENT_INGESTION_INTERVAL_SECONDS",
        str(DEFAULT_INGESTION_INTERVAL_SECONDS),
    )
    try:
        interval = int(raw_value)
    except ValueError as error:
        raise ValueError(
            "TRADE_AGENT_INGESTION_INTERVAL_SECONDS must be an integer"
        ) from error
    if interval <= 0:
        raise ValueError(
            "TRADE_AGENT_INGESTION_INTERVAL_SECONDS must be positive"
        )
    return interval


def ingest_market_data(
    client: CryptoHistoricalDataClient | None = None,
) -> dict:
    """Refresh completed OHLCV bars and one raw quote before agent reasoning."""
    with _INGESTION_LOCK:
        market_client = client or create_client()
        backfill_results = run_backfill(market_client)

        quote_status = "saved"
        try:
            quote = get_btc_quote(market_client)
            save_observation(quote)
        except Exception:
            quote_status = "unavailable"
            logging.exception(
                "Could not fetch or save the current BTC/USD quote; "
                "continuing with OHLCV market data."
            )

        return {
            "bars": backfill_results,
            "quote_status": quote_status,
        }
