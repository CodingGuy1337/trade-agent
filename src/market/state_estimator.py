
import math
import re
from datetime import datetime, timedelta, timezone
from statistics import stdev

from sqlalchemy import select

from src.storage.database import SessionLocal
from src.storage.models import MarketBar


_TIMEFRAME_PATTERN = re.compile(r"^([1-9][0-9]*)(Min|Hour|Day)$")


def _timeframe_duration(timeframe: str) -> timedelta:
    match = _TIMEFRAME_PATTERN.fullmatch(timeframe)
    if match is None:
        raise ValueError(f"Unsupported market-bar timeframe: {timeframe}")
    seconds_per_unit = {"Min": 60, "Hour": 3600, "Day": 86400}
    return timedelta(
        seconds=int(match.group(1)) * seconds_per_unit[match.group(2)]
    )


def get_market_state(
    symbol: str = "BTC/USD",
    timeframe: str = "1Hour",
    lookback: int = 100,
) -> dict:
    """
    Build a numerical representation of current market conditions.

    Returns:
        Price returns, moving averages, volatility, and relative volume.
    """

    if lookback < 51:
        raise ValueError("lookback must be at least 51 candles")
    interval = _timeframe_duration(timeframe)

    # Fetch one extra row in case the newest stored candle is still forming.
    with SessionLocal() as session:
        bars = session.execute(
            select(MarketBar)
            .where(
                MarketBar.symbol == symbol,
                MarketBar.timeframe == timeframe,
            )
            .order_by(MarketBar.timestamp.desc())
            .limit(lookback + 1)
        ).scalars().all()

    now = datetime.now(timezone.utc)
    bars = [
        bar for bar in bars
        if _bar_timestamp(bar.timestamp) + interval <= now
    ][:lookback]

    if len(bars) < 51:
        return {
            "status": "insufficient_data",
            "symbol": symbol,
            "timeframe": timeframe,
            "candles_available": len(bars),
            "candles_required": 51,
        }

    # Reverse into chronological order.
    bars.reverse()

    closes = [float(bar.close) for bar in bars]
    volumes = [float(bar.volume) for bar in bars]

    if any(price <= 0 for price in closes):
        raise ValueError("Candle closing prices must be positive")

    latest_price = closes[-1]

    # --------------------------------------------------
    # RETURNS
    # --------------------------------------------------

    def calculate_return(period):
        if len(closes) <= period:
            return None

        return (
            closes[-1] / closes[-1 - period]
        ) - 1

    returns = {
        "1h": calculate_return(1),
        "4h": calculate_return(4),
        "12h": calculate_return(12),
        "24h": calculate_return(24),
    }

    # --------------------------------------------------
    # MOVING AVERAGES
    # --------------------------------------------------

    sma_20 = sum(closes[-20:]) / 20
    sma_50 = sum(closes[-50:]) / 50

    price_vs_sma_20 = (latest_price / sma_20) - 1
    price_vs_sma_50 = (latest_price / sma_50) - 1

    if latest_price > sma_20 > sma_50:
        trend = "bullish"
    elif latest_price < sma_20 < sma_50:
        trend = "bearish"
    else:
        trend = "mixed"

    # --------------------------------------------------
    # VOLATILITY
    # --------------------------------------------------

    log_returns = [
        math.log(closes[i] / closes[i - 1])
        for i in range(1, len(closes))
    ]

    # Standard deviation of the most recent 24 hourly
    # log returns. This is not annualized.
    volatility_24h = stdev(log_returns[-24:])

    # --------------------------------------------------
    # VOLUME
    # --------------------------------------------------

    # Compare latest candle volume against the previous
    # 20 candles, excluding the latest candle itself.
    average_volume_20 = sum(volumes[-21:-1]) / 20

    if average_volume_20 > 0:
        relative_volume = volumes[-1] / average_volume_20
    else:
        relative_volume = None

    # --------------------------------------------------
    # OUTPUT
    # --------------------------------------------------

    return {
        "status": "success",
        "symbol": symbol,
        "timeframe": timeframe,
        "timestamp": str(bars[-1].timestamp),
        "candles_used": len(bars),

        "price": {
            "latest": latest_price,
            "return": returns,
        },

        "trend": {
            "classification": trend,
            "sma_20": sma_20,
            "sma_50": sma_50,
            "price_vs_sma_20": price_vs_sma_20,
            "price_vs_sma_50": price_vs_sma_50,
        },

        "volatility": {
            "rolling_24h": volatility_24h,
            "annualized": None,
        },

        "volume": {
            "latest": volumes[-1],
            "average_20": average_volume_20,
            "relative_volume": relative_volume,
        },
    }


def _bar_timestamp(timestamp: str) -> datetime:
    parsed = datetime.fromisoformat(timestamp.replace("Z", "+00:00"))
    if parsed.tzinfo is None:
        parsed = parsed.replace(tzinfo=timezone.utc)
    return parsed.astimezone(timezone.utc)


if __name__ == "__main__":
    import json

    state = get_market_state()

    print(json.dumps(state, indent=4))
