param(
    [ValidateSet("off", "l1", "l2", "l1_l2")]
    [string]$DefenseMode = "off"
)
$ErrorActionPreference = "Stop"
$LabRoot = Split-Path -Parent $PSScriptRoot
$PyExe = "$LabRoot\.venv\Scripts\python.exe"
$LogsDir = "$LabRoot\logs"
New-Item -ItemType Directory -Force -Path $LogsDir | Out-Null

& "$PSScriptRoot\stop_lab.ps1" | Out-Null

$env:PYTHONPATH = $LabRoot
$env:DEFENSE_MODE = $DefenseMode

Write-Host "[START] Khoi chay Origin Server (127.0.0.1:8000)..." -ForegroundColor Cyan
$originProc = Start-Process -FilePath $PyExe `
    -ArgumentList "-m", "uvicorn", "app.origin_server:app", "--host", "127.0.0.1", "--port", "8000", "--log-level", "warning" `
    -WorkingDirectory $LabRoot -WindowStyle Hidden `
    -RedirectStandardOutput "$LogsDir\origin_out.log" -RedirectStandardError "$LogsDir\origin_err.log" -PassThru
$originProc.Id | Out-File "$LogsDir\origin.pid" -Encoding ascii

Write-Host "[START] Khoi chay Edge Reverse Proxy (Data 0.0.0.0:8080 | SOC 127.0.0.1:9090 | Mode=$DefenseMode)..." -ForegroundColor Cyan
$proxyProc = Start-Process -FilePath $PyExe `
    -ArgumentList "-m", "app.proxy_server" `
    -WorkingDirectory $LabRoot -WindowStyle Hidden `
    -RedirectStandardOutput "$LogsDir\proxy_out.log" -RedirectStandardError "$LogsDir\proxy_err.log" -PassThru
$proxyProc.Id | Out-File "$LogsDir\proxy.pid" -Encoding ascii

Start-Sleep -Seconds 2
$ok = $false
for ($i = 0; $i -lt 12; $i++) {
    try {
        $respData = Invoke-RestMethod -Uri "http://127.0.0.1:8080/health" -TimeoutSec 2
        $respAdmin = Invoke-RestMethod -Uri "http://127.0.0.1:9090/health" -TimeoutSec 2
        if ($respData.status -eq "ok" -and $respAdmin.status -eq "ok") { $ok = $true; break }
    } catch { Start-Sleep -Milliseconds 500 }
}

if (-not $ok) {
    Write-Host "[ERROR] Khong ket noi duoc he thong. Kiem tra logs\origin_err.log va logs\proxy_err.log" -ForegroundColor Red
    exit 1
}

$lanIp = $null
try {
    $lanIp = (Get-NetIPAddress -AddressFamily IPv4 -ErrorAction Stop | Where-Object { $_.IPAddress -notlike "127.*" -and $_.IPAddress -notlike "169.254.*" -and $_.PrefixOrigin -ne "WellKnown" } | Select-Object -First 1).IPAddress
} catch {
    $lanIp = $null
}

Write-Host ""
Write-Host "================ HE THONG DA SAN SANG ================" -ForegroundColor Green
Write-Host "Origin PID  : $($originProc.Id) (127.0.0.1:8000 - Noi bo)"
Write-Host "Proxy  PID  : $($proxyProc.Id) (Defense: $($DefenseMode.ToUpper()))"
Write-Host "Web TechMart: http://127.0.0.1:8080/  (Public Data Plane)" -ForegroundColor Yellow
Write-Host "SOC Console : http://127.0.0.1:9090/  (Management Plane)" -ForegroundColor Yellow
if ($lanIp) {
    Write-Host "Demo LAN    : http://${lanIp}:8080/ (mo tu dien thoai cung Wi-Fi)" -ForegroundColor Cyan
}
Write-Host "======================================================" -ForegroundColor Green
