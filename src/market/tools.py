import re
from datetime import datetime, timedelta, timezone

from strands import tool

from src.storage.database import (
    get_latest_observation,
    get_recent_observations
)
from src.storage.hypotheses import (
    evaluate_market_hypothesis,
    get_evaluated_market_hypotheses,
    get_market_hypothesis,
    get_pending_market_hypotheses,
    save_market_hypothesis,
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

@tool
def get_market_analysis(
    symbol: str = "BTC/USD",
    observation_limit: int = 60
) -> dict:
    """
    Analyze recent market observations stored in SQLite.

    Returns numerical market metrics and a basic trend classification.
    """

    from src.market.analysis import analyze_market

    return analyze_market(symbol, observation_limit)

@tool
def get_market_state(symbol: str = "BTC/USD") -> dict:
    """
    Retrieve the current market state for a symbol.
    """
    from src.market.state_estimator import get_market_state as estimate_market_state

    return estimate_market_state(symbol)


@tool
def create_market_hypothesis(
    symbol: str,
    timeframe: str,
    hypothesis: str,
    predicted_direction: str,
    predicted_return: float,
    confidence: float,
    horizon_periods: int,
    invalidation_conditions: list[str],
) -> dict:
    """
    Create an evidence-based prediction, anchoring its reference data to the
    latest complete structured market state fetched by the tool. Express
    predicted_return as a decimal return (for example, 0.02 means 2%).
    """
    from src.market.state_estimator import get_market_state as estimate_market_state

    if not isinstance(symbol, str) or not symbol.strip():
        raise ValueError("symbol must be a non-empty string")
    if not isinstance(timeframe, str) or not timeframe.strip():
        raise ValueError("timeframe must be a non-empty string")

    match = re.fullmatch(r"([1-9][0-9]*)(Min|Hour|Day)", timeframe)
    if match is None:
        raise ValueError("timeframe must use a supported value such as 1Min or 1Hour")
    seconds_per_unit = {"Min": 60, "Hour": 3600, "Day": 86400}[match.group(2)]
    interval = timedelta(seconds=int(match.group(1)) * seconds_per_unit)

    state = estimate_market_state(symbol=symbol, timeframe=timeframe)
    if state.get("status") != "success":
        raise ValueError(
            f"Cannot create a hypothesis without sufficient market state: {state}"
        )

    timestamp = state.get("timestamp")
    if not isinstance(timestamp, str):
        raise ValueError("Market state does not contain a valid candle timestamp")
    try:
        reference_timestamp = datetime.fromisoformat(
            timestamp.replace("Z", "+00:00")
        )
    except ValueError as error:
        raise ValueError("Market state contains an invalid candle timestamp") from error
    if reference_timestamp.tzinfo is None:
        reference_timestamp = reference_timestamp.replace(tzinfo=timezone.utc)
    reference_timestamp = reference_timestamp.astimezone(timezone.utc)
    if reference_timestamp + interval > datetime.now(timezone.utc):
        raise ValueError(
            "The latest market candle is incomplete; wait for its close before "
            "creating a hypothesis."
        )

    reference_price = state["price"]["latest"]
    if not isinstance(reference_price, (int, float)):
        raise ValueError("Market state does not contain a numeric reference price")

    for existing in get_pending_market_hypotheses(symbol):
        if (
            existing["timeframe"] == timeframe
            and existing["reference_timestamp"] == reference_timestamp.isoformat()
            and existing["predicted_direction"] == predicted_direction
            and existing["horizon_periods"] == horizon_periods
            and isinstance(hypothesis, str)
            and existing["hypothesis"].strip().casefold()
            == hypothesis.strip().casefold()
        ):
            return {
                "created": False,
                "reason": "An equivalent pending hypothesis already exists.",
                "hypothesis": existing,
            }

    saved = save_market_hypothesis(
        symbol=symbol,
        timeframe=timeframe,
        hypothesis=hypothesis,
        predicted_direction=predicted_direction,
        predicted_return=predicted_return,
        confidence=confidence,
        horizon_periods=horizon_periods,
        reference_price=reference_price,
        reference_timestamp=reference_timestamp,
        supporting_state=state,
        invalidation_conditions=invalidation_conditions,
    )
    return {"created": True, "hypothesis": saved}


@tool
def list_pending_market_hypotheses(symbol: str | None = None) -> list[dict]:
    """List pending predictions, optionally filtered to a market symbol."""
    return get_pending_market_hypotheses(symbol)


@tool
def get_market_hypothesis_by_id(hypothesis_id: int) -> dict | None:
    """Retrieve a saved prediction and its evaluation fields by ID."""
    return get_market_hypothesis(hypothesis_id)


@tool
def evaluate_due_market_hypotheses(
    symbol: str | None = None,
    limit: int = 100,
    neutral_threshold: float = 0.001,
) -> list[dict]:
    """
    Evaluate due predictions only when the exact target candle is complete.
    """
    if not isinstance(limit, int) or isinstance(limit, bool) or limit <= 0:
        raise ValueError("limit must be a positive integer")

    pending = get_pending_market_hypotheses(symbol)[:limit]
    return [
        evaluate_market_hypothesis(
            item["id"],
            neutral_threshold=neutral_threshold,
        )
        for item in pending
    ]


@tool
def get_market_hypothesis_history(
    symbol: str | None = None,
    limit: int = 100,
    neutral_threshold: float = 0.001,
) -> list[dict]:
    """Retrieve evaluated predictions and outcomes for later analysis."""
    return get_evaluated_market_hypotheses(
        symbol=symbol,
        limit=limit,
        neutral_threshold=neutral_threshold,
    )