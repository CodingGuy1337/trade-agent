from datetime import datetime, timedelta, timezone
from types import SimpleNamespace

import pytest
from alpaca.data.historical import CryptoHistoricalDataClient
from alpaca.data.requests import CryptoBarsRequest
from alpaca.data.timeframe import TimeFrame, TimeFrameUnit
from sqlalchemy import create_engine, select
from sqlalchemy.orm import sessionmaker
from sqlalchemy.pool import StaticPool

from src.agent import main as agent_main
from src.market import backfill, ingestion
from src.market.alpaca_client import validate_market_data_config
from src.market import state_estimator
from src.storage import database
from src.storage.models import Base, MarketBar, MarketObservation


FIXED_NOW = datetime(2026, 12, 19, 12, 34, 30, tzinfo=timezone.utc)


@pytest.fixture
def isolated_database(monkeypatch, tmp_path):
    engine = create_engine(
        "sqlite://",
        connect_args={"check_same_thread": False},
        poolclass=StaticPool,
    )
    Base.metadata.create_all(engine)
    test_sessions = sessionmaker(
        bind=engine,
        autoflush=False,
        expire_on_commit=False,
    )
    monkeypatch.setattr(database, "SessionLocal", test_sessions)
    monkeypatch.setattr(database, "DB_PATH", tmp_path / "isolated.db")
    yield test_sessions
    engine.dispose()


def fake_bar(timestamp, close=100.0, **overrides):
    values = {
        "timestamp": timestamp,
        "open": close,
        "high": close,
        "low": close,
        "close": close,
        "volume": 2.0,
        "trade_count": 3,
        "vwap": close,
    }
    values.update(overrides)
    return SimpleNamespace(**values)


class FakeBarsClient:
    def __init__(self, bars=None, error=None):
        self.bars = list(bars or [])
        self.error = error
        self.requests = []

    def get_crypto_bars(self, request):
        self.requests.append(request)
        if self.error is not None:
            error = self.error
            self.error = None
            raise error
        return SimpleNamespace(data={"BTC/USD": self.bars})


def insert_bar(test_sessions, timestamp, close=100.0, timeframe="1Min"):
    with test_sessions.begin() as session:
        session.add(
            MarketBar(
                symbol="BTC/USD",
                timeframe=timeframe,
                timestamp=timestamp.isoformat(),
                open=close,
                high=close,
                low=close,
                close=close,
                volume=2.0,
            )
        )


def single_minute_config():
    return backfill.TIMEFRAMES[0]


def test_empty_database_uses_initial_history_window(isolated_database):
    client = FakeBarsClient(
        [fake_bar(datetime(2026, 12, 19, 12, 33, tzinfo=timezone.utc))]
    )

    result = backfill.backfill_timeframe(
        client,
        single_minute_config(),
        now=FIXED_NOW,
        history_days=2,
    )

    assert result["inserted"] == 1
    assert len(client.requests) == 1
    request = client.requests[0]
    assert request.start == datetime(2026, 12, 17, 12, 34)
    assert request.end == datetime(2026, 12, 19, 12, 34)


def test_up_to_date_database_skips_api_request(isolated_database):
    insert_bar(
        isolated_database,
        datetime(2026, 12, 19, 12, 33, tzinfo=timezone.utc),
    )
    client = FakeBarsClient()

    result = backfill.backfill_timeframe(
        client,
        single_minute_config(),
        now=FIXED_NOW,
    )

    assert not client.requests
    assert result["received"] == 0


def test_missing_newer_candles_are_fetched_from_overlapped_boundary(
    isolated_database,
):
    insert_bar(
        isolated_database,
        datetime(2026, 12, 19, 12, 30, tzinfo=timezone.utc),
    )
    client = FakeBarsClient(
        [
            fake_bar(
                datetime(2026, 12, 19, 12, 30, tzinfo=timezone.utc)
                + timedelta(minutes=minute_offset)
            )
            for minute_offset in (-1, 0, 1, 2, 3)
        ]
    )

    result = backfill.backfill_timeframe(
        client,
        single_minute_config(),
        now=FIXED_NOW,
    )

    assert client.requests[0].start == datetime(2026, 12, 19, 12, 29)
    assert result["inserted"] == 4
    assert result["updated"] == 1


