# G14 — Windows host and Exness DEMO validation report

## Outcome

Deployment instructions, Windows preflight diagnostics, one-time risk-sized demo round-trip validation, and separate post-validation auto-arming controls were added. **No Windows deployment or actual Exness broker validation was performed in this workspace.** No broker order, stop acknowledgement, trailing modification, or broker P/L is claimed.

## Environment results

| Check | Result |
| --- | --- |
| Current development host | macOS 27.2 ARM64 |
| Windows 11 host available | No |
| Python `MetaTrader5` package available here | No |
| Exness terminal connection | Not attempted; supported terminal/package and Windows host are absent |
| Demo credentials/server configured | No; no credential values were read or logged |
| Exness DEMO account verified | Not verified |
| Real demo order / server SL/TP acknowledgement | Not run |
| Real trailing acknowledgement | Not run |
| Deal-history final P/L | Not available |
| LIVE execution | OFF; no LIVE adapter |

The added preflight was run on this workspace and wrote `reports/g14_mt5_mac_preflight.json`: `preflight_passed=false`, Windows 11 false, terminal absent, credentials absent, MetaTrader5 package unavailable, and no auto arming. The report contains no credential values. The preflight command exited with status 1 as expected for an unsupported host.

Python compatibility was checked against the current official PyPI wheel matrix: MetaTrader5 provides Windows x64 wheels for CPython 3.9–3.14, including CPython 3.11. The Windows guide recommends CPython 3.11 x64 with the existing backend dependencies. References: [MetaTrader5 PyPI release files](https://pypi.org/project/metatrader5/) and [MetaQuotes Python integration](https://www.mql5.com/en/docs/python_metatrader5).

## Controls implemented

- Read-only preflight does not arm order execution and emits a credential-free JSON report.
- `--execute-roundtrip` requires a verified demo preflight, database Emergency Stop clear, Risk Engine sizing approval, and an interactive confirmation. It checks server SL/TP readback, waits for actual +$0.50 net trailing activation and broker acknowledgement, closes, then requires matching deal history before writing a validation marker.
- Automatic M1/M5 demo order submission now needs both that recent account/server/risk-bound marker and the separate `MT5_DEMO_AUTO_ARMED=true` flag. G13's demo execution flag alone cannot arm the scheduler.
- `scripts/arm_exness_demo.ps1` requires a successful marker, Emergency Stop clear, and a second interactive confirmation before starting the backend.
- A failed round trip does not leave an old marker valid. Live execution remains unimplemented and blocked.

## Tests and build

| Validation | Result |
| --- | --- |
| Full backend/repository pytest suite | **329 passed**, 16 existing/deprecation warnings, 13.66s |
| Python compileall (changed backend and preflight modules) | Passed |
| `git diff --check` | Passed |
| Frontend production build (`npm run build`) | Passed; all dashboard routes compiled |
| Windows PowerShell arming script execution | Not run; PowerShell/Windows host unavailable |

These tests validate code paths and deterministic terminal contracts; they do not substitute for a real Windows MT5/Exness DEMO session. The increased count includes G14 tests while retaining the existing G12/G13 regression suite.

## Still required on Windows 11

1. Install the terminal and supported Python environment, provide restricted demo-only credentials, and run the preflight.
2. Resolve any missing XAUUSD specification fields or commission estimate; do not bypass a failing check.
3. Run the one-time round trip and record broker-confirmed fill, SL/TP, trailing update, close, and deal-history net P/L.
4. Only after a fully passing report, separately arm the M1/M5 scheduler and watch System Health. Keep `LIVE` off.
