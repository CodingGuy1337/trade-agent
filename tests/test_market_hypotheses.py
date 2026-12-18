from datetime import datetime, timedelta, timezone

import pytest
from sqlalchemy import create_engine, event, select
from sqlalchemy.orm import sessionmaker
from sqlalchemy.pool import StaticPool

from src.storage import hypotheses
from src.storage.models import Base, MarketBar, MarketHypothesis, MarketObservation


REFERENCE_TIME = datetime(2026, 1, 1, 10, tzinfo=timezone.utc)


@pytest.fixture
def isolated_database(monkeypatch):
    engine = create_engine(
        "sqlite://",
        connect_args={"check_same_thread": False},
        poolclass=StaticPool,
    )

    @event.listens_for(engine, "connect")
    def enable_foreign_keys(connection, _record):
        cursor = connection.cursor()
        cursor.execute("PRAGMA foreign_keys = ON")
        cursor.close()

    Base.metadata.create_all(engine)
    test_sessions = sessionmaker(
        bind=engine,
        autoflush=False,
        expire_on_commit=False,
    )
    monkeypatch.setattr(hypotheses, "SessionLocal", test_sessions)
    yield test_sessions
    engine.dispose()


def create_hypothesis(**overrides):
    values = {
        "symbol": "BTC/USD",
        "timeframe": "1Hour",
        "hypothesis": "Price will rise over the next two candles.",
        "predicted_direction": "bullish",
        "predicted_return": 0.03,
        "confidence": 0.7,
        "horizon_periods": 2,
        "reference_price": 100.0,
        "reference_timestamp": REFERENCE_TIME,
        "supporting_state": {"trend": {"classification": "bullish"}},
        "invalidation_conditions": ["Price closes below 95."],
    }
    values.update(overrides)
    return hypotheses.save_market_hypothesis(**values)


def add_bar(test_sessions, timestamp, close):
    with test_sessions.begin() as session:
        session.add(
            MarketBar(
                symbol="BTC/USD",
                timeframe="1Hour",
                timestamp=timestamp.isoformat(),
                open=close,
                high=close,
                low=close,
                close=close,
                volume=1.0,
            )
        )


def test_create_valid_hypothesis(isolated_database):
    created = create_hypothesis()

    assert created["id"] > 0
    assert created["status"] == "pending"
    assert created["supporting_state"]["trend"]["classification"] == "bullish"
    assert created["reference_timestamp"] == REFERENCE_TIME.isoformat()


def test_reject_invalid_confidence(isolated_database):
    with pytest.raises(ValueError, match="confidence"):
        create_hypothesis(confidence=1.1)


def test_reject_invalid_direction(isolated_database):
    with pytest.raises(ValueError, match="predicted_direction"):
        create_hypothesis(predicted_direction="sideways")


def test_retrieve_pending_and_by_id(isolated_database):
    created = create_hypothesis()

    assert [item["id"] for item in hypotheses.get_pending_market_hypotheses()] == [
        created["id"]
    ]
    assert hypotheses.get_market_hypothesis(created["id"])["id"] == created["id"]
    assert hypotheses.get_market_hypothesis(987654) is None


def test_calculates_realized_return_and_prediction_error(isolated_database):
    created = create_hypothesis()
    add_bar(
        isolated_database,
        REFERENCE_TIME + timedelta(hours=2),
        110.0,
    )

    evaluated = hypotheses.evaluate_market_hypothesis(
        created["id"],
        now=REFERENCE_TIME + timedelta(hours=3),
    )

    assert evaluated["actual_price"] == 110.0
    assert evaluated["actual_return"] == pytest.approx(0.1)
    assert evaluated["prediction_error"] == pytest.approx(0.07)
    assert evaluated["status"] == "evaluated"
    assert evaluated["actual_direction"] == "bullish"
    assert evaluated["direction_correct"] is True


def test_does_not_evaluate_before_target_candle_closes(isolated_database):
    created = create_hypothesis()
    add_bar(
        isolated_database,
        REFERENCE_TIME + timedelta(hours=2),
        110.0,
    )

    result = hypotheses.evaluate_market_hypothesis(
        created["id"],
        now=REFERENCE_TIME + timedelta(hours=2, minutes=30),
    )

    assert result["status"] == "pending"
    assert hypotheses.get_market_hypothesis(created["id"])["status"] == "pending"


def test_does_not_evaluate_against_incomplete_target_candle(isolated_database):
    created = create_hypothesis()
    target_time = REFERENCE_TIME + timedelta(hours=2)
    add_bar(isolated_database, target_time, 110.0)

    result = hypotheses.evaluate_market_hypothesis(
        created["id"],
        now=target_time + timedelta(minutes=30),
    )

    assert result["status"] == "pending"
    assert "not fully elapsed" in result["evaluation_notes"]


def test_missing_historical_data_does_not_fabricate_outcome(isolated_database):
    created = create_hypothesis()

    result = hypotheses.evaluate_market_hypothesis(
        created["id"],
        now=REFERENCE_TIME + timedelta(hours=3),
    )

    assert result["status"] == "pending"
    assert result["actual_price"] is None
    assert result["actual_return"] is None


def test_expires_when_target_candle_is_missing_but_later_data_exists(
    isolated_database,
):
    created = create_hypothesis()
    add_bar(
        isolated_database,
        REFERENCE_TIME + timedelta(hours=4),
        112.0,
    )

    result = hypotheses.evaluate_market_hypothesis(
        created["id"],
        now=REFERENCE_TIME + timedelta(hours=5),
    )

    assert result["status"] == "expired"
    assert result["actual_price"] is None
    assert "target candle is missing" in result["evaluation_notes"]


def test_duplicate_evaluation_preserves_original_outcome(isolated_database):
    created = create_hypothesis()
    add_bar(
        isolated_database,
        REFERENCE_TIME + timedelta(hours=2),
        110.0,
    )
    evaluation_time = REFERENCE_TIME + timedelta(hours=3)

    first = hypotheses.evaluate_market_hypothesis(
        created["id"],
        now=evaluation_time,
    )
    second = hypotheses.evaluate_market_hypothesis(
        created["id"],
        now=evaluation_time + timedelta(hours=1),
    )

    assert second["actual_price"] == first["actual_price"]
    assert second["actual_return"] == first["actual_return"]
    assert second["evaluated_at"] == first["evaluated_at"]
    assert len(hypotheses.get_evaluated_market_hypotheses()) == 1


def test_preserves_existing_database_records(isolated_database):
    with isolated_database.begin() as session:
        session.add(
            MarketObservation(
                symbol="BTC/USD",
                observed_at=REFERENCE_TIME.isoformat(),
                collected_at=REFERENCE_TIME.isoformat(),
                bid=99.0,
                ask=101.0,
                midpoint=100.0,
                spread=2.0,
            )
        )

    create_hypothesis()

    with isolated_database() as session:
        observations = session.execute(select(MarketObservation)).scalars().all()
        saved = session.execute(select(MarketHypothesis)).scalars().all()

    assert len(observations) == 1
    assert len(saved) == 1
