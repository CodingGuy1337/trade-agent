import os
from pathlib import Path

from alpaca.data.historical import CryptoHistoricalDataClient
from alpaca.data.requests import CryptoLatestQuoteRequest
from dotenv import load_dotenv


PROJECT_ROOT = Path(__file__).resolve().parents[2]
load_dotenv(PROJECT_ROOT / ".env")


def validate_market_data_config() -> None:
    """Fail clearly when the Alpaca credentials required by this app are absent."""
    if not os.getenv("ALPACA_API_KEY") or not os.getenv("ALPACA_SECRET_KEY"):
        raise RuntimeError(
            "Missing ALPACA_API_KEY or ALPACA_SECRET_KEY in environment or .env"
        )


def create_client() -> CryptoHistoricalDataClient:
    """Create one configured Alpaca crypto data client for an application run."""
    validate_market_data_config()
    return CryptoHistoricalDataClient(
        api_key=os.environ["ALPACA_API_KEY"],
        secret_key=os.environ["ALPACA_SECRET_KEY"],
    )


def get_btc_quote(
    client: CryptoHistoricalDataClient | None = None,
) -> dict[str, str | float]:
    """Fetch a current BTC/USD bid/ask quote, without deriving traded volume."""
    market_client = client or create_client()
    request = CryptoLatestQuoteRequest(symbol_or_symbols=["BTC/USD"])
    quotes = market_client.get_crypto_latest_quote(request)
    quote = quotes["BTC/USD"]
    bid = float(quote.bid_price)
    ask = float(quote.ask_price)

    return {
        "symbol": "BTC/USD",
        "bid": bid,
        "ask": ask,
        "midpoint": (bid + ask) / 2,
        "timestamp": quote.timestamp.isoformat(),
    }
