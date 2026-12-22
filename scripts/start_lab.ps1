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
$virtualPattern = 'VMware|VMnet|VirtualBox|VBox|WSL|Hyper-V|vEthernet|TAP-Windows|OpenVPN|Loopback|Teredo|Bluetooth'
try {
    $routes = Get-NetRoute -DestinationPrefix "0.0.0.0/0" -ErrorAction Stop |
        Where-Object { $_.InterfaceAlias -notmatch $virtualPattern } |
        Sort-Object { [int]$_.RouteMetric + [int]$_.InterfaceMetric }, RouteMetric, InterfaceMetric
    foreach ($route in $routes) {
        $adapter = Get-NetAdapter -InterfaceIndex $route.InterfaceIndex -ErrorAction SilentlyContinue
        if ($adapter) {
            if ($adapter.Status -ne "Up" -or $adapter.Virtual -eq $true) { continue }
            if ($adapter.Name -match $virtualPattern -or $adapter.InterfaceDescription -match $virtualPattern) { continue }
        }
        $addr = Get-NetIPAddress -InterfaceIndex $route.InterfaceIndex -AddressFamily IPv4 -ErrorAction SilentlyContinue |
            Where-Object {
                $_.IPAddress -notlike "127.*" -and
                $_.IPAddress -notlike "169.254.*" -and
                $_.AddressState -eq "Preferred"
            } |
            Select-Object -First 1
        if ($addr) {
            $lanIp = $addr.IPAddress
            break
        }
    }
} catch {
    $lanIp = $null
}

# Fallback khi may offline hoac khong co default route tren card vat ly
if (-not $lanIp) {
    try {
        $physicalIfs = Get-NetAdapter -ErrorAction Stop |
            Where-Object {
                $_.Status -eq "Up" -and
                $_.Virtual -ne $true -and
                $_.Name -notmatch $virtualPattern -and
                $_.InterfaceDescription -notmatch $virtualPattern
            } |
            Select-Object -ExpandProperty ifIndex
        if ($physicalIfs) {
            $lanIp = (Get-NetIPAddress -AddressFamily IPv4 -InterfaceIndex $physicalIfs -ErrorAction Stop |
                Where-Object {
                    $_.IPAddress -notlike "127.*" -and
                    $_.IPAddress -notlike "169.254.*" -and
                    $_.AddressState -eq "Preferred"
                } |
                Select-Object -First 1).IPAddress
        }
    } catch {
        $lanIp = $null
    }
}

Write-Host ""
Write-Host "================ HE THONG DA SAN SANG ================" -ForegroundColor Green
Write-Host "Origin PID  : $($originProc.Id) (127.0.0.1:8000 - Noi bo)"
Write-Host "Proxy  PID  : $($proxyProc.Id) (Defense: $($DefenseMode.ToUpper()))"
Write-Host "Web TechMart: http://127.0.0.1:8080/  (Public Data Plane)" -ForegroundColor Yellow
Write-Host "SOC Console : http://127.0.0.1:9090/  (Management Plane)" -ForegroundColor Yellow
if ($lanIp) {
    Write-Host "Demo LAN    : http://${lanIp}:8080/ (mo tu thiet bi cung mang LAN)" -ForegroundColor Cyan
} else {
    Write-Host "Demo LAN    : Khong phat hien IP LAN kha dung (kiem tra lai bang ipconfig)" -ForegroundColor DarkGray
}
Write-Host "======================================================" -ForegroundColor Green
