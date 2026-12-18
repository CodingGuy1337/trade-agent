from strands import tool

from src.storage.database import (
    get_latest_observation,
    get_recent_observations
)


@tool
def get_latest_market_observation(symbol: str) -> dict:
    """
    Retrieve the latest stored market observation for a symbol.
    """
    observation = get_latest_observation(symbol)

    if observation is None:
        return {"error": f"No observations found for {symbol}"}

    return observation

@tool
def get_recent_market_observations(symbol: str, limit: int = 5) -> list[dict]:
    """
    Retrieve the most recent stored market observations for a symbol.
    """
    observations = get_recent_observations(symbol, limit)

    if not observations:
        return [{"error": f"No observations found for {symbol}"}]

    return observations