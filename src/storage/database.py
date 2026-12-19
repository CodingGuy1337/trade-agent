import json
import sqlite3
from pathlib import Path
from datetime import datetime, timedelta, timezone

from sqlalchemy import (
    create_engine,
    event,
    select,
    func,
    update,
    insert,
    text,
    desc,
)
from sqlalchemy.dialects.sqlite import insert as sqlite_insert
from sqlalchemy.engine import URL
from sqlalchemy.orm import sessionmaker

from src.storage.models import (
    MarketObservation,
    AgentCycle,
    AgentEvent,
    MarketBar,
)


# --------------------------------------------------
# DATABASE CONFIGURATION
# --------------------------------------------------

PROJECT_ROOT = Path(__file__).resolve().parents[2]
DB_PATH = PROJECT_ROOT / "data" / "tradeagent.db"

DB_PATH.parent.mkdir(parents=True, exist_ok=True)

engine = create_engine(
    URL.create(
        "sqlite",
        database=str(DB_PATH),
    ),
    connect_args={"check_same_thread": False},
)

SessionLocal = sessionmaker(
    bind=engine,
    autoflush=False,
    expire_on_commit=False,
)


@event.listens_for(engine, "connect")
def enable_foreign_keys(dbapi_connection, connection_record):
    cursor = dbapi_connection.cursor()
    cursor.execute("PRAGMA foreign_keys = ON")
    cursor.close()


# --------------------------------------------------
# LEGACY SQLITE CONNECTION
# --------------------------------------------------

# Temporarily retained for other modules that still
# use raw SQLite connections.

def get_connection():
    connection = sqlite3.connect(DB_PATH)
    connection.execute("PRAGMA foreign_keys = ON")
    return connection


# --------------------------------------------------
# DATABASE INITIALIZATION
# --------------------------------------------------

def initialize_database():
    """
    Verify that the existing database is accessible.

    Schema changes are managed through Alembic.
    This function intentionally does not create tables.
    """
    DB_PATH.parent.mkdir(parents=True, exist_ok=True)

    with engine.connect() as connection:
        connection.execute(text("SELECT 1"))


# --------------------------------------------------
# AGENT CYCLES
# --------------------------------------------------

def start_cycle():
    with SessionLocal.begin() as session:
        cycle = AgentCycle(
            started_at=datetime.now(timezone.utc).isoformat(),
            status="running",
        )

        session.add(cycle)
        session.flush()

        cycle_id = cycle.id

    return cycle_id


def finish_cycle(cycle_id, status):
    if status not in ("completed", "failed"):
        raise ValueError(
            "status must be 'completed' or 'failed'"
        )

    with SessionLocal.begin() as session:
        result = session.execute(
            update(AgentCycle)
            .where(
                AgentCycle.id == cycle_id,
                AgentCycle.status == "running",
            )
            .values(
                completed_at=datetime.now(timezone.utc).isoformat(),
                status=status,
            )
        )

        if result.rowcount == 0:
            raise ValueError(
                f"Cycle {cycle_id} does not exist or is not running"
            )


# --------------------------------------------------
# AGENT EVENT LOGGING
# --------------------------------------------------

def record_event(cycle_id, event_type, payload):
    if not isinstance(payload, dict):
        raise TypeError("payload must be a dictionary")

    timestamp = datetime.now(timezone.utc).isoformat()

    # BEGIN IMMEDIATE serializes SQLite writers.
    # This protects sequence allocation from concurrent writes.
    with engine.connect() as connection:
        connection.exec_driver_sql("BEGIN IMMEDIATE")

        try:
            current_sequence = connection.execute(
                select(func.coalesce(func.max(AgentEvent.sequence), 0))
                .where(AgentEvent.cycle_id == cycle_id)
            ).scalar_one()

            next_sequence = current_sequence + 1

            connection.execute(
                insert(AgentEvent).values(
                    cycle_id=cycle_id,
                    sequence=next_sequence,
                    event_type=event_type,
                    timestamp=timestamp,
                    payload=json.dumps(payload),
                )
            )

            connection.commit()

        except Exception:
            connection.rollback()
            raise


# --------------------------------------------------
# MARKET OBSERVATIONS
# --------------------------------------------------