def test_boundary_recovery_is_idempotent_and_updates_completed_bars(
    isolated_database,
):
    existing_timestamp = datetime(2026, 12, 19, 12, 32, tzinfo=timezone.utc)
    insert_bar(isolated_database, existing_timestamp, close=100.0)
    bars = [
        fake_bar(existing_timestamp, close=101.0),
        fake_bar(datetime(2026, 12, 19, 12, 33, tzinfo=timezone.utc)),
    ]

    first = backfill.backfill_timeframe(
        FakeBarsClient(bars),
        single_minute_config(),
        now=FIXED_NOW,
    )
    second = backfill.backfill_timeframe(
        FakeBarsClient(bars),
        single_minute_config(),
        now=FIXED_NOW,
    )

    with isolated_database() as session:
        records = session.execute(
            select(MarketBar).where(
                MarketBar.symbol == "BTC/USD",
                MarketBar.timeframe == "1Min",
            ).order_by(MarketBar.timestamp)
        ).scalars().all()
    assert first["updated"] == 1
    assert first["inserted"] == 1
    assert second["updated"] == 0
    assert second["inserted"] == 0
    assert len(records) == 2
    assert records[0].close == 101.0


def test_empty_api_response_is_valid_and_does_not_create_records(
    isolated_database,
):
    client = FakeBarsClient()

    result = backfill.backfill_timeframe(
        client,
        single_minute_config(),
        now=FIXED_NOW,
        history_days=1,
    )

    assert result["received"] == 0
    assert result["inserted"] == 0
    with isolated_database() as session:
        assert session.execute(select(MarketBar)).scalars().all() == []


def test_incomplete_candles_are_not_persisted(isolated_database):
    client = FakeBarsClient(
        [
            fake_bar(datetime(2026, 12, 19, 12, 33, tzinfo=timezone.utc)),
            fake_bar(datetime(2026, 12, 19, 12, 33, 45, tzinfo=timezone.utc)),
            fake_bar(datetime(2026, 12, 19, 12, 34, tzinfo=timezone.utc)),
        ]
    )

    result = backfill.backfill_timeframe(
        client,
        single_minute_config(),
        now=FIXED_NOW,
        history_days=1,
    )

    assert result["incomplete"] == 1
    assert result["inserted"] == 1
    with isolated_database() as session:
        saved = session.execute(select(MarketBar)).scalars().all()
    assert [bar.timestamp for bar in saved] == [
        "2026-12-19T12:33:00+00:00"
    ]


def test_temporary_api_failure_is_retried(isolated_database, monkeypatch):
    sleeps = []
    monkeypatch.setattr(backfill.time, "sleep", sleeps.append)
    client = FakeBarsClient(
        [fake_bar(datetime(2026, 12, 19, 12, 33, tzinfo=timezone.utc))],
    )
    calls = 0
    original = client.get_crypto_bars

    def fail_twice(request):
        nonlocal calls
        calls += 1
        if calls < 3:
            raise RuntimeError("temporary API failure")
        return original(request)

    client.get_crypto_bars = fail_twice
    result = backfill.backfill_timeframe(
        client,
        single_minute_config(),
        now=FIXED_NOW,
        history_days=1,
    )

    assert result["inserted"] == 1
    assert calls == 3
    assert sleeps == [1.0, 2.0]


def test_rate_limit_retry_after_is_respected():
    error = RuntimeError("rate limited")
    error.response = SimpleNamespace(headers={"Retry-After": "9"})

    assert backfill._retry_delay(error, attempt=0) == 9.0


def test_concurrent_backfills_only_fetch_once(isolated_database, monkeypatch):
    from concurrent.futures import ThreadPoolExecutor

    monkeypatch.setattr(backfill, "SYMBOLS", ("BTC/USD",))
    monkeypatch.setattr(backfill, "TIMEFRAMES", (single_minute_config(),))
    client = FakeBarsClient(
        [fake_bar(datetime(2026, 12, 19, 12, 33, tzinfo=timezone.utc))]
    )

    with ThreadPoolExecutor(max_workers=2) as executor:
        futures = [
            executor.submit(
                backfill.run_backfill,
                client,
                now=FIXED_NOW,
                history_days=1,
            )
            for _ in range(2)
        ]
        results = [future.result() for future in futures]

    assert len(client.requests) == 1
    assert sum(
        result["BTC/USD:1Min"]["inserted"]
        for result in results
    ) == 1


