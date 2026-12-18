# Gold AI transformation audit

Audit date: 2026-12-18  
Branch: `feat/signal-outcomes` (one local commit ahead of `origin/feat/signal-outcomes` at audit time).  
The working tree was clean before this audit. No new repository was created.

## Existing system

| Area | Findings |
|---|---|
| Frontend | Next.js 15 App Router, React, TypeScript, Tailwind. Existing dashboard includes overview, charts, market, analysis, signals, ML, paper trading, backtesting, performance, journal, news, economic calendar, admin and settings. API client and auth store already exist. |
| Backend | Primary deployed application is FastAPI under `backend/` (Python 3.11 per Docker/docs), with routers, services, SQLAlchemy models and a separate research strategy package. A second older FastAPI application remains under `src/`; `README.md` still describes that Phase 1 app, so startup and documentation are inconsistent. |
| AI/ML | Existing feature engineering and sklearn/optional boosted-tree ensemble, training, prediction, feedback/outcome loop, AI analysis, news sentiment and market-regime detection. AI/ML currently contributes analysis/signals; it is not an order authority. |
| Gold/XAUUSD | XAUUSD is the default instrument throughout market-data, signal, chart, research and paper flows. Twelvedata/Polygon/yfinance provider chain and market watcher support market data. |
| Signal algorithms | Legacy weighted TA/SMC/ML/news/economic signal service and a newer deterministic `backend/strategy/` engine. The newer live decision flow validates candle quality, spread, news blackout, entry zone, higher-timeframe context and stop/target before returning a signal. Current researched strategy defaults are H4/D1, not M1/M5; short-timeframe scalping has not been validated. |
| Risk | Existing position sizing and paper risk tracker. `backend/strategy/config.py` still contains generic broker cost assumptions and a 0.5% trade-risk default. `backend/core/risk_tracker.py` defaults to 3% daily / 6% weekly and degrades open when Redis fails. These do not satisfy the requested limits and must not gate execution as-is. |
| MT5 | `src/market_data/mt5_connector.py` is an optional Python terminal data connector. `mt5/GoldAI_CostFeed.mq5` and `backend/services/broker_costs.py` ingest broker spread/swap/specification telemetry. There is no order placement/modification/close adapter. Exness connectivity and account credentials are not present/verified in this environment. |
| Backtest/paper | `backend/strategy/backtest.py` provides next-bar, cost-aware single-position simulation and conservative SL/TP handling. `backend/paper/` and paper APIs persist simulated positions/trades and report stats. This is reusable for default BACKTEST/DEMO development. |
| Database/API | SQLAlchemy models and Alembic migrations; Docker compose documents PostgreSQL + Redis, while older app supports SQLite. FastAPI routers expose market, broker cost-feed, signals, paper, backtest, risk, auth, Telegram, news and ML endpoints. |
| Telegram | Telegram service/bot and routes exist; bot token/chat ID are environment settings. No external Telegram delivery was tested. |
| Authentication/configuration | JWT access/refresh flow, role-based routes, password hashing, Pydantic settings and environment-based credentials exist. At audit baseline, `backend/config.py` contained weak development defaults; G12 removed them and now requires an environment signing key. No secrets are copied into this audit. |
| Dashboard | Existing professional dark/gold UI, chart components, streaming endpoint and performance/backtesting/paper pages are present. Modules requested by the task can be added to the current navigation and pages rather than replacing the interface. |
| Tests | Pytest suite covers signal engine, risk, paper/learning, broker costs, backtesting, auth/security, data, indicators and frontend has TypeScript build configuration. User explicitly requested tests; tests will be run for changed stages. |
| Git | Existing history contains substantial signal research, monitoring, broker cost-feed, outcomes and paper dashboard work. Preserve that history and existing user changes. Audit started from a clean working tree. |

## Readiness and constraints

