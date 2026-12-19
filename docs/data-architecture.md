# Market data lifecycle

Start TradeAgent with:

```bash
.venv/bin/python -m src.agent.main
```

The application validates `ALPACA_API_KEY` and `ALPACA_SECRET_KEY`, then
incrementally backfills completed Alpaca OHLCV bars before its first reasoning
cycle. After each reasoning cycle it waits for
`TRADE_AGENT_INGESTION_INTERVAL_SECONDS` (default: 300 seconds), ingests again,
and only then starts the next cycle. If startup ingestion fails, startup fails;
if a later ingestion fails, the agent logs the error and retries before
reasoning again. `TRADE_AGENT_HISTORY_DAYS` configures the initial history
window (default: 1200 days).

For each configured symbol and timeframe, a new database starts at the
configured history-window boundary. Existing databases resume from the latest
completed candle, requesting a one-candle overlap to recover the boundary.
Unique `(symbol, timeframe, timestamp)` keys make writes idempotent. Alpaca's
bar client handles pagination; transient request failures are retried up to
three times. Incomplete candles are discarded.

`MarketBar` stores actual Alpaca OHLCV. `MarketObservation` stores a single
latest bid/ask quote per ingestion cycle for quote/spread analysis. Quote
observations are not converted into traded volume or used as market bars.
Quote-derived `QuoteCandle` data is not part of the ingestion lifecycle.

The agent runtime owns the sequential ingestion/reasoning loop and exits
cleanly on Ctrl+C.

## Decision records and paper execution

The agent may persist a decision proposal separately from its market
hypotheses. BUY/SELL proposals are validated against a fresh quote, a
broker-reported paper-account snapshot, open orders, and deterministic risk
limits. Missing portfolio state, stale quotes, unresolved local orders, or
unvalued open buy orders block order approval. HOLD and REJECT do not create
broker orders.

Paper-account integration uses the dedicated `ALPACA_PAPER_API_KEY` and
`ALPACA_PAPER_SECRET_KEY` environment variables. When those variables are
present, TradeAgent verifies the paper account and captures portfolio
snapshots; an enabled execution switch also requires these credentials.
Order submission is disabled unless
`TRADE_AGENT_PAPER_EXECUTION_ENABLED=true` is explicitly set. The trading
client is pinned to Alpaca's paper endpoint; live trading endpoints are
rejected. Do not configure production/live credentials for this feature.

Default risk limits are 0.01 units per order, $100 order notional, $250 total
portfolio exposure, 25% of equity per instrument, and a 600-second maximum
quote age. They can be changed with `TRADE_AGENT_RISK_MAX_POSITION_QUANTITY`,
`TRADE_AGENT_RISK_MAX_ORDER_NOTIONAL_USD`,
`TRADE_AGENT_RISK_MAX_PORTFOLIO_EXPOSURE_USD`,
`TRADE_AGENT_RISK_MAX_INSTRUMENT_ALLOCATION`, and
`TRADE_AGENT_RISK_MAX_MARKET_DATA_AGE_SECONDS`. Limits are deterministic
guardrails, not a guarantee against loss.

Order intent is stored locally before submission with a deterministic client
order ID. If submission times out or reconciliation is inconclusive, the
order is marked `submission_unknown` and is never automatically resubmitted.
Broker order status and incremental fill quantities are persisted for later
reconciliation. Proposals and evaluated forecasts are experimental records;
they do not imply that the agent learns or improves automatically.

The additive decisions migration is not applied automatically. After backing
up the database and reviewing the Alembic plan, apply it with:

```bash
.venv/bin/alembic upgrade head
```

Isolated tests can be run without Alpaca credentials or network access:

```bash
.venv/bin/python -m pytest
```