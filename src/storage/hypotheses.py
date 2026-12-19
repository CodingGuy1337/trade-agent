import json
import math
import re
from datetime import datetime, timedelta, timezone
from typing import Any

from sqlalchemy import select

from src.storage.database import SessionLocal
from src.storage.models import MarketBar, MarketHypothesis


_DIRECTIONS = {"bullish", "bearish", "neutral"}
_TIMEFRAME_PATTERN = re.compile(r"^([1-9][0-9]*)(Min|Hour|Day)$")


def _utc_datetime(value: str | datetime, field_name: str) -> datetime:
    if isinstance(value, datetime):
        parsed = value
    elif isinstance(value, str):
        try:
            parsed = datetime.fromisoformat(value.replace("Z", "+00:00"))
        except ValueError as error:
            raise ValueError(f"{field_name} must be an ISO-8601 timestamp") from error
    else:
        raise TypeError(f"{field_name} must be a datetime or ISO-8601 string")

    if parsed.tzinfo is None:
        parsed = parsed.replace(tzinfo=timezone.utc)

    return parsed.astimezone(timezone.utc)


def _timeframe_duration(timeframe: str) -> timedelta:
    match = _TIMEFRAME_PATTERN.fullmatch(timeframe)
    if match is None:
        raise ValueError("timeframe must use a supported value such as 1Min or 1Hour")

    count = int(match.group(1))
    unit = match.group(2)
    seconds_per_unit = {"Min": 60, "Hour": 3600, "Day": 86400}[unit]
    return timedelta(seconds=count * seconds_per_unit)


def _positive_limit(limit: int) -> None:
    if not isinstance(limit, int) or isinstance(limit, bool) or limit <= 0:
        raise ValueError("limit must be a positive integer")


def _direction_for_return(actual_return: float, neutral_threshold: float) -> str:
    if actual_return > neutral_threshold:
        return "bullish"
    if actual_return < -neutral_threshold:
        return "bearish"
    return "neutral"


def _as_dict(
    hypothesis: MarketHypothesis,
    neutral_threshold: float = 0.001,
) -> dict[str, Any]:
    result = {
        "id": hypothesis.id,
        "symbol": hypothesis.symbol,
        "timeframe": hypothesis.timeframe,
        "created_at": hypothesis.created_at,
        "hypothesis": hypothesis.hypothesis,
        "predicted_direction": hypothesis.predicted_direction,
        "predicted_return": hypothesis.predicted_return,
        "confidence": hypothesis.confidence,
        "horizon_periods": hypothesis.horizon_periods,
        "reference_price": hypothesis.reference_price,
        "reference_timestamp": hypothesis.reference_timestamp,
        "supporting_state": hypothesis.supporting_state,
        "invalidation_conditions": hypothesis.invalidation_conditions,
        "status": hypothesis.status,
        "evaluated_at": hypothesis.evaluated_at,
        "actual_price": hypothesis.actual_price,
        "actual_return": hypothesis.actual_return,
        "prediction_error": hypothesis.prediction_error,
        "evaluation_notes": hypothesis.evaluation_notes,
    }

    if hypothesis.actual_return is not None:
        actual_direction = _direction_for_return(
            hypothesis.actual_return,
            neutral_threshold,
        )
        result["actual_direction"] = actual_direction
        result["direction_correct"] = (
            actual_direction == hypothesis.predicted_direction
        )

    return result


