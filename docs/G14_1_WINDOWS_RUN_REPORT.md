# G14.1 — Windows operational validation report

## Outcome

Windows setup and secrets-safe diagnostic helpers are prepared in the existing Gold AI repository. **This session runs on macOS ARM64, not a Windows 11 host.** No Windows installation, MT5 terminal connection, Exness account verification, or broker operation was performed. No demo order was sent; no SL/TP or trailing broker acknowledgement or broker P/L is claimed. LIVE remains OFF.

The current branch began at G14 commit `61793d7`; G12 `1ba4fe3` and G13 `4d58d79` remain in history.

## Code and local diagnostic

- `scripts/setup_windows_mt5.ps1` installs the backend and MetaTrader5 wheel in a local CPython 3.11 x64 venv, only on Windows 11. It reads no credentials and never sends orders.
- `scripts/windows_mt5_preflight.py` remains read-only by default and now writes paired JSON/Markdown reports without passwords. It checks the host, MT5 package and terminal, connection, Exness/demo identity, USD account, XAUUSD quote/specification, costs, margin, balance, and equity.
- The controlled round-trip option still requires a passing preflight, runtime demo verification, Risk Engine approval and interactive operator input `EXNESS DEMO ROUNDTRIP`. It verifies broker-read SL/TP, trailing acknowledgement, close acknowledgement, and deal-history P/L. Failure is not reported as success.
- Scheduler execution requires the separate validated account/risk marker and the interactive `arm_exness_demo.ps1` confirmation. The setup helper does not arm it.
- `reports/g14_1_mac_preflight.json` and `reports/g14_1_mac_preflight.md` are the actual local diagnostic outputs. Preflight exited `1` with Windows 11 false, terminal/package/credentials unavailable, `preflight_passed=false`, no demo validation, and `live_execution=false`. This is an unsupported-host diagnostic, not a simulated Windows result.

## Windows 11 operator runbook

Use an interactive Windows 11 x64 desktop session. Install the Exness MT5 desktop terminal, sign in to the intended **DEMO** account, and verify the terminal itself displays the demo server/account before proceeding. Do not put live credentials on the host.

1. Check out the same repository revision on the Windows host. In a normal PowerShell session from the repository root run:

   ```powershell
   Set-ExecutionPolicy -Scope Process Bypass
   .\scripts\setup_windows_mt5.ps1
   ```

   This requires the Python Launcher and 64-bit CPython 3.11. It creates `.venv`, installs `backend\requirements.txt` and the official `MetaTrader5` wheel. If installation is managed manually, use the equivalent commands in [WINDOWS_EXNESS_MT5_DEPLOYMENT.md](WINDOWS_EXNESS_MT5_DEPLOYMENT.md).

2. Store the demo password outside the repository and restrict it to the dedicated Windows user. Example (replace the account name/path first):

   ```powershell
   New-Item -ItemType Directory -Force C:\Users\goldai\secrets | Out-Null
   icacls C:\Users\goldai\secrets /inheritance:r /grant:r "$env:USERNAME:(OI)(CI)F" "SYSTEM:(OI)(CI)F"
   ```

   Set `MT5_TERMINAL_PATH`, `MT5_LOGIN`, exact `MT5_SERVER`, `MT5_PASSWORD_FILE`, `MT5_READONLY_ENABLED=true`, `MT5_DEMO_EXECUTION_ENABLED=true`, `MT5_DEMO_VALIDATION_FILE` outside the repository as described in the deployment guide. Keep `MT5_DEMO_AUTO_ARMED=false` and `TRADING_MODE=paper`. Do not include credential values in screenshots, logs, or reports.

3. Start MT5 in that same interactive user session, confirm the demo account manually, then run the read-only check:

   ```powershell
   .\.venv\Scripts\python.exe scripts\windows_mt5_preflight.py
   ```

   Review both timestamped `reports\g14_mt5_*.json` and `.md`. Continue only if every required check passes, including Exness identity, DEMO mode, fresh XAUUSD Bid/Ask, symbol parameters, commission estimate and margin/account data. A failed/missing check means **no order**.

4. Only an operator may initiate the one-order DEMO verification, after reviewing a passing diagnostic, confirming the terminal shows DEMO and ensuring the database Emergency Stop is clear:

   ```powershell
   .\.venv\Scripts\python.exe scripts\windows_mt5_preflight.py --execute-roundtrip
   ```

   The command asks for the exact phrase `EXNESS DEMO ROUNDTRIP`. Risk Engine sizing must pass; minimum lot above the 0.25% cap is a hard rejection. The final report can pass only with broker-acknowledged protection, trailing update and close plus matching deal-history P/L. Do not manually mark the validation file as successful.

5. Keep auto execution disarmed until that complete broker round-trip passes. Starting the scheduler later requires the separate `scripts\arm_exness_demo.ps1` confirmation. Verify System Health after startup and after MT5/backend or Windows restarts. The arm wrapper checks the validation record and Emergency Stop; a disconnected terminal must leave trading disarmed.

6. For restart recovery, configure Windows Task Scheduler to launch MT5 and (only after demo validation) the arm wrapper at user logon, with **Run only when user is logged on**. Keep the backend and MT5 under the same Windows account/session. After restart, confirm MT5 reconnects to the expected demo account, check a fresh preflight tick, and inspect System Health before operator arming. If terminal, backend, or database is unavailable, leave scheduler disarmed.

## Results

| Area | Result |
| --- | --- |
| Windows setup script | Prepared; not executable-tested on macOS |
| Windows MT5 preflight script | Local unsupported-host branch executed; Windows diagnostics unverified |
| Windows 11 deployment | Not run |
| Terminal/package/connection | Unavailable on this host |
| Exness demo identity and XAUUSD broker spec | Not verified |
| Demo order / operator confirmation | Not run; no order submitted |
| Broker SL/TP and trailing acknowledgements | Not available |
| Final deal-history P/L | Not available |
| LIVE trading | OFF |
| Full repository test suite | 330 passed, 17 warnings |
| Python compileall and `git diff --check` | Passed |

The MetaTrader5 official PyPI listing includes a CPython 3.11 Windows x64 wheel (and lists CPython 3.9–3.14 x64 wheels); MetaQuotes documents terminal IPC and package installation. This confirms published package compatibility, not a successful installation or terminal connection on the target Windows host: [MetaTrader5 PyPI](https://pypi.org/project/metatrader5/), [MetaQuotes Python integration](https://www.mql5.com/en/docs/python_metatrader5).

## Remaining validation

Run the operator steps on the actual Windows 11 host. Attach the secrets-free paired preflight reports and record the broker-confirmed round-trip output. If the target Windows host or demo account is not available, stop at preflight; do not claim DEMO validation or arm the scheduler.
