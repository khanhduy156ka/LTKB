param(
    [int]$Duration = 20,
    [double]$LegitRPS = 3.0,
    [int]$AttackConcurrency = 60,
    [int]$Bots = 6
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

& $PyExe -m scripts.benchmark_s1 --duration $Duration --legit-rps $LegitRPS --attack-concurrency $AttackConcurrency --bots $Bots