def save_market_hypothesis(
    *,
    symbol: str,
    timeframe: str,
    hypothesis: str,
    predicted_direction: str,
    predicted_return: float,
    confidence: float,
    horizon_periods: int,
    reference_price: float,
    reference_timestamp: str | datetime,
    supporting_state: dict[str, Any],
    invalidation_conditions: list[str],
    created_at: str | datetime | None = None,
) -> dict[str, Any]:
    """Validate and persist an immutable market prediction."""
    if not isinstance(symbol, str) or not symbol.strip():
        raise ValueError("symbol must be a non-empty string")
    if not isinstance(timeframe, str) or not timeframe.strip():
        raise ValueError("timeframe must be a non-empty string")
    _timeframe_duration(timeframe)
    if not isinstance(hypothesis, str) or not hypothesis.strip():
        raise ValueError("hypothesis must be a non-empty string")
    if (
        not isinstance(predicted_direction, str)
        or predicted_direction not in _DIRECTIONS
    ):
        raise ValueError("predicted_direction must be bullish, bearish, or neutral")
    if (
        not isinstance(predicted_return, (int, float))
        or isinstance(predicted_return, bool)
        or not math.isfinite(predicted_return)
    ):
        raise ValueError("predicted_return must be a finite number")
    if (
        not isinstance(confidence, (int, float))
        or isinstance(confidence, bool)
        or not math.isfinite(confidence)
        or not 0 <= confidence <= 1
    ):
        raise ValueError("confidence must be a finite number between 0 and 1")
    if (
        not isinstance(horizon_periods, int)
        or isinstance(horizon_periods, bool)
        or horizon_periods <= 0
    ):
        raise ValueError("horizon_periods must be a positive integer")
    if (
        not isinstance(reference_price, (int, float))
        or isinstance(reference_price, bool)
        or not math.isfinite(reference_price)
        or reference_price <= 0
    ):
        raise ValueError("reference_price must be a positive finite number")
    if not isinstance(supporting_state, dict):
        raise TypeError("supporting_state must be a dictionary")
    if not isinstance(invalidation_conditions, list) or any(
        not isinstance(condition, str) or not condition.strip()
        for condition in invalidation_conditions
    ):
        raise TypeError("invalidation_conditions must be a list of non-empty strings")
    try:
        json.dumps(supporting_state, allow_nan=False)
        json.dumps(invalidation_conditions, allow_nan=False)
    except (TypeError, ValueError) as error:
        raise ValueError(
            "Supporting state and invalidation conditions must be valid JSON"
        ) from error

    reference_time = _utc_datetime(reference_timestamp, "reference_timestamp")
    created_time = _utc_datetime(
        created_at if created_at is not None else datetime.now(timezone.utc),
        "created_at",
    )
    if reference_time > created_time:
        raise ValueError("reference_timestamp cannot be later than created_at")

    with SessionLocal.begin() as session:
        record = MarketHypothesis(
            symbol=symbol.strip(),
            timeframe=timeframe,
            created_at=created_time.isoformat(),
            hypothesis=hypothesis.strip(),
            predicted_direction=predicted_direction,
            predicted_return=float(predicted_return),
            confidence=float(confidence),
            horizon_periods=horizon_periods,
            reference_price=float(reference_price),
            reference_timestamp=reference_time.isoformat(),
            supporting_state=supporting_state,
            invalidation_conditions=invalidation_conditions,
            status="pending",
        )
        session.add(record)
        session.flush()
        result = _as_dict(record)

    return result


def get_pending_market_hypotheses(
    symbol: str | None = None,
) -> list[dict[str, Any]]:
    """Return pending hypotheses, optionally restricted to one symbol."""
    statement = (
        select(MarketHypothesis)
        .where(MarketHypothesis.status == "pending")
        .order_by(MarketHypothesis.created_at, MarketHypothesis.id)
    )
    if symbol is not None:
        statement = statement.where(MarketHypothesis.symbol == symbol)

    with SessionLocal() as session:
        records = session.execute(statement).scalars().all()
        return [_as_dict(record) for record in records]


def evaluate_pending_market_hypotheses(
    symbol: str | None = None,
    *,
    limit: int | None = 100,
    neutral_threshold: float = 0.001,
) -> list[dict[str, Any]]:
    """Evaluate pending forecasts whose target candles are complete."""
    if limit is not None:
        _positive_limit(limit)

    pending = get_pending_market_hypotheses(symbol)
    if limit is not None:
        pending = pending[:limit]

    return [
        evaluate_market_hypothesis(
            item["id"],
            neutral_threshold=neutral_threshold,
        )
        for item in pending
    ]


def get_market_hypothesis(hypothesis_id: int) -> dict[str, Any] | None:
    """Return a hypothesis by ID, or None when it does not exist."""
    if not isinstance(hypothesis_id, int) or isinstance(hypothesis_id, bool):
        raise TypeError("hypothesis_id must be an integer")

    with SessionLocal() as session:
        record = session.get(MarketHypothesis, hypothesis_id)
        return _as_dict(record) if record is not None else None


