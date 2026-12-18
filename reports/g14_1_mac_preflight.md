# Windows MT5 preflight diagnostic

- Created: `2026-12-18T11:10:13.315145+00:00`
- Preflight passed: **False**
- Live execution: **OFF**
- Host: `macOS-27.2.1-arm64-arm-64bit`
- Python: `3.9.6` (64-bit)
- Terminal: `not found`
- MetaTrader5 package: `False`

## Checks

| Check | Result | Detail |
| --- | --- | --- |
| `windows_11` | FAIL | Windows 11 x64 is required for MT5 Python integration |
| `python_compatibility` | PASS | Use 64-bit CPython 3.9–3.14; Python 3.11 x64 is the project deployment recommendation |
| `terminal_present` | FAIL | MT5 terminal64.exe discovered |
| `credentials_configured` | FAIL | MT5 login/password source/server present; values are withheld |
| `mt5_package` | FAIL | Install the official MetaTrader5 wheel in the Windows venv |

> This diagnostic does not authorize LIVE trading. A failed or incomplete DEMO verification must not be treated as successful.
