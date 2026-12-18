# G12 — Automated M1/M5 Paper Trading

## Implemented

- `scalp_paper` background job runs once per minute when `PAPER_TRADING_ENABLED=true` (default). It refreshes M1 bars each minute, M5 bars every five minutes, and M15/H1 context every fifteen minutes; failed refreshes preserve the old data, which the closed-bar freshness checks reject when stale.
- The job requires a connected MT5 read-only market-data gateway, a timestamped quote no more than 30 seconds old, dynamic XAUUSD symbol specifications, and an observed round-turn commission. It evaluates the existing deterministic closed-bar M1/M5 signal generator with M15/H1 trend filters. There is no MT5 order-send call in this pipeline.
- Candidate sizing goes through `execution.risk.evaluate_order`, using live symbol tick values, contract size, minimum/step/maximum volume, spread, and commission. The fixed policy caps risk at 0.25%, one position, five entries per day, 1% daily loss, 3% weekly loss, three consecutive losses, and 8% drawdown. Unknown broker data, stale feeds, oversized minimum volume, DB errors, or policy violations fail closed.
- Paper trades use the existing persistent `paper_trades` ledger and unique `(account_id, signal_key)` constraint. The signal key includes symbol, M1/M5 timeframe, closed-bar time, side, and strategy version. Existing PENDING/OPEN rows are replayed after restart from stored candles. Paper-only trailing is persisted and begins at estimated net +$0.50 with a $0.25 distance; its stop only moves favorably. Exit price, reason, costs, and realized P/L are written by the paper broker lifecycle.
- System Health polls authenticated `GET /execution/scalping-status` and shows scheduler heartbeat, latest quote update, latest signal/execution, open positions, trailing status, floating/realized P&L, daily/weekly loss use, and the last error. Trade rows remain available at `/paper/trades`.
- Additive startup schema updates add trailing state and the dynamic contract/commission fields to existing paper trade tables.

## Run and safety

Start the existing backend normally with `PAPER_TRADING_ENABLED=true`; the APScheduler job is registered during application startup. `LIVE_TRADING` remains disabled and the order adapter remains unavailable. If MT5 terminal access or commission history is unavailable, paper signals are intentionally not admitted. The production MT5 terminal was not available in this environment, so a real broker connection and live data path could not be verified here.

The price/cost model for paper fills continues to use the existing paper broker's configured slippage estimate; broker-derived spread, contract size, tick values, volume limits, and commission are supplied dynamically. Paper trailing is a candle-based simulation and does not represent acknowledged server-side stop changes.

## Verification

- Added an integration test that runs the automated cycle with controlled MT5 market metadata, creates an idempotent M1 paper order at the configured $500 balance, simulates restart from the persisted ledger, fills the trade, activates trailing, closes at the trailing stop, and verifies final P/L.
- Added duplicate-signal, disconnected-feed, database-outage, and monotonic-trailing tests. Existing execution-risk tests cover daily/weekly limits, three losses, drawdown, and minimum-volume rejection.
- Full regression: `.venv/bin/python -m pytest -q` — **314 passed** on the first full run after the integration tests were added. A final run is required after the last quote-freshness and floating-equity edits and is recorded below.

## Final run

- `.venv/bin/python -m pytest -q` — **314 passed**, 16 pre-existing dependency/deprecation warnings.
- Python `compileall` for the touched backend modules — passed.
- `git diff --check` — passed.
- `frontend/npm run build` — passed (Next.js optimized build and type checks).
