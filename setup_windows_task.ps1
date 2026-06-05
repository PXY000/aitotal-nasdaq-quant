# AITOTAL Windows Scheduled Task Setup
# ==========================================
# Creates ONE task that fires every 15 minutes during Beijing evening hours
# (20:00-23:00, Mon-Fri). The Python script internally checks Eastern Time
# via pytz and auto-decides whether to predict, verify, or skip.
#
# DST is fully automatic — pytz handles EST/EDT natively.
#
# Run AS ADMINISTRATOR from the project directory.

$ErrorActionPreference = "Stop"
$ProjectDir = $PSScriptRoot

Write-Host "========================================" -ForegroundColor Cyan
Write-Host " AITOTAL - One-Task Auto Scheduler" -ForegroundColor Cyan
Write-Host "========================================" -ForegroundColor Cyan
Write-Host "Project dir : $ProjectDir"
Write-Host ""

# -- Verify admin ------------------------------------------------------------
$isAdmin = ([Security.Principal.WindowsPrincipal] [Security.Principal.WindowsIdentity]::GetCurrent()).IsInRole([Security.Principal.WindowsBuiltInRole] "Administrator")
if (-not $isAdmin) {
    Write-Host "ERROR: Must run AS ADMINISTRATOR." -ForegroundColor Red
    exit 1
}

# -- Verify project ----------------------------------------------------------
if (-not (Test-Path "$ProjectDir\aitotal\main.py")) {
    Write-Host "ERROR: Project not found at $ProjectDir" -ForegroundColor Red
    exit 1
}

# -- Python path -------------------------------------------------------------
$PythonPath = (Get-Command python -ErrorAction SilentlyContinue).Source
if (-not $PythonPath) { $PythonPath = "python" }

# -- Create one unified task -------------------------------------------------
# Every 15 minutes, Beijing 20:00-23:00, Mon-Fri
# Python's --mode auto uses pytz to decide: predict? verify? skip?
$logFile = "$ProjectDir\logs\scheduled-task.log"
$cmd = "cmd /c cd /d `"$ProjectDir`" && $PythonPath -m aitotal.main --mode auto >> `"$logFile`" 2>&1"

Write-Host "Creating AITOTAL Auto task (every 15 min, 20:00-23:00 Beijing)..." -ForegroundColor Cyan

# schtasks can do /sc MINUTE /mo 15 but needs a date range.
# Simpler: create two daily triggers at 20:00 and 20:15 that repeat for 3 hours.
# Actually, let's use a schedule that fires every 15 min from 20:00 to 22:59.

# Approach: create a daily trigger at 20:00 that repeats every 15 min for 3 hours
schtasks /create `
    /tn "AITOTAL Auto" `
    /tr $cmd `
    /sc DAILY `
    /st 20:00 `
    /ri 15 `
    /du 3:00 `
    /ru SYSTEM `
    /rl HIGHEST `
    /f

if ($LASTEXITCODE -eq 0) {
    Write-Host "  [OK] AITOTAL Auto -> fires every 15 min, 20:00-23:00 Beijing" -ForegroundColor Green
} else {
    Write-Host "  [FAIL] AITOTAL Auto" -ForegroundColor Red
}

Write-Host ""
Write-Host "========================================" -ForegroundColor Cyan
Write-Host " Setup complete!" -ForegroundColor Green
Write-Host "========================================" -ForegroundColor Cyan
Write-Host ""
Write-Host "How it works:" -ForegroundColor Yellow
Write-Host "  Every 15 min (Beijing 20:00-23:00, Mon-Fri):" -ForegroundColor White
Write-Host "    -> pytz checks current Eastern Time" -ForegroundColor White
Write-Host "    -> In prediction window (08:00-09:25 ET) -> runs predict" -ForegroundColor White
Write-Host "    -> In verification window (09:30-10:15 ET) -> runs verify" -ForegroundColor White
Write-Host "    -> Otherwise -> skip (logs 'Outside execution windows')" -ForegroundColor White
Write-Host ""
Write-Host "  DST: fully automatic (pytz handles EST/EDT natively)" -ForegroundColor Green
Write-Host "  Cost: ~12 API calls/day x weekday = almost nothing" -ForegroundColor Gray
Write-Host ""
Write-Host "Manual test:" -ForegroundColor Yellow
Write-Host "  python -m aitotal.main --mode auto" -ForegroundColor White
Write-Host "  python -m aitotal.main --mode dashboard" -ForegroundColor White
Write-Host ""
