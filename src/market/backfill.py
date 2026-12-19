import fcntl
import logging
import math
import os
import threading
import time
from contextlib import contextmanager
from datetime import datetime, timedelta, timezone
from typing import Any

from alpaca.data.historical import CryptoHistoricalDataClient
from alpaca.data.requests import CryptoBarsRequest
from alpaca.data.timeframe import TimeFrame, TimeFrameUnit

from src.market.alpaca_client import create_client
from src.storage import database


SYMBOLS = ("BTC/USD",)
HISTORY_DAYS = 1200
MAX_BARS_PER_REQUEST = 9000
OVERLAP_CANDLES = 1
RETRY_ATTEMPTS = 3
RETRY_BASE_SECONDS = 1.0
_BACKFILL_LOCK = threading.Lock()

TIMEFRAMES = (
    {
        "name": "1Min",
        "timeframe": TimeFrame(1, TimeFrameUnit.Minute),
        "seconds": 60,
    },
    {
        "name": "5Min",
        "timeframe": TimeFrame(5, TimeFrameUnit.Minute),
        "seconds": 300,
    },
    {
        "name": "15Min",
        "timeframe": TimeFrame(15, TimeFrameUnit.Minute),
        "seconds": 900,
    },
    {
        "name": "1Hour",
        "timeframe": TimeFrame(1, TimeFrameUnit.Hour),
        "seconds": 3600,
    },
    {
        "name": "1Day",
        "timeframe": TimeFrame(1, TimeFrameUnit.Day),
        "seconds": 86400,
    },
)

logging.basicConfig(
    level=logging.INFO,
    format="%(asctime)s | %(levelname)s | %(message)s",
)


def _utc_datetime(value: datetime) -> datetime:
    if value.tzinfo is None:
        raise ValueError("Backfill datetimes must be timezone-aware")
    return value.astimezone(timezone.utc)


def _floor_time(value: datetime, interval_seconds: int) -> datetime:
    epoch = int(_utc_datetime(value).timestamp())
    return datetime.fromtimestamp(
        epoch - epoch % interval_seconds,
        tz=timezone.utc,
    )


def _field(bar: Any, name: str) -> Any:
    if isinstance(bar, dict):
        return bar[name]
    return getattr(bar, name)


def _normalize_bar(symbol: str, timeframe: str, bar: Any) -> dict[str, Any]:
    timestamp = _field(bar, "timestamp")
    if isinstance(timestamp, str):
        timestamp = datetime.fromisoformat(timestamp.replace("Z", "+00:00"))
    if timestamp.tzinfo is None:
        timestamp = timestamp.replace(tzinfo=timezone.utc)
    timestamp = timestamp.astimezone(timezone.utc)

    values = {}
    for field_name in ("open", "high", "low", "close", "volume"):
        number = float(_field(bar, field_name))
        if not math.isfinite(number):
            raise ValueError(f"Alpaca returned a non-finite {field_name} value")
        values[field_name] = number

    trade_count = _field(bar, "trade_count") if (
        isinstance(bar, dict) and "trade_count" in bar
        or hasattr(bar, "trade_count")
    ) else None
    vwap = _field(bar, "vwap") if (
        isinstance(bar, dict) and "vwap" in bar
        or hasattr(bar, "vwap")
    ) else None
    return {
        "timestamp": timestamp.isoformat(),
        **values,
        "trade_count": int(trade_count) if trade_count is not None else None,
        "vwap": float(vwap) if vwap is not None else None,
    }


def _response_bars(response: Any, symbol: str) -> list[Any]:
    data = getattr(response, "data", response)
    if not isinstance(data, dict):
        raise TypeError("Alpaca bar response must contain a symbol-keyed mapping")
    bars = data.get(symbol, [])
    if bars is None:
        return []
    if not isinstance(bars, (list, tuple)):
        raise TypeError(f"Alpaca bars for {symbol} must be a sequence")
    return list(bars)


def _retry_delay(error: Exception, attempt: int) -> float:
    delay = RETRY_BASE_SECONDS * (2**attempt)
    response = getattr(error, "response", None)
    headers = getattr(response, "headers", {})
    retry_after = headers.get("Retry-After") if headers else None
    if retry_after is not None:
        try:
            delay = max(delay, float(retry_after))
        except (TypeError, ValueError):
            logging.warning("Ignoring invalid Retry-After value: %r", retry_after)
    return delay


def _is_retryable(error: Exception) -> bool:
    response = getattr(error, "response", None)
    status_code = getattr(error, "status_code", None)
    if status_code is None and response is not None:
        status_code = getattr(response, "status_code", None)
    if status_code is not None:
        try:
            status_code = int(status_code)
        except (TypeError, ValueError):
            return True
        return status_code in (408, 429) or 500 <= status_code < 600
    return not isinstance(error, (TypeError, ValueError, KeyError))


@contextmanager
def _exclusive_backfill_lock():
    lock_path = database.DB_PATH.with_name(".market-backfill.lock")
    lock_path.parent.mkdir(parents=True, exist_ok=True)
    with _BACKFILL_LOCK, lock_path.open("a") as lock_file:
        fcntl.flock(lock_file.fileno(), fcntl.LOCK_EX)
        try:
            yield
        finally:
            fcntl.flock(lock_file.fileno(), fcntl.LOCK_UN)


