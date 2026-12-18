param(
    [switch]$SkipInstall,
    [switch]$RunPreflight
)
$ErrorActionPreference = "Stop"
$Repo = (Resolve-Path (Join-Path $PSScriptRoot "..")).Path
Set-Location $Repo

if ($env:OS -ne "Windows_NT") { throw "This setup script is for Windows only. No setup was performed." }
$Build = [Environment]::OSVersion.Version.Build
if ($Build -lt 22000) { throw "Windows 11 (build 22000+) is required. Detected build $Build." }

$Launcher = Get-Command py -ErrorAction SilentlyContinue
if (-not $Launcher) { throw "Install 64-bit CPython 3.11 and the Python Launcher, then rerun." }
$PythonInfo = & py -3.11 -c "import platform,struct,sys; print(f'{sys.version_info.major}.{sys.version_info.minor}|{platform.python_implementation()}|{struct.calcsize('P') * 8}')"
if ($LASTEXITCODE -ne 0 -or $PythonInfo -notmatch '^3\.11\|CPython\|64$') {
    throw "64-bit CPython 3.11 was not found by 'py -3.11'. No installation performed."
}

$VenvPython = Join-Path $Repo ".venv\Scripts\python.exe"
if (-not (Test-Path $VenvPython)) {
    & py -3.11 -m venv (Join-Path $Repo ".venv")
    if ($LASTEXITCODE -ne 0) { throw "Could not create .venv." }
}
$VenvInfo = & $VenvPython -c "import platform,struct,sys; print(f'{sys.version_info.major}.{sys.version_info.minor}|{platform.python_implementation()}|{struct.calcsize('P') * 8}')"
if ($LASTEXITCODE -ne 0 -or $VenvInfo -notmatch '^3\.11\|CPython\|64$') {
    throw "Existing .venv is not 64-bit CPython 3.11. Remove/recreate it with py -3.11; setup stopped."
}
if (-not $SkipInstall) {
    & $VenvPython -m pip install --upgrade pip
    if ($LASTEXITCODE -ne 0) { throw "pip upgrade failed." }
    & $VenvPython -m pip install -r (Join-Path $Repo "backend\requirements.txt")
    if ($LASTEXITCODE -ne 0) { throw "Backend dependency install failed." }
    & $VenvPython -m pip install MetaTrader5
    if ($LASTEXITCODE -ne 0) { throw "MetaTrader5 wheel install failed." }
}

Write-Host "Windows setup ready. This script did not read credentials or submit orders."
Write-Host "Create a restricted demo-only password file and set MT5_LOGIN, MT5_SERVER, MT5_TERMINAL_PATH, MT5_PASSWORD_FILE, MT5_READONLY_ENABLED=true, MT5_DEMO_EXECUTION_ENABLED=true, MT5_DEMO_AUTO_ARMED=false."
if ($RunPreflight) {
    & $VenvPython (Join-Path $Repo "scripts\windows_mt5_preflight.py")
    if ($LASTEXITCODE -ne 0) { throw "Read-only preflight failed. Check the generated JSON and Markdown reports." }
}
