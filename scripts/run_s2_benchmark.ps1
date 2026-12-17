param(
    [int]$Duration = 22,
    [double]$LegitRPS = 3.0,
    [int]$Bots = 45,
    [double]$RpsPerBot = 3.0
)
$ErrorActionPreference = "Stop"
$LabRoot = Split-Path -Parent $PSScriptRoot
$PyExe = "$LabRoot\.venv\Scripts\python.exe"
$env:PYTHONPATH = $LabRoot

try {
    $null = Invoke-RestMethod -Uri "http://127.0.0.1:8080/health" -TimeoutSec 2
} catch {
    Write-Host "[INFO] He thong chua chay, tu dong khoi dong..." -ForegroundColor Cyan
    & "$PSScriptRoot\start_lab.ps1" -DefenseMode off
}

& $PyExe -m scripts.benchmark_s2 --duration $Duration --legit-rps $LegitRPS --bots $Bots --rps-per-bot $RpsPerBot