def _fetch_chunk(
    client: CryptoHistoricalDataClient,
    symbol: str,
    config: dict[str, Any],
    start: datetime,
    end: datetime,
) -> list[Any]:
    request = CryptoBarsRequest(
        symbol_or_symbols=[symbol],
        timeframe=config["timeframe"],
        start=start,
        end=end,
        limit=MAX_BARS_PER_REQUEST,
    )

    for attempt in range(RETRY_ATTEMPTS):
        try:
            response = client.get_crypto_bars(request)
            return _response_bars(response, symbol)
        except Exception as error:
            if not _is_retryable(error):
                logging.exception(
                    "Non-retryable Alpaca bar request failure for %s %s",
                    symbol,
                    config["name"],
                )
                raise
            if attempt + 1 == RETRY_ATTEMPTS:
                logging.exception(
                    "Alpaca bar request failed after %d attempts for %s %s [%s, %s)",
                    RETRY_ATTEMPTS,
                    symbol,
                    config["name"],
                    start.isoformat(),
                    end.isoformat(),
                )
                raise

            delay = _retry_delay(error, attempt)
            logging.exception(
                "Alpaca bar request failed for %s %s; retrying in %.1f seconds",
                symbol,
                config["name"],
                delay,
            )
            time.sleep(delay)

    raise RuntimeError("Unreachable retry state")


def backfill_timeframe(
    client: CryptoHistoricalDataClient,
    timeframe_config: dict[str, Any],
    *,
    symbol: str = "BTC/USD",
    now: datetime | None = None,
    history_days: int | None = None,
) -> dict[str, int]:
    """Fetch and persist only the missing completed bars for one timeframe."""
    now = _utc_datetime(now or datetime.now(timezone.utc))
    timeframe = timeframe_config["name"]
    interval = timedelta(seconds=timeframe_config["seconds"])
    interval_seconds = timeframe_config["seconds"]
    end_time = _floor_time(now, interval_seconds)
    if history_days is None:
        history_days = int(
            os.getenv("TRADE_AGENT_HISTORY_DAYS", str(HISTORY_DAYS))
        )
    if history_days <= 0:
        raise ValueError("TRADE_AGENT_HISTORY_DAYS must be positive")

    latest = database.get_latest_completed_market_bar_timestamp(
        symbol,
        timeframe,
        interval,
        now,
    )
    if latest is not None and latest + interval >= end_time:
        logging.info(
            "%s %s is current through %s; skipping Alpaca request",
            symbol,
            timeframe,
            latest.isoformat(),
        )
        return {"received": 0, "inserted": 0, "updated": 0, "incomplete": 0}

    if latest is None:
        requested_start = _floor_time(
            now - timedelta(days=history_days),
            interval_seconds,
        )
    else:
        requested_start = latest - interval * OVERLAP_CANDLES

    if requested_start >= end_time:
        return {"received": 0, "inserted": 0, "updated": 0, "incomplete": 0}

    logging.info(
        "Backfilling %s %s from %s to %s",
        symbol,
        timeframe,
        requested_start.isoformat(),
        end_time.isoformat(),
    )

    chunk_span = interval * MAX_BARS_PER_REQUEST
    current_start = requested_start
    totals = {"received": 0, "inserted": 0, "updated": 0, "incomplete": 0}
    previous_timestamp = latest

    while current_start < end_time:
        current_end = min(current_start + chunk_span, end_time)
        raw_bars = _fetch_chunk(
            client,
            symbol,
            timeframe_config,
            current_start,
            current_end,
        )
        totals["received"] += len(raw_bars)

        normalized = sorted(
            (
                _normalize_bar(symbol, timeframe, raw_bar)
                for raw_bar in raw_bars
            ),
            key=lambda bar: bar["timestamp"],
        )
        completed_bars = []
        for bar in normalized:
            bar_time = datetime.fromisoformat(bar["timestamp"])
            if not current_start <= bar_time < current_end:
                continue
            if bar_time + interval > now:
                totals["incomplete"] += 1
                continue
            if (
                previous_timestamp is not None
                and bar_time > previous_timestamp
                and bar_time - previous_timestamp > interval
            ):
                logging.warning(
                    "Potential %s %s data gap between %s and %s",
                    symbol,
                    timeframe,
                    previous_timestamp.isoformat(),
                    bar_time.isoformat(),
                )
            if previous_timestamp is None or bar_time > previous_timestamp:
                previous_timestamp = bar_time
            completed_bars.append(bar)

        saved = database.upsert_market_bars(symbol, timeframe, completed_bars)
        totals["inserted"] += saved["inserted"]
        totals["updated"] += saved["updated"]

        if not raw_bars:
            logging.info(
                "Alpaca returned no bars for %s %s [%s, %s)",
                symbol,
                timeframe,
                current_start.isoformat(),
                current_end.isoformat(),
            )

        current_start = current_end

    logging.info(
        "Backfill complete for %s %s: received=%d inserted=%d updated=%d "
        "incomplete_ignored=%d",
        symbol,
        timeframe,
        totals["received"],
        totals["inserted"],
        totals["updated"],
        totals["incomplete"],
    )
    return totals


def run_backfill(
    client: CryptoHistoricalDataClient | None = None,
    *,
    now: datetime | None = None,
    history_days: int | None = None,
) -> dict[str, dict[str, int]]:
    """Incrementally backfill all configured symbols and timeframes."""
    with _exclusive_backfill_lock():
        market_client = client or create_client()
        completed_at = _utc_datetime(now or datetime.now(timezone.utc))
        results = {}
        for symbol in SYMBOLS:
            for config in TIMEFRAMES:
                results[f"{symbol}:{config['name']}"] = backfill_timeframe(
                    market_client,
                    config,
                    symbol=symbol,
                    now=completed_at,
                    history_days=history_days,
                )
        return results


if __name__ == "__main__":
    run_backfill()