def save_observation(quote):
    bid = float(quote["bid"])
    ask = float(quote["ask"])

    observation = MarketObservation(
        symbol=quote["symbol"],
        observed_at=quote["timestamp"],
        collected_at=datetime.now(timezone.utc).isoformat(),
        bid=bid,
        ask=ask,
        midpoint=(bid + ask) / 2,
        spread=ask - bid,
    )

    with SessionLocal.begin() as session:
        session.add(observation)


def get_latest_observation(symbol):
    with SessionLocal() as session:
        observation = session.execute(
            select(MarketObservation)
            .where(MarketObservation.symbol == symbol)
            .order_by(
                MarketObservation.observed_at.desc(),
                MarketObservation.id.desc(),
            )
            .limit(1)
        ).scalar_one_or_none()

        if observation is None:
            return None

        return {
            "symbol": observation.symbol,
            "observed_at": observation.observed_at,
            "collected_at": observation.collected_at,
            "bid": observation.bid,
            "ask": observation.ask,
            "midpoint": observation.midpoint,
            "spread": observation.spread,
        }


def get_recent_observations(symbol, limit=10):
    if (
        not isinstance(limit, int)
        or isinstance(limit, bool)
        or limit <= 0
    ):
        raise ValueError("limit must be a positive integer")

    with SessionLocal() as session:
        observations = session.execute(
            select(MarketObservation)
            .where(MarketObservation.symbol == symbol)
            .order_by(
                MarketObservation.observed_at.desc(),
                MarketObservation.id.desc(),
            )
            .limit(limit)
        ).scalars().all()

        return [
            {
                "symbol": observation.symbol,
                "observed_at": observation.observed_at,
                "collected_at": observation.collected_at,
                "bid": observation.bid,
                "ask": observation.ask,
                "midpoint": observation.midpoint,
                "spread": observation.spread,
            }
            for observation in observations
        ]


def get_latest_completed_market_bar_timestamp(
    symbol: str,
    timeframe: str,
    interval: timedelta,
    now: datetime,
) -> datetime | None:
    """Return the newest stored candle whose timeframe has fully elapsed."""
    if now.tzinfo is None:
        raise ValueError("now must be timezone-aware")
    now = now.astimezone(timezone.utc)

    with SessionLocal() as session:
        timestamps = session.execute(
            select(MarketBar.timestamp)
            .where(
                MarketBar.symbol == symbol,
                MarketBar.timeframe == timeframe,
            )
            .order_by(desc(MarketBar.timestamp))
        ).scalars()

        for timestamp in timestamps:
            candle_time = datetime.fromisoformat(
                timestamp.replace("Z", "+00:00")
            )
            if candle_time.tzinfo is None:
                candle_time = candle_time.replace(tzinfo=timezone.utc)
            candle_time = candle_time.astimezone(timezone.utc)
            if candle_time + interval <= now:
                return candle_time

    return None


def upsert_market_bars(
    symbol: str,
    timeframe: str,
    bars: list[dict],
) -> dict[str, int]:
    """Upsert complete Alpaca bars and report inserted/updated row counts."""
    if not bars:
        return {"inserted": 0, "updated": 0}

    normalized_by_timestamp = {bar["timestamp"]: bar for bar in bars}
    values = [
        {
            "symbol": symbol,
            "timeframe": timeframe,
            **bar,
        }
        for bar in normalized_by_timestamp.values()
    ]
    inserted = 0
    updated = 0

    with SessionLocal.begin() as session:
        for offset in range(0, len(values), 400):
            batch = values[offset : offset + 400]
            timestamps = [bar["timestamp"] for bar in batch]
            existing_timestamps = set(
                session.execute(
                    select(MarketBar.timestamp).where(
                        MarketBar.symbol == symbol,
                        MarketBar.timeframe == timeframe,
                        MarketBar.timestamp.in_(timestamps),
                    )
                ).scalars()
            )

            statement = sqlite_insert(MarketBar).values(batch)
            session.execute(
                statement.on_conflict_do_update(
                    index_elements=["symbol", "timeframe", "timestamp"],
                    set_={
                        "open": statement.excluded.open,
                        "high": statement.excluded.high,
                        "low": statement.excluded.low,
                        "close": statement.excluded.close,
                        "volume": statement.excluded.volume,
                        "trade_count": statement.excluded.trade_count,
                        "vwap": statement.excluded.vwap,
                    },
                )
            )

            updated += len(existing_timestamps)
            inserted += len(batch) - len(existing_timestamps)

    return {"inserted": inserted, "updated": updated}
