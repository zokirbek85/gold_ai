# Gold AI — XAUUSD Trading Intelligence

This repository is the existing Gold AI application: FastAPI backend, Next.js dashboard, SQLAlchemy database, ML/signal analysis, cost-aware backtesting and paper trading. `backend/` is the current application; `src/` is retained for older API compatibility and is not the primary trading runtime.

## Run locally

1. Create a virtual environment and install dependencies:

```bash
python -m venv .venv
source .venv/bin/activate
pip install -r backend/requirements.txt
```

2. Configure `.env` from `.env.example`. Set a random `SECRET_KEY` (at least 32 characters) and admin credentials. For local development, set `DATABASE_URL` to SQLite. Paper trading starts at $500; LIVE trading and broker order execution are disabled.

3. Run the current FastAPI app (it creates/validates tables on startup):

```bash
PYTHONPATH=backend uvicorn main:app --reload --port 8001
```

API root: http://localhost:8001/docs

The backend includes scheduled market data, technical/SMC/ML analysis, M1/M5 scalp candidate generation with M15/H1 filters, backtesting, paper trading, risk checks, Telegram alerts, and MT5 read-only broker metadata integration. The MT5 Python package requires a supported terminal host. The checked-in adapter does not place or modify broker orders; disconnected or unverified broker data blocks execution.

Manual trigger endpoints are also available for development:
- POST /api/v1/market-data/ingest
- GET /api/v1/market-data/scheduler
- POST /api/v1/indicators/recalculate
- GET /api/v1/execution/scalping-signal?timeframe=1 (M1) or `timeframe=5` (M5)
- GET /api/v1/execution/mt5/status
- GET /api/v1/execution/status
- POST /api/v1/execution/emergency-stop (admin only)

Migrations (Alembic):

1. Install dependencies (if not already):

```bash
pip install alembic
```

2. Set `DATABASE_URL` in your environment or in `.env`.

3. Create initial migration and apply:

```bash
alembic revision --autogenerate -m "initial"
alembic upgrade head
```

Note: `alembic.ini` defaults to a local sqlite dev DB. Override with `DATABASE_URL` for Postgres.
