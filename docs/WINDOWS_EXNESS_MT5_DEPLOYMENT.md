# Windows 11 Exness MT5 deployment

## Host and Python

Use Windows 11 x64, an interactive Windows user session, and 64-bit CPython **3.11**. The official `MetaTrader5` PyPI distribution currently publishes a CPython 3.11 `win_amd64` wheel; the distribution also lists CPython 3.9–3.14 Windows x64 wheels. The MetaQuotes Python integration communicates with the locally installed MT5 terminal and documents `pip install MetaTrader5`. See [the PyPI wheel matrix](https://pypi.org/project/metatrader5/) and [MetaQuotes Python integration reference](https://www.mql5.com/en/docs/python_metatrader5). This project recommends 3.11 to use a supported wheel while staying within the tested backend dependency range.

Install the Exness MT5 desktop terminal from Exness and log in to a **demo** account. Do not save or enter live credentials on this host. The Python package must run in the same Windows user session as the terminal process.

Run the repository setup helper from a normal PowerShell session. It refuses non-Windows/Windows 10 hosts, requires 64-bit CPython 3.11, creates `.venv`, and installs backend requirements plus the Windows MT5 wheel. Administrator rights are not required. It does not inspect or request a password and sends no orders:

```powershell
Set-ExecutionPolicy -Scope Process Bypass
cd C:\path\to\gold_ai
.\scripts\setup_windows_mt5.ps1
```

Equivalent manual setup:

```powershell
cd C:\path\to\gold_ai
py -3.11 -m venv .venv
.\.venv\Scripts\python.exe -m pip install --upgrade pip
.\.venv\Scripts\python.exe -m pip install -r backend\requirements.txt
.\.venv\Scripts\python.exe -m pip install MetaTrader5
```

Check `python --version` from `.venv` is 3.11 x64. Keep `MetaTrader5` out of the shared macOS/Linux requirements; its available wheel is Windows x64-specific.

## Secrets and environment

Keep the demo password in a file outside the repository with NTFS access restricted to the dedicated Windows user, or inject it through a protected process environment. Never commit `.env`, password files, terminal data, or diagnostic account exports. The adapter supports `MT5_PASSWORD_FILE` and never logs its contents.

Set these variables in the same PowerShell session used to run the backend. Use the exact server string shown in the Exness terminal:

```powershell
$env:MT5_TERMINAL_PATH = "C:\Program Files\MetaTrader 5\terminal64.exe"
$env:MT5_LOGIN = "<demo login number>"
$env:MT5_SERVER = "<exact Exness demo server>"
$env:MT5_PASSWORD_FILE = "C:\Users\<service-user>\secrets\exness-demo-password.txt"
$env:MT5_READONLY_ENABLED = "true"
$env:MT5_DEMO_EXECUTION_ENABLED = "true"
$env:MT5_DEMO_VALIDATION_FILE = "C:\Users\<service-user>\secrets\mt5-demo-validation.json"
$env:MT5_DEMO_AUTO_ARMED = "false"
$env:TRADING_MODE = "paper"
$env:PAPER_TRADING_ENABLED = "true"
```

`MT5_DEMO_EXECUTION_ENABLED=true` only enables the isolated adapter for the deliberate validation command. It does **not** arm scheduler orders. The backend order scheduler requires all of: a recent successful validation record matching account/server/risk policy, `MT5_DEMO_AUTO_ARMED=true`, `TRADING_MODE=demo_broker`, a runtime-verified Exness DEMO account, fresh quotes, clear Emergency Stop, and Risk Engine approval. The validation script writes a non-secret fingerprint record only after open, server SL/TP confirmation, trailing acknowledgement, close acknowledgement, and deal-history P/L confirmation. `MT5_DEMO_AUTO_ARMED` remains false after that test.

## Preflight and controlled validation

Run from the repository root. The default command is read-only and writes matching JSON and Markdown diagnostics under `reports/`; neither report includes login/password values. To select paths explicitly:

```powershell
.\.venv\Scripts\python.exe scripts\windows_mt5_preflight.py
# Optional explicit paths:
.\.venv\Scripts\python.exe scripts\windows_mt5_preflight.py --report reports\exness-preflight.json --markdown-report reports\exness-preflight.md
```

It checks Windows/Python compatibility, terminal path and connection, Exness identity, DEMO trade mode, USD account currency, XAUUSD, fresh Bid/Ask, spread, dynamic tick/contract/volume/stops/freeze values, commission history, margin, balance, and equity. A missing round-turn commission estimate is a failure; do not substitute zero.

Only after reviewing a passing preflight, setting the database connection, verifying Emergency Stop is clear, and confirming the terminal shows a demo account, run the one-time round trip:

```powershell
.\.venv\Scripts\python.exe scripts\windows_mt5_preflight.py --execute-roundtrip
```

The command requires interactive typing of `EXNESS DEMO ROUNDTRIP`. It calculates volume with the same Risk Engine used by the pipeline, including the $500 risk basis and 0.25% cap. It aborts if the minimum volume exceeds risk. It opens one small XAUUSD DEMO BUY with SL/TP, reads protection back from the server, waits up to three minutes for +$0.50 net trailing activation and a broker-acknowledged $0.25 trail, closes the position, and checks exit deals for final P/L. It cleans up an open position after a failed validation where possible and does not arm the scheduler. If the market does not reach the trailing threshold, validation fails and no arming record is retained.

## Separate scheduler arming

After, and only after, the round-trip report says `passed`, start the backend through the explicit interactive arming wrapper:

```powershell
.\scripts\arm_exness_demo.ps1
```

The wrapper rechecks the account/risk-bound validation record and database Emergency Stop, requires typing `START EXNESS DEMO SCHEDULER`, sets the arming flag only in its own process environment, then starts Uvicorn in the same Windows session. It resets the flag when the backend exits. The validated record expires after 30 days and becomes invalid if the account/server or risk policy changes. `LIVE` is not an accepted execution mode; no live adapter exists.

## Restart and monitoring

For Windows restart recovery, configure Task Scheduler to start MT5 and the wrapper at user logon, with **Run only when the user is logged on** so the Python MT5 IPC client can see the terminal. Keep MT5 signed in to the demo account and confirm it reconnects before the backend starts. Backend restarts reload idempotent execution rows, reconcile interrupted orders against broker positions, and never resend ambiguous submissions. A stale/missing quote, terminal disconnect, failed account check, or unresolved broker state blocks new orders. Emergency Stop remains an independent authenticated admin control.

Check `/execution/demo-status` and System Health after startup: connected heartbeat, last tick, demo account verification, broker order result, broker SL acknowledgement, trailing state, and last execution error. If the account/terminal disconnects, the display must show disconnected and the pipeline must stop submitting orders.
