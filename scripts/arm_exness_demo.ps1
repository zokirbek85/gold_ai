param(
    [string]$HostAddress = "127.0.0.1",
    [int]$Port = 8000
)
$ErrorActionPreference = "Stop"
$Repo = (Resolve-Path (Join-Path $PSScriptRoot "..")).Path
Set-Location $Repo
$Python = Join-Path $Repo ".venv\Scripts\python.exe"
if (-not (Test-Path $Python)) { throw "Create the Windows venv first (see docs/WINDOWS_EXNESS_MT5_DEPLOYMENT.md)." }
if ($env:MT5_DEMO_EXECUTION_ENABLED -ne "true" -or -not $env:MT5_DEMO_VALIDATION_FILE) {
    throw "Demo execution flag and validation record path are required. No scheduler started."
}
$env:MT5_DEMO_AUTO_ARMED = "true"
$env:TRADING_MODE = "demo_broker"
$env:PAPER_TRADING_ENABLED = "true"
$Backend = Join-Path $Repo "backend"
$check = @"
import sys
sys.path.insert(0, r"$Backend")
try:
    from execution.demo_arming import demo_arming_status
    from database import SessionLocal
    from models.system import SystemState
    status = demo_arming_status()
    db = SessionLocal()
    row = db.query(SystemState).filter_by(key="execution.emergency_stop").first()
    stopped = bool(row and row.value == "true")
    db.close()
    print("demo_validation=", status["reason"])
    print("emergency_stop=", stopped)
    sys.exit(0 if status["armed"] and not stopped else 2)
except Exception:
    print("arming_check=database_or_validation_unavailable; details withheld")
    sys.exit(3)
"@
& $Python -c $check
if ($LASTEXITCODE -ne 0) {
    $env:MT5_DEMO_AUTO_ARMED = "false"
    throw "Demo validation/arming or Emergency Stop check failed. No backend started."
}
Write-Host "Only Exness DEMO is allowed; LIVE remains disabled."
$Confirm = Read-Host "Type START EXNESS DEMO SCHEDULER to start validated demo auto trading"
if ($Confirm -cne "START EXNESS DEMO SCHEDULER") {
    $env:MT5_DEMO_AUTO_ARMED = "false"
    throw "Confirmation did not match. No backend started."
}
Push-Location (Join-Path $Repo "backend")
try {
    & $Python -m uvicorn main:app --host $HostAddress --port $Port
} finally {
    Pop-Location
    $env:MT5_DEMO_AUTO_ARMED = "false"
}
