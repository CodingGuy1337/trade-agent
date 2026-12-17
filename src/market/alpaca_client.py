import os

from dotenv import load_dotenv
from alpaca.data.historical import CryptoHistoricalDataClient
from alpaca.data.requests import CryptoLatestQuoteRequest

load_dotenv()

API_KEY = os.getenv("ALPACA_API_KEY")
SECRET_KEY = os.getenv("ALPACA_SECRET_KEY")

client = CryptoHistoricalDataClient(
    api_key=API_KEY,
    secret_key=SECRET_KEY
)


def get_btc_quote():
    request = CryptoLatestQuoteRequest(
        symbol_or_symbols=["BTC/USD"]
    )

    quotes = client.get_crypto_latest_quote(request)

    quote = quotes["BTC/USD"]

    return {
        "symbol": "BTC/USD",
        "bid": float(quote.bid_price),
        "ask": float(quote.ask_price),
        "midpoint": (float(quote.bid_price) + float(quote.ask_price)) / 2,
        "timestamp": quote.timestamp.isoformat()
    }


if __name__ == "__main__":
    print(get_btc_quote())