def test_alpaca_sdk_paginates_bar_responses_without_network(monkeypatch):
    client = CryptoHistoricalDataClient(api_key="test", secret_key="test")
    responses = iter(
        [
            {
                "bars": {
                    "BTC/USD": [
                        {
                            "t": "2026-12-19T12:31:00Z",
                            "o": 100,
                            "h": 101,
                            "l": 99,
                            "c": 100,
                            "v": 2,
                            "n": 1,
                            "vw": 100,
                        }
                    ]
                },
                "next_page_token": "page-2",
            },
            {
                "bars": {
                    "BTC/USD": [
                        {
                            "t": "2026-12-19T12:32:00Z",
                            "o": 100,
                            "h": 101,
                            "l": 99,
                            "c": 101,
                            "v": 3,
                            "n": 2,
                            "vw": 100.5,
                        }
                    ]
                },
                "next_page_token": None,
            },
        ]
    )
    query_tokens = []

    def fake_get(path, data=None, **_kwargs):
        query_tokens.append(data.get("page_token"))
        return next(responses)

    monkeypatch.setattr(client, "get", fake_get)
    request = CryptoBarsRequest(
        symbol_or_symbols=["BTC/USD"],
        timeframe=TimeFrame(1, TimeFrameUnit.Minute),
        start=datetime(2026, 12, 19, 12, 30, tzinfo=timezone.utc),
        end=datetime(2026, 12, 19, 12, 34, tzinfo=timezone.utc),
        limit=10,
    )

    result = client.get_crypto_bars(request)

    assert len(result.data["BTC/USD"]) == 2
    assert query_tokens == [None, "page-2"]


def test_quote_ingestion_stays_separate_from_traded_bars(
    isolated_database,
    monkeypatch,
):
    monkeypatch.setattr(ingestion, "run_backfill", lambda _client: {"bars": {}})
    monkeypatch.setattr(
        ingestion,
        "get_btc_quote",
        lambda _client: {
            "symbol": "BTC/USD",
            "bid": 99.0,
            "ask": 101.0,
            "midpoint": 100.0,
            "timestamp": FIXED_NOW.isoformat(),
        },
    )

    result = ingestion.ingest_market_data(client=object())

    with isolated_database() as session:
        quotes = session.execute(select(MarketObservation)).scalars().all()
        bars = session.execute(select(MarketBar)).scalars().all()
    assert result["quote_status"] == "saved"
    assert len(quotes) == 1
    assert quotes[0].midpoint == 100.0
    assert bars == []


def test_agent_ingests_at_startup_and_before_following_cycles(monkeypatch):
    calls = []
    monkeypatch.setattr(agent_main, "initialize_database", lambda: calls.append("db"))
    monkeypatch.setattr(
        agent_main,
        "get_ingestion_interval_seconds",
        lambda: 60,
    )
    monkeypatch.setattr(agent_main, "create_client", lambda: calls.append("client") or object())
    monkeypatch.setattr(
        agent_main,
        "ingest_market_data",
        lambda _client: calls.append("ingest"),
    )
    monkeypatch.setattr(
        agent_main,
        "run_agent_cycle",
        lambda **_kwargs: calls.append("cycle"),
    )
    monkeypatch.setattr(agent_main.time, "sleep", lambda _seconds: calls.append("sleep"))

    agent_main.run_agent(max_cycles=2)

    assert calls == [
        "db",
        "client",
        "ingest",
        "cycle",
        "sleep",
        "ingest",
        "cycle",
    ]


def test_startup_backfill_failure_prevents_first_agent_cycle(monkeypatch):
    calls = []
    monkeypatch.setattr(agent_main, "initialize_database", lambda: calls.append("db"))
    monkeypatch.setattr(agent_main, "get_ingestion_interval_seconds", lambda: 60)
    monkeypatch.setattr(agent_main, "create_client", lambda: object())

    def fail_ingestion(_client):
        calls.append("ingest")
        raise RuntimeError("Alpaca is unavailable")

    monkeypatch.setattr(agent_main, "ingest_market_data", fail_ingestion)
    monkeypatch.setattr(
        agent_main,
        "run_agent_cycle",
        lambda **_kwargs: calls.append("cycle"),
    )

    with pytest.raises(RuntimeError, match="Alpaca is unavailable"):
        agent_main.run_agent(max_cycles=1)

    assert calls == ["db", "ingest"]


