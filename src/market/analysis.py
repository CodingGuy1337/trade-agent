
from statistics import mean, stdev

from src.storage.database import get_recent_observations


def calculate_returns(prices: list[float]) -> list[float]:
    """Calculate percentage returns between consecutive prices."""

    if len(prices) < 2:
        return []

    return [
        (prices[i] - prices[i - 1]) / prices[i - 1]
        for i in range(1, len(prices))
        if prices[i - 1] != 0
    ]


def calculate_volatility(prices: list[float]) -> float | None:
    """Calculate standard deviation of consecutive percentage returns."""

    returns = calculate_returns(prices)

    if len(returns) < 2:
        return None

    return stdev(returns)


def calculate_moving_average(
    prices: list[float],
    period: int
) -> float | None:
    """Calculate the moving average over the latest period prices."""

    if period <= 0:
        raise ValueError("Period must be positive.")

    if len(prices) < period:
        return None

    return mean(prices[-period:])


def analyze_market(
    symbol: str = "BTC/USD",
    observation_limit: int = 60
) -> dict:
    """
    Analyze recent market observations stored in SQLite.

    Returns numerical market metrics and a basic trend classification.
    """

    if observation_limit < 2:
        raise ValueError("Observation limit must be at least 2.")

    observations = get_recent_observations(
        symbol,
        limit=observation_limit
    )

    if len(observations) < 2:
        return {
            "symbol": symbol,
            "status": "insufficient_data",
            "observations_available": len(observations)
        }

    # Database results are newest first, so reverse them.
    observations = list(reversed(observations))

    prices = [
        float(observation["midpoint"])
        for observation in observations
    ]

    latest_price = prices[-1]

    sma_20 = calculate_moving_average(prices, 20)
    sma_50 = calculate_moving_average(prices, 50)
    volatility = calculate_volatility(prices)

    price_change = (
        (prices[-1] - prices[0]) / prices[0]
        if prices[0] != 0
        else None
    )

    # Basic trend classification.
    if sma_20 is not None and sma_50 is not None:
        if sma_20 > sma_50 and latest_price > sma_20:
            trend = "bullish"
        elif sma_20 < sma_50 and latest_price < sma_20:
            trend = "bearish"
        else:
            trend = "mixed"
    else:
        trend = "insufficient_data"

    return {
        "symbol": symbol,
        "status": "success",
        "observations_available": len(observations),
        "latest_price": latest_price,
        "price_change": price_change,
        "sma_20": sma_20,
        "sma_50": sma_50,
        "volatility": volatility,
        "trend": trend,
        "latest_timestamp": observations[-1]["observed_at"]
    }


if __name__ == "__main__":
    import json

    result = analyze_market()

    print(json.dumps(result, indent=4))
