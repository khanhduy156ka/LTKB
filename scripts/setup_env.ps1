$ErrorActionPreference = "Stop"
$LabRoot = Split-Path -Parent $PSScriptRoot
Set-Location $LabRoot

Write-Host "[1/4] Khoi tao moi truong ao Python co lap tai $LabRoot\.venv ..." -ForegroundColor Cyan
if (-not (Test-Path "$LabRoot\.venv")) {
    python -m venv "$LabRoot\.venv"
}

$PipCache = "$LabRoot\.cache\pip"
New-Item -ItemType Directory -Force -Path $PipCache | Out-Null
$env:PIP_CACHE_DIR = $PipCache
$env:PYTHONDONTWRITEBYTECODE = "1"

$PyExe = "$LabRoot\.venv\Scripts\python.exe"
Write-Host "[2/4] Cai dat thu vien vao .venv (cache nam gon trong $PipCache) ..." -ForegroundColor Cyan
& $PyExe -m pip install --upgrade pip --quiet
& $PyExe -m pip install -r "$LabRoot\requirements.txt"

Write-Host "[3/4] Khoi tao CSDL SQLite (25.000 san pham) ..." -ForegroundColor Cyan
$env:PYTHONPATH = $LabRoot
& $PyExe -m app.seed_db

Write-Host "[4/4] Hoan tat! Tiep theo chay: .\scripts\start_lab.ps1" -ForegroundColor Green