def get_evaluated_market_hypotheses(
    *,
    symbol: str | None = None,
    limit: int = 100,
    neutral_threshold: float = 0.001,
) -> list[dict[str, Any]]:
    """Return evaluated outcomes with reproducible direction classification."""
    _positive_limit(limit)
    if (
        not isinstance(neutral_threshold, (int, float))
        or isinstance(neutral_threshold, bool)
        or not math.isfinite(neutral_threshold)
        or neutral_threshold < 0
    ):
        raise ValueError("neutral_threshold must be a non-negative finite number")

    statement = (
        select(MarketHypothesis)
        .where(MarketHypothesis.status == "evaluated")
        .order_by(MarketHypothesis.evaluated_at.desc(), MarketHypothesis.id.desc())
        .limit(limit)
    )
    if symbol is not None:
        statement = statement.where(MarketHypothesis.symbol == symbol)

    with SessionLocal() as session:
        records = session.execute(statement).scalars().all()
        return [
            _as_dict(record, float(neutral_threshold))
            for record in records
        ]


def evaluate_market_hypothesis(
    hypothesis_id: int,
    *,
    now: str | datetime | None = None,
    neutral_threshold: float = 0.001,
) -> dict[str, Any]:
    """Evaluate one due hypothesis against its exact Nth later complete candle."""
    if not isinstance(hypothesis_id, int) or isinstance(hypothesis_id, bool):
        raise TypeError("hypothesis_id must be an integer")
    if (
        not isinstance(neutral_threshold, (int, float))
        or isinstance(neutral_threshold, bool)
        or not math.isfinite(neutral_threshold)
        or neutral_threshold < 0
    ):
        raise ValueError("neutral_threshold must be a non-negative finite number")
    evaluated_time = _utc_datetime(
        now if now is not None else datetime.now(timezone.utc),
        "now",
    )

    with SessionLocal.begin() as session:
        record = session.get(MarketHypothesis, hypothesis_id)
        if record is None:
            raise ValueError(f"Market hypothesis {hypothesis_id} does not exist")
        if record.status != "pending":
            return _as_dict(record, float(neutral_threshold))

        interval = _timeframe_duration(record.timeframe)
        reference_time = _utc_datetime(
            record.reference_timestamp,
            "reference_timestamp",
        )
        target_time = reference_time + interval * record.horizon_periods
        target_close_time = target_time + interval

        if evaluated_time < target_close_time:
            result = _as_dict(record, float(neutral_threshold))
            result["evaluation_notes"] = "The target candle has not fully elapsed."
            return result

        bars = session.execute(
            select(MarketBar)
            .where(
                MarketBar.symbol == record.symbol,
                MarketBar.timeframe == record.timeframe,
                MarketBar.timestamp >= reference_time.isoformat(),
            )
            .order_by(MarketBar.timestamp.asc())
        ).scalars().all()

        target_bar = None
        later_complete_bar_found = False
        for bar in bars:
            bar_time = _utc_datetime(bar.timestamp, "market bar timestamp")
            if bar_time == target_time:
                target_bar = bar
                break
            if (
                bar_time > target_time
                and bar_time + interval <= evaluated_time
            ):
                later_complete_bar_found = True

        if target_bar is None:
            if later_complete_bar_found:
                record.status = "expired"
                record.evaluated_at = evaluated_time.isoformat()
                record.evaluation_notes = (
                    "The target candle is missing and a later complete candle exists."
                )
                session.flush()
                return _as_dict(record, float(neutral_threshold))
            result = _as_dict(record, float(neutral_threshold))
            result["evaluation_notes"] = (
                "The target candle is not available; the hypothesis remains pending."
            )
            return result

        target_bar_time = _utc_datetime(
            target_bar.timestamp,
            "market bar timestamp",
        )
        if target_bar_time + interval > evaluated_time:
            result = _as_dict(record, float(neutral_threshold))
            result["evaluation_notes"] = "The target candle is incomplete."
            return result

        actual_price = float(target_bar.close)
        if not math.isfinite(actual_price) or actual_price <= 0:
            raise ValueError("Target candle close must be a positive finite number")

        actual_return = (actual_price / record.reference_price) - 1
        record.actual_price = actual_price
        record.actual_return = actual_return
        record.prediction_error = actual_return - record.predicted_return
        record.evaluated_at = evaluated_time.isoformat()
        record.status = "evaluated"
        record.evaluation_notes = None
        session.flush()
        return _as_dict(record, float(neutral_threshold))