- `backend/execution/gate.py` explicitly implements only signal-only and paper modes. It has no broker adapter, and LIVE readiness fails closed pending extensive paper evidence, healthy strategy state and a separately supplied consent file.
- No successful connection to an Exness MT5 terminal can be established from this workspace audit. The EA feed is telemetry, not proof of executable trading connectivity.
- G3 implementation adds an optional read-only terminal gateway at `backend/execution/mt5_terminal.py`, plus `/api/v1/execution/mt5/status`. It is disabled unless `MT5_READONLY_ENABLED=true`, and reports execution disabled even when connected. Live account commission is not directly supplied by the MT5 symbol spec; callers must derive/verify it from deal history or reject execution as unknown.
- G5 changes the execution policy to 0.25% per trade, 1% daily, 3% weekly, one open position, five trades/day, three consecutive losses and 8% equity drawdown. Redis risk tracking now fails closed. G6 adds a cost-aware trailing stop proposal and an acknowledgement check; no broker stop-modification method is wired because this environment has no verified MT5 terminal.
- G4 adds a closed-bar M1/M5 candidate engine with M15/H1 trend agreement and a read-only API endpoint. It refuses candidates when spread, completed-deal commission, context candles or candle-close timing are unknown/invalid. G7 adds the future execution protocol and an admin-only persistent emergency-stop control. Since no verified order adapter exists, the status API always says order execution is unavailable; the emergency stop blocks future execution when an adapter is later integrated, but cannot close broker positions in this deployment.
- G8 adds a dedicated cost-aware next-bar M1/M5 simulator with single-position management, SL-first intrabar resolution, fixed fractional 0.25% risk, and daily/weekly/loss-streak/drawdown gates. It is unit tested on deterministic inputs. The existing cost-aware H4/D1 backtest remains intact; no strategy performance claim is made for scalping before real data passes this harness.
- G9 updates virtual-account defaults to $500 starting balance, 0.25% per-trade sizing, 1% daily/3% weekly loss limits, 8% drawdown, one open position, five trades/day and three consecutive losses. Operator environment overrides can tighten but not relax these guardrails. At $500, signals whose minimum 0.01 lot exceeds the risk budget are explicitly rejected.
- G10 extends the existing dashboard with Risk Management (including admin emergency-stop controls), Trailing Monitor and System Health pages. Existing market, analysis, signals, paper/open positions, history, backtest, performance and settings pages are reused. The dashboard build passes.
- G11 reuses the existing Telegram broadcast service for signal-only M1/M5 candidate alerts and emergency-stop state changes. Messages explicitly say no order was sent. Delivery remains unverified until a Telegram token and recipient are configured.
- Existing studies document that some candidate strategies did not pass out-of-sample acceptance. M1/M5 scalping therefore must start in backtest/paper mode and must not be presented as validated profitability.
- The target trailing thresholds ($0.50 net activation and $0.25 distance) need to be checked against live symbol volume/contract size, tick value, spread, commission and minimum lot at runtime. Reject orders when minimum volume exceeds the 0.25% risk cap or when estimated net profit/cost cannot support the requested trail.
- LIVE order execution remains disabled by default and requires a distinct explicit authorization step. The future adapter interface and deterministic safeguards are implemented and tested with fakes; real order placement must not be claimed without a connected, verified terminal and authorization.

## Transformation direction

Keep the current FastAPI/Next.js/database/research architecture. Extend the execution boundary with an MT5 adapter protocol and runtime broker-spec discovery, add deterministic scalping/risk/trailing services with fail-closed behavior, retain existing backtest and paper services, and expose operational state through the existing API/dashboard. Keep legacy modules until API and UI compatibility is verified. Reconcile the two backend entry points in documentation and deployment as part of integration.

## Integration and security stage

The prior full-suite run found two pre-existing issues: historical-analysis test rows collided on the candle uniqueness key, and the legacy indicator-create response omitted its persisted identifier. The test helper now reuses the unique candle row, while the indicator repository returns the upserted row and its API returns the ID; protected indicator reads remain authenticated. In addition, both FastAPI startup paths now require a configured 32-character signing key, empty admin defaults skip seeding, and the hardcoded development database password was removed. Paper/demo defaults in `.env.example` and Docker Compose are set to $500 and 0.25% trade risk.

Execution status, risk policy, MT5 status and scalp candidate endpoints now require an authenticated user; stop changes and Telegram signal sends require admin. The kill switch blocks paper entries as well. Scalp candidate generation also rejects stale bars and unexpected M1/M5 data gaps. Final verification: full pytest suite `310 passed`; Next.js production build passed and backend imported with 77 registered routes. The remaining warnings are existing Pydantic/FastAPI deprecations and local LibreSSL/SOCKS warnings.

## External integration still unavailable

This environment has no verified Exness terminal/account, Telegram credentials or broker order adapter. MT5 integration is read-only plus tested Protocol/fake boundaries. Therefore automatic demo/live broker orders, server-side stop modifications and an end-to-end automatic M1/M5-to-paper cycle are not enabled here; `execution_enabled` remains false. The scalping candidate endpoint is interactive and the paper scheduler continues to run the existing strategy. Final P/L aggregation is implemented against MT5 deal history but has no live history to verify. The $0.50/$0.25 trailing calculations and broker acknowledgement checker are unit tested only.