def test_runtime_ingestion_retries_before_next_reasoning_cycle(monkeypatch):
    calls = []
    ingestion_attempts = 0
    monkeypatch.setattr(agent_main, "initialize_database", lambda: None)
    monkeypatch.setattr(agent_main, "get_ingestion_interval_seconds", lambda: 5)
    monkeypatch.setattr(agent_main, "create_client", lambda: object())

    def ingest(_client):
        nonlocal ingestion_attempts
        ingestion_attempts += 1
        calls.append("ingest")
        if ingestion_attempts == 2:
            raise RuntimeError("temporary Alpaca outage")

    monkeypatch.setattr(agent_main, "ingest_market_data", ingest)
    monkeypatch.setattr(
        agent_main,
        "run_agent_cycle",
        lambda **_kwargs: calls.append("cycle"),
    )
    monkeypatch.setattr(agent_main.time, "sleep", lambda _seconds: calls.append("sleep"))

    agent_main.run_agent(max_cycles=2)

    assert calls == [
        "ingest",
        "cycle",
        "sleep",
        "ingest",
        "sleep",
        "ingest",
        "cycle",
    ]


def test_agent_cycle_evaluates_forecasts_before_experience_and_reasoning(
    monkeypatch,
):
    events = []
    monkeypatch.setattr(
        agent_main,
        "start_cycle",
        lambda: events.append("cycle_started") or 1,
    )
    monkeypatch.setattr(
        agent_main,
        "finish_cycle",
        lambda _cycle_id, status: events.append(f"cycle_{status}"),
    )
    monkeypatch.setattr(
        agent_main,
        "evaluate_pending_market_hypotheses",
        lambda symbol, limit: events.append(("evaluate", symbol, limit)),
    )
    monkeypatch.setattr(
        agent_main,
        "retrieve_learning_context",
        lambda symbol: events.append(("experience", symbol)) or {"status": "ok"},
    )
    monkeypatch.setattr(agent_main, "get_decisions_for_cycle", lambda *_args, **_kwargs: [])
    monkeypatch.setattr(agent_main, "create_model", lambda: object())
    monkeypatch.setattr(agent_main, "EventLogger", lambda _cycle_id: object())

    class FakeAgent:
        def __init__(self, **_kwargs):
            pass

        def __call__(self, _prompt):
            events.append("reason")
            return "complete"

    monkeypatch.setattr(agent_main, "Agent", FakeAgent)

    assert agent_main.run_agent_cycle() == "complete"
    assert events.index(("evaluate", "BTC/USD", None)) < events.index(
        ("experience", "BTC/USD")
    )
    assert events.index(("experience", "BTC/USD")) < events.index("reason")


def test_market_data_configuration_requires_both_credentials(monkeypatch):
    monkeypatch.delenv("ALPACA_API_KEY", raising=False)
    monkeypatch.delenv("ALPACA_SECRET_KEY", raising=False)

    with pytest.raises(RuntimeError, match="ALPACA_API_KEY"):
        validate_market_data_config()


def test_state_estimator_excludes_current_incomplete_bar(
    isolated_database,
    monkeypatch,
):
    now = datetime.now(timezone.utc)
    latest_completed = now.replace(minute=0, second=0, microsecond=0) - timedelta(
        hours=1
    )
    first_timestamp = latest_completed - timedelta(hours=50)
    with isolated_database.begin() as session:
        for offset in range(51):
            timestamp = first_timestamp + timedelta(hours=offset)
            session.add(
                MarketBar(
                    symbol="BTC/USD",
                    timeframe="1Hour",
                    timestamp=timestamp.isoformat(),
                    open=100.0 + offset,
                    high=101.0 + offset,
                    low=99.0 + offset,
                    close=100.0 + offset,
                    volume=1.0,
                )
            )
        current_start = latest_completed + timedelta(hours=1)
        session.add(
            MarketBar(
                symbol="BTC/USD",
                timeframe="1Hour",
                timestamp=current_start.isoformat(),
                open=200.0,
                high=201.0,
                low=199.0,
                close=200.0,
                volume=1.0,
            )
        )
    monkeypatch.setattr(state_estimator, "SessionLocal", isolated_database)

    state = state_estimator.get_market_state()

    assert state["status"] == "success"
    assert state["timestamp"] == latest_completed.isoformat()
    assert state["candles_used"] == 51


def test_ingestion_interval_is_configurable_and_validated(monkeypatch):
    monkeypatch.setenv("TRADE_AGENT_INGESTION_INTERVAL_SECONDS", "45")
    assert ingestion.get_ingestion_interval_seconds() == 45

    monkeypatch.setenv("TRADE_AGENT_INGESTION_INTERVAL_SECONDS", "0")
    with pytest.raises(ValueError, match="must be positive"):
        ingestion.get_ingestion_interval_seconds()
