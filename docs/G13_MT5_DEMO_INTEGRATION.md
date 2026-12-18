# G13 — Exness MT5 Demo Execution

## Implementation

- Kept G12's read-only connector in `execution/mt5_terminal.py`; all order methods are isolated in `execution/mt5_demo_terminal.py`.
- The demo adapter has a separate `MT5_DEMO_EXECUTION_ENABLED` opt-in and requires `TRADING_MODE=demo_broker`, explicit terminal path/login/password/server, an exact configured server match, MT5 demo trade mode, and an Exness company/server identity. `LIVE` still resolves to signal-only and there is no live execution adapter.
- Account data includes login identity internally, server, company, currency, balance, equity, used/free margin, and margin level. Dashboard/status responses never expose the password and show demo verification and heartbeat.
- The adapter reads XAUUSD quote and dynamic tick/volume/contract/stops/freeze/filling specifications; unsupported fill mode, invalid volume, invalid stop direction, stale quote, bad account mode, unknown commission, or risk rejection blocks order submission.
- Market orders always request server-side SL and TP. A fill is reported protected only after matching the resulting broker position and reading both levels back. Partial fill, reject, unconfirmed fill, and unprotected fill are distinct statuses. Failed protection attempts trigger a close attempt and leave an unresolved state that blocks subsequent orders.
- Modify/close/order history/deal history APIs are implemented. Stop changes pre-check stop/freeze distance and require a successful MT5 retcode plus position readback. The trailing monitor uses net commission/swap-adjusted P/L, +$0.50 activation and $0.25 distance, is monotonic, and persists each requested/acknowledged result. It only modifies positions tagged as Gold AI's demo orders; all open XAUUSD positions remain visible and count toward the one-position cap.
- Broker orders are protected by a unique durable signal key and client ID. A crash after submission does not cause a resend: restart recovery reconciles matching protected positions or marks the state uncertain and blocks new orders. Closed trade P/L is recorded only after matching exit deals are present.
- The M1/M5 scheduler routes signals to demo execution only in the separately armed demo mode; paper mode remains paper, and signal-only mode cannot submit orders. Emergency Stop blocks all new orders. System Health and authenticated `/execution/demo-status` expose account verification, heartbeat, order outcomes, current positions, realized P/L, and acknowledged trailing status.
- Added Alembic revision `0009_demo_execution` for the idempotency and execution audit ledger.

## Configuration on a supported MT5 host

The official `MetaTrader5` Python module needs a supported Windows host running the MT5 desktop terminal. Configure these as protected environment secrets on that host:

```text
MT5_DEMO_EXECUTION_ENABLED=true
TRADING_MODE=demo_broker
MT5_TERMINAL_PATH=<path to the MT5 terminal executable>
MT5_LOGIN=<Exness demo login>
MT5_PASSWORD=<secret>
MT5_SERVER=<exact Exness demo server shown by the account>
```

Never set live-account credentials here. The demo adapter rejects non-demo account trade mode, a different server, or a broker identity that does not identify Exness. Without all settings, execution stays disabled. Keep `MT5_READONLY_ENABLED` separate; it does not arm order execution.

## Environment audit and actual broker test

This workspace is macOS ARM. The `MetaTrader5` module is not installed or available for this host, and no demo execution flag, login, password, server, or terminal path is configured. Therefore an actual Exness terminal connection or broker demo order could not be attempted or confirmed here. No real account information or success is fabricated. Run the documented integration on the configured Windows Exness demo host before considering the adapter operational.

## Automated verification

Added tests for demo account/server rejection, reconnect, market open/modify/close acknowledgements, server SL/TP readback, partial fills, rejected orders, persistent idempotency, Emergency Stop, live/demo isolation, restart recovery, auto-pipeline routing, risk gate, and refusal to report trailing protection without broker acknowledgement. The repository's execution risk tests continue to cover daily/weekly loss, 3-loss stop, 8% drawdown, and minimum-volume rejection.

Final verification:

- `.venv/bin/python -m pytest -q` — **324 passed**, including the preserved 314-test G12 suite and 10 G13 tests (16 existing deprecation/dependency warnings).
- Backend `compileall` — passed.
- `git diff --check` — passed.
- `frontend/npm run build` — passed, including TypeScript checks.
- Actual Exness demo connection/order — **not run**: this host is macOS ARM, `MetaTrader5` is unavailable, and demo credentials/server/terminal path are not configured. The broker integration is implemented and exercised against deterministic terminal contract tests, but it is not represented as a verified live broker connection.